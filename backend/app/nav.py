import re
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select

from .db import now
from .exceptions import open_issue, resolve_issue
from .models import (
    Document,
    DocumentMaterial,
    DocumentMaterialProduct,
    EffectiveNav,
    ExceptionTask,
    NavRecord,
    ParseJob,
    Product,
    ShareClass,
    ValidationRule,
)
from .parsing import business_date, numeric, parse
from .security import audit
from .storage import read_verified
from .nav_reconciliation import attach_source, consolidate, differences, observation, input_values


def validate_nav(values):
    errors = []
    if Decimal(values["unit_nav"]) <= 0:
        errors.append(
            {
                "rule": "unit_nav_positive",
                "message": "单位净值必须大于零",
                "overridable": False,
            }
        )
    if (
        values["valuation_date"]
        > datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    ):
        errors.append(
            {
                "rule": "future_date",
                "message": "估值日期晚于当前日期",
                "overridable": False,
            }
        )
    for key in ["net_assets", "total_shares"]:
        if values.get(key) is not None and Decimal(values[key]) < 0:
            errors.append(
                {
                    "rule": key + "_nonnegative",
                    "message": "规模或份额不能为负数",
                    "overridable": False,
                }
            )
    return errors


def add_nav(
    db,
    manager_id,
    product,
    share,
    values,
    actor=None,
    document=None,
    row_key=None,
    manual=False,
    valuation_source=False,
    parser_version=None,
):
    # Serialize candidates and effective pointer per share. PostgreSQL lock is the production guarantee.
    db.scalar(select(ShareClass).where(ShareClass.id == share.id).with_for_update())
    values = {**values, "valuation_date": business_date(values["valuation_date"])}
    for key in ["unit_nav", "accumulated_nav", "net_assets", "total_shares"]:
        values[key] = numeric(values.get(key), key)
    if not values["unit_nav"]:
        raise HTTPException(422, "缺少单位净值")
    if document and row_key:
        prior = db.scalar(
            select(NavRecord).where(
                NavRecord.document_id == document.id, NavRecord.row_key == row_key
            )
        )
        if prior:
            if prior.product_id == product.id and prior.share_id == share.id:
                return prior
            from .models import ProductCodeAlias
            old_product = db.get(Product, prior.product_id)
            alias = db.get(ProductCodeAlias, (manager_id, old_product.code))
            if not alias or alias.source_product_id != old_product.id or (alias.product_id, alias.share_id) != (product.id, share.id):
                raise HTTPException(409, '原净值归属不同，须先核对份额代码归属')
            # Preserve the original immutable observation and append a corrected
            # attribution under a stable key. Replays remain idempotent.
            row_key = 'share-merge:' + prior.id
            corrected = db.scalar(select(NavRecord).where(NavRecord.document_id == document.id, NavRecord.row_key == row_key))
            if corrected:
                return corrected
    # Valuation summaries only fill empty dates; never replace an existing
    # published or manually selected value, even when a source arrives late.
    if valuation_source and db.get(EffectiveNav, (share.id, values["valuation_date"])):
        return None
    validation = validate_nav(values)
    if values.get("currency") and values["currency"] != product.currency:
        validation.append(
            {
                "rule": "currency_mismatch",
                "message": "币种与产品不符",
                "overridable": False,
            }
        )
    rule = db.get(ValidationRule, manager_id)
    if not validation and rule and rule.max_nav_change is not None:
        previous = db.scalar(
            select(NavRecord)
            .join(EffectiveNav, EffectiveNav.record_id == NavRecord.id)
            .where(
                NavRecord.share_id == share.id,
                NavRecord.valuation_date < values["valuation_date"],
            )
            .order_by(NavRecord.valuation_date.desc())
            .limit(1)
        )
        if previous:
            change = abs(Decimal(values["unit_nav"]) / Decimal(previous.unit_nav) - 1)
            if change > rule.max_nav_change:
                validation.append(
                    {
                        "rule": "nav_change_threshold",
                        "message": "较上一有效估值日的净值变化超出管理员配置阈值",
                        "overridable": True,
                        "change": str(change),
                        "threshold": str(rule.max_nav_change),
                        "base_record_id": previous.id,
                    }
                )
    nav = NavRecord(
        manager_id=manager_id,
        product_id=product.id,
        share_id=share.id,
        valuation_date=values["valuation_date"],
        unit_nav=values["unit_nav"],
        accumulated_nav=values.get("accumulated_nav"),
        net_assets=values.get("net_assets"),
        total_shares=values.get("total_shares"),
        source="valuation_table" if valuation_source else "manual" if not document or manual else document.source,
        document_id=document.id if document else None,
        actor_id=actor.id if actor else None,
        row_key=row_key,
        received_at=document.received_at if document else now(),
        validation=validation,
        reported_metrics={
            k: values[k]
            for k in ["cash", "position_ratio", "return_rate", "drawdown"]
            if values.get(k) is not None
        },
    )
    db.add(nav)
    db.flush()
    attach_source(db, nav, nav.document_id, nav.row_key, parser_version=parser_version)
    effective = db.get(EffectiveNav, (share.id, nav.valuation_date))
    if validation:
        open_issue(db, manager_id, "validation", f"validation:{nav.id}",
                   {"record_ids": [nav.id], "errors": validation},
                   product.id, share.id, nav.valuation_date)
    else:
        issue = db.scalar(select(ExceptionTask).where(
            ExceptionTask.manager_id == manager_id,
            ExceptionTask.dedup_key == f"conflict:{share.id}:{nav.valuation_date}"))
        records = [db.get(NavRecord, effective.record_id), nav] if effective else [nav]
        if issue and issue.status != "resolved":
            records.extend(db.scalars(select(NavRecord).where(
                NavRecord.id.in_(issue.payload.get("record_ids", [])),
                NavRecord.manager_id == manager_id, NavRecord.share_id == share.id,
                NavRecord.valuation_date == nav.valuation_date)))
        records = list({r.id: r for r in records if r}.values())
        result = consolidate(db, records, effective, issue if issue and issue.status != "resolved" else None, actor)
        if result["status"] == "conflict":
            open_issue(db, manager_id, "conflict", f"conflict:{share.id}:{nav.valuation_date}",
                       {"record_ids": [r.id for r in records], "fields": result["fields"],
                        **({"reason": result["reason"], "message": {
                            "valuation_version_changed": "估值版本尚未确认或已变化，请核对后采用；现有有效值保持不变",
                            "valuation_source_stopped": "估值来源已停止处理，请核对原件状态",
                            "valuation_summary_difference": "净值资料与已采用估值表的汇总数据不同，请核对差异字段",
                        }.get(result["reason"], "净值来源需核对，现有有效值保持不变")} if result.get("reason") else {})},
                       product.id, share.id, nav.valuation_date)
    audit(
        db,
        actor,
        manager_id,
        "nav.received",
        nav.id,
        {
            "product_id": product.id,
            "share_id": share.id,
            "valuation_date": nav.valuation_date,
            "validation": validation,
        },
    )
    from .receipts import nav_received
    nav_received(db, nav, actor)
    return nav


def organize_nav_document(db, document, record_ids, actor=None):
    """Turn a successfully parsed NAV attachment into organized material metadata."""
    if db.get(DocumentMaterial, document.id):
        return False
    records = list(
        db.scalars(
            select(NavRecord).where(
                NavRecord.manager_id == document.manager_id,
                NavRecord.id.in_(record_ids),
            )
        )
    )
    if not records:
        return False
    product_ids = sorted({record.product_id for record in records})
    valuation_dates = sorted({record.valuation_date for record in records})
    timestamp = now()
    material = DocumentMaterial(
        document_id=document.id,
        manager_id=document.manager_id,
        category="nav_valuation",
        material_type=None,
        title=document.filename,
        business_date=valuation_dates[0] if len(valuation_dates) == 1 else None,
        period_start=valuation_dates[0] if len(valuation_dates) > 1 else None,
        period_end=valuation_dates[-1] if len(valuation_dates) > 1 else None,
        notes="净值解析完成后由系统自动整理；原始文件保持不变。",
        sensitivity="standard",
        status="organized",
        organization_source="system_parse",
        confirmed_by=actor.id if actor else None,
        confirmed_at=timestamp,
        created_at=timestamp,
        updated_at=timestamp,
        revision=1,
    )
    db.add(material)
    db.flush()
    for product_id in product_ids:
        db.add(
            DocumentMaterialProduct(
                manager_id=document.manager_id,
                document_id=document.id,
                product_id=product_id,
                created_at=timestamp,
            )
        )
    audit(
        db,
        actor,
        document.manager_id,
        "document.material_auto_organized",
        document.id,
        {
            "category": "nav_valuation",
            "product_ids": product_ids,
            "business_date": material.business_date,
            "period_start": material.period_start,
            "period_end": material.period_end,
            "record_count": len(records),
            "organization_source": "system_parse",
        },
    )
    return True


def organize_completed_nav_documents(db, limit=500):
    """Backfill NAV files parsed before automatic material organization existed."""
    jobs = list(
        db.scalars(
            select(ParseJob)
            .where(
                ParseJob.status == "completed",
                ~ParseJob.document_id.in_(select(DocumentMaterial.document_id)),
            )
            .order_by(ParseJob.updated_at)
            .limit(limit)
        )
    )
    organized = 0
    for job in jobs:
        document = db.get(Document, job.document_id)
        if document and organize_nav_document(
            db, document, (job.result or {}).get("record_ids", [])
        ):
            organized += 1
    return organized


def process_document(db, settings, document, actor=None):
    from .valuations import processing_allowed
    from .valuation_parser import is_valuation_file
    source_job = db.scalar(select(ParseJob).where(ParseJob.document_id == document.id))
    request = (source_job.result or {}).get('manual_reparse') if source_job else None
    manual_reparse = bool(request and request.get('pending') and source_job.status in {'queued', 'processing'} and is_valuation_file(document.filename))
    if not processing_allowed(db, document, manual_reparse=manual_reparse):
        job = db.scalar(select(ParseJob).where(ParseJob.document_id == document.id))
        if job and job.status in {'queued', 'processing'}:
            job.status, job.updated_at = 'skipped', now()
            job.result = {**(job.result or {}), 'skip_reason': '重新解析未执行：操作人员权限已变化或附件已改为非估值资料' if manual_reparse else '来源已停止处理或排队人员权限已变化'}
            if request:
                job.result = {**job.result, 'manual_reparse': {**request, 'pending': False}}
        return job
    if is_valuation_file(document.filename):
        from .valuations import process_valuation_document
        if manual_reparse:
            from .models import User
            actor = db.get(User, request['actor_id'])
        return process_valuation_document(db, settings, document, actor, retry=True, manual_reparse=manual_reparse)
    job = db.scalar(
        select(ParseJob).where(ParseJob.document_id == document.id).with_for_update()
    )
    if not job:
        job = ParseJob(manager_id=document.manager_id, document_id=document.id)
        db.add(job)
        db.flush()
    job.status, job.updated_at = "processing", now()
    try:
        metadata = dict(document.metadata_json or {})
        if document.parent_id:
            parent = db.get(Document, document.parent_id)
            if parent:
                metadata = {**(parent.metadata_json or {}), **metadata}
        sender = metadata.get("from", "")
        domain_match = re.search(r"@([A-Za-z0-9.-]+)", sender)
        context = {
            "sender": sender,
            "sender_domain": domain_match.group(1).lower() if domain_match else "",
            "subject": metadata.get("subject", ""),
            "source": document.source,
        }
        result = parse(
            document.filename,
            read_verified(settings, document, action="解析"),
            settings.max_rows,
            context=context,
        )
    except Exception as exc:
        # Preserve raw evidence and expose only bounded parser diagnostics.
        result = {
            "records": [],
            "errors": [{"reason": str(exc)[:300]}],
            "parser_version": "explicit-header-v2",
        }
    if result.get('reference', {}).get('kind') == 'virtual_nav' and not result['errors']:
        from .nav_reference import organize_reference
        organize_reference(db, document, job, result['reference'], actor)
        return job
    imported = []
    for item in result["records"]:
        from .product_identity import share_alias
        try:
            alias = share_alias(db, document.manager_id, item.get('product_code'),
                                item.get('product_name'), item.get('share_class'))
        except ValueError as exc:
            result['errors'].append({'row':item['row_key'], 'reason':str(exc), 'candidate':item})
            continue
        query = select(Product).where(Product.manager_id == document.manager_id,
                                      Product.lifecycle_status != 'archived')
        matched_by_name = False
        if alias:
            from .models import ProductCodeAlias
            mapping = db.get(ProductCodeAlias, (document.manager_id, item['product_code']))
            if document.product_id and document.product_id not in {alias[0].id, mapping.source_product_id}:
                result['errors'].append({'row':item['row_key'], 'reason':'指定产品与份额代码归属不一致'})
                continue
            query = query.where(Product.id == alias[0].id)
            matched_by_name = True
        elif document.product_id:
            query = query.where(Product.id == document.product_id)
        elif item.get("product_code"):
            query = query.where(Product.code == item["product_code"])
        else:
            query = query.where(Product.name == item.get("product_name"))
        matches = list(db.scalars(query))
        if (
            not matches
            and not document.product_id
            and item.get("product_name")
            and result.get("parser_version", "").startswith("custodian:")
        ):
            matches = list(
                db.scalars(
                    select(Product).where(
                        Product.manager_id == document.manager_id,
                        Product.name == item["product_name"],
                        Product.lifecycle_status != 'archived',
                    )
                )
            )
            matched_by_name = len(matches) == 1
        if len(matches) != 1:
            result["errors"].append(
                {
                    "row": item["row_key"],
                    "reason": "产品未建档或名称不唯一，需人工确认产品归属",
                    "candidate": item,
                    "code": "product_missing",
                }
            )
            continue
        product = matches[0]
        if (
            item.get("product_code")
            and product.code != item["product_code"]
            and not matched_by_name
        ):
            result["errors"].append(
                {
                    "row": item["row_key"],
                    "reason": "附件产品代码与指定产品不符，禁止强行关联",
                }
            )
            continue
        if not item.get("product_code") and item.get("product_name") != product.name:
            result["errors"].append(
                {
                    "row": item["row_key"],
                    "reason": "附件产品名称与指定产品不符，禁止强行关联",
                }
            )
            continue
        shares = list(
            db.scalars(select(ShareClass).where(ShareClass.product_id == product.id))
        )
        if item.get("share_class"):
            shares = [s for s in shares if s.name == item["share_class"]]
        if len(shares) != 1:
            result["errors"].append(
                {"row": item["row_key"], "reason": "份额无法唯一识别，需先维护产品份额",
                 "code": "share_missing" if not shares else "share_ambiguous", "candidate": item}
            )
            continue
        # Exact repeats reuse the observation but retain this document and row as evidence.
        db.scalar(select(ShareClass).where(ShareClass.id == shares[0].id).with_for_update())
        identical = next((prior for prior in db.scalars(select(NavRecord).where(
            NavRecord.manager_id == document.manager_id, NavRecord.product_id == product.id,
            NavRecord.share_id == shares[0].id, NavRecord.valuation_date == item["valuation_date"],
            NavRecord.source.notin_(["consolidated", "valuation_table"])))
            if observation(prior) == input_values(item) and not prior.validation
            and (not item.get("currency") or item["currency"] == product.currency)), None)
        if identical:
            attach_source(db, identical, document.id, item["row_key"], item, result.get("parser_version"))
            effective = db.get(EffectiveNav, (shares[0].id, item["valuation_date"]))
            if effective:
                selected = db.get(NavRecord, effective.record_id)
                # Repeated old versions must not reopen an explicitly resolved conflict.
                issue = db.scalar(select(ExceptionTask).where(
                    ExceptionTask.manager_id == document.manager_id,
                    ExceptionTask.dedup_key == f"conflict:{shares[0].id}:{item['valuation_date']}",
                    ExceptionTask.status != "resolved"))
                candidates = [selected, identical]
                if issue:
                    candidates.extend(db.scalars(select(NavRecord).where(
                        NavRecord.id.in_(issue.payload.get("record_ids", [])),
                        NavRecord.manager_id == document.manager_id,
                        NavRecord.share_id == shares[0].id,
                        NavRecord.valuation_date == item["valuation_date"])))
                if not differences(candidates):
                    consolidate(db, candidates, effective, issue, actor)
            imported.append(identical.id)
            continue
        nav = add_nav(
            db,
            document.manager_id,
            product,
            shares[0],
            item,
            actor,
            document,
            item["row_key"],
        )
        imported.append(nav.id)
    job.result = {**result, "record_ids": imported}
    job.status, job.updated_at = ("review" if result["errors"] else "completed"), now()
    if job.status == "completed":
        organize_nav_document(db, document, imported, actor)
    if result["errors"]:
        open_issue(
            db,
            document.manager_id,
            "parse",
            f"parse:{document.id}",
            {"document_id": document.id, "job_id": job.id, "errors": result["errors"]},
            document.product_id,
        )
    else:
        old = db.scalar(
            select(ExceptionTask).where(
                ExceptionTask.manager_id == document.manager_id,
                ExceptionTask.dedup_key == f"parse:{document.id}",
            )
        )
        if old and old.status != "resolved":
            resolve_issue(
                db,
                old,
                {"via": "reparse", "record_ids": imported},
                actor=actor,
                audit_action="exception.parse_resolved",
            )
    audit(
        db,
        actor,
        document.manager_id,
        "document.parsed",
        document.id,
        {"status": job.status, "records": len(imported)},
    )
    return job


def select_effective(db, user, issue, record_id, reversal, reason, revision):
    if issue.status == "resolved":
        raise HTTPException(409, "该待办已经解决")
    record = db.get(NavRecord, record_id)
    if (
        not record
        or record.manager_id != issue.manager_id
        or record.share_id != issue.share_id
        or record.valuation_date != issue.valuation_date
        or record_id not in issue.payload.get("record_ids", [])
    ):
        raise HTTPException(422, "该记录不属于此异常")
    if any(not v.get("overridable") for v in record.validation):
        raise HTTPException(422, "记录有不可豁免的校验错误，需提交正确数据")
    if (reversal or issue.kind == "validation") and not reason.strip():
        raise HTTPException(422, "反账或异常接受必须填写原因")
    db.scalar(
        select(ShareClass).where(ShareClass.id == record.share_id).with_for_update()
    )
    resolve_issue(
        db,
        issue,
        {"record_id": record.id, "reversal": reversal, "reason": reason},
        expected_revision=revision,
    )
    effective = db.get(EffectiveNav, (record.share_id, record.valuation_date))
    old_id = effective.record_id if effective else None
    if not effective:
        effective = EffectiveNav(
            manager_id=record.manager_id,
            share_id=record.share_id,
            valuation_date=record.valuation_date,
            record_id=record.id,
        )
        db.add(effective)
    else:
        effective.record_id, effective.revision = record.id, effective.revision + 1
    effective.reversal = reversal
    audit(
        db,
        user,
        record.manager_id,
        "nav.reversal" if reversal else "nav.selected",
        record.id,
        {
            "before_record_id": old_id,
            "after_record_id": record.id,
            "reason": reason,
            "valuation_date": record.valuation_date,
            "exception_id": issue.id,
        },
    )


def performance(records):
    # Published accumulated NAV is not assumed to be a reinvested total-return index.
    peak = None
    result = []
    for record in records:
        value = Decimal(record.unit_nav)
        peak = max(peak, value) if peak is not None else value
        result.append(
            {
                "date": record.valuation_date,
                "nav": str(value),
                "nav_change": str(value / Decimal(records[0].unit_nav) - 1),
                "nav_drawdown": str(value / peak - 1),
            }
        )
    return result
