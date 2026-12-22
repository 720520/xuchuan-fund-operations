"""Phase-three lightweight subscription, purchase, and redemption matters."""

import csv
import hashlib
import io
import json
import os
import re
import tempfile
import zipfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import delete, false, func, or_, select
from sqlalchemy.orm import aliased

from . import schemas as S
from .db import now
from .models import (
    BusinessMatter,
    BusinessMatterDocument,
    BusinessMatterMail,
    BusinessMatterPackage,
    BusinessMatterShareEvent,
    BusinessMatterTimeline,
    Document,
    Investor,
    InvestorShareEvent,
    MailItem,
    MaterialScope,
    MaterialVersion,
    Product,
    ProductGrant,
    ShareClass,
    User,
)
from .db import uid
from .read_batch import DocumentAccessBatch, ReadBatch
from .security import audit, require, rights
from .operation_rules import matter_rule_expectations
from .opening_settings import validate_matter_opening
from .storage import open_verified, read_verified


MAIN_STATUSES = [
    "draft", "applied", "accepted", "confirmed", "payment_pending", "completed"
]
TERMINAL_STATUSES = {"completed", "failed", "withdrawn"}
DECIMAL_FIELDS = ("requested_amount", "confirmed_amount", "confirmed_shares", "fee_amount")
DATE_FIELDS = (
    "open_date", "application_date", "accepted_date", "confirmation_date", "payment_date"
)


def visible_matter_ids(session, actor, manager_id):
    """Apply the same license/investor/product boundary before counting or paging."""
    access = rights(session, actor, manager_id)
    statement = select(BusinessMatter.id).where(BusinessMatter.manager_id == manager_id)
    if not access["investor_read"] or not access["read"]:
        return statement.where(false())
    if not access["all_products"]:
        statement = statement.where(BusinessMatter.product_id.in_(
            select(ProductGrant.product_id).where(ProductGrant.user_id == actor.id)
        ))
    return statement


def _clean_decimal(value, label):
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError):
        raise HTTPException(422, f"{label}必须是有限十进制数")
    if not parsed.is_finite() or parsed < 0:
        raise HTTPException(422, f"{label}必须是非负有限十进制数")
    return parsed


def _csv_safe(value):
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in {"=", "+", "-", "@"} else text


def _safe_filename(value, fallback="evidence.bin"):
    cleaned = re.sub(r"[\\/\x00-\x1f]", "_", Path(value or "").name).strip(" .")
    return cleaned[:180] or fallback


def _allocate_filename(filename, used):
    original = _safe_filename(filename)
    stem, suffix = os.path.splitext(original)
    candidate, number = original, 2
    while candidate.casefold() in used:
        candidate = f"{stem} ({number}){suffix}"
        number += 1
    used.add(candidate.casefold())
    return candidate


def _timeline_csv(detail, item):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["类型", "时间", "操作人", "事件", "内容"])
    writer.writerow(["事项", item.created_at, "", "当前快照", json.dumps({
        key: detail.get(key) for key in (
            "id", "product_name", "investor_name", "share_name", "business_type",
            "status", "work_status", *DATE_FIELDS, *DECIMAL_FIELDS, "external_business_ref",
            "operation_rule_version_id", "expected_confirmation_date", "expected_payment_date",
            "exception_explanation", "notes", "revision",
        )
    }, ensure_ascii=False)])
    for entry in detail["timeline"]:
        writer.writerow([
            "时间线", _csv_safe(entry["occurred_at"]), _csv_safe(entry.get("actor_name")),
            _csv_safe(entry["event_type"]),
            _csv_safe(json.dumps(entry["details"], ensure_ascii=False, sort_keys=True)),
        ])
    return ("\ufeff" + output.getvalue()).encode("utf-8")


def register_business_matter_routes(app, db, user, settings, get_document, row):
    def permissions(session, actor, matter_or_manager, *, write=False):
        manager_id = (
            matter_or_manager.manager_id
            if isinstance(matter_or_manager, BusinessMatter)
            else matter_or_manager
        )
        product_id = (
            matter_or_manager.product_id
            if isinstance(matter_or_manager, BusinessMatter)
            else None
        )
        require(session, actor, manager_id, "investor_write" if write else "investor_read")
        if write:
            require(session, actor, manager_id, "write")
        elif product_id:
            require(session, actor, manager_id, "read", product_id)

    def matter(session, actor, matter_id, *, lock=False, write=False):
        statement = select(BusinessMatter).where(BusinessMatter.id == matter_id)
        if lock:
            statement = statement.with_for_update()
        item = session.scalar(statement)
        if not item:
            raise HTTPException(404, "业务事项不存在")
        permissions(session, actor, item, write=write)
        return item

    def check_revision(item, revision):
        if item.revision != revision:
            raise HTTPException(409, "记录已被修改，请刷新后重试")

    def validate_entities(session, actor, manager_id, payload):
        product = session.scalar(select(Product).where(
            Product.id == payload.product_id, Product.manager_id == manager_id
        ))
        investor = session.scalar(select(Investor).where(
            Investor.id == payload.investor_id, Investor.manager_id == manager_id
        ))
        if not product or not investor:
            raise HTTPException(422, "产品或投资者不存在或不属于当前牌照")
        require(session, actor, manager_id, "read", product.id)
        if payload.share_id and not session.scalar(select(ShareClass.id).where(
            ShareClass.id == payload.share_id,
            ShareClass.manager_id == manager_id,
            ShareClass.product_id == product.id,
        )):
            raise HTTPException(422, "份额类别不存在或不属于所选产品")
        return product, investor

    def values(payload):
        result = {
            "product_id": payload.product_id,
            "investor_id": payload.investor_id,
            "share_id": payload.share_id,
            "business_type": payload.business_type,
            "external_business_ref": payload.external_business_ref,
            "exception_explanation": payload.exception_explanation,
            "notes": payload.notes,
        }
        for field in DATE_FIELDS:
            value = getattr(payload, field)
            result[field] = value.isoformat() if isinstance(value, date) else None
        labels = {
            "requested_amount": "申请金额", "confirmed_amount": "确认金额",
            "confirmed_shares": "确认份额", "fee_amount": "费用",
        }
        for field in DECIMAL_FIELDS:
            result[field] = _clean_decimal(getattr(payload, field), labels[field])
        return result

    def add_timeline(session, item, actor, event_type, details):
        entry = BusinessMatterTimeline(
            manager_id=item.manager_id,
            business_matter_id=item.id,
            event_type=event_type,
            actor_id=actor.id if actor else None,
            occurred_at=now(),
            details=details,
        )
        session.add(entry)
        return entry

    def link_source_mail(session, item, document, actor):
        mail = session.scalar(select(MailItem).where(
            MailItem.manager_id == item.manager_id,
            MailItem.document_id == (document.parent_id or document.id),
        ))
        if mail and not session.scalar(select(BusinessMatterMail.id).where(
            BusinessMatterMail.business_matter_id == item.id, BusinessMatterMail.mail_item_id == mail.id,
        )):
            get_document(session, actor, mail.document_id)
            session.add(BusinessMatterMail(manager_id=item.manager_id, business_matter_id=item.id,
                mail_item_id=mail.id, created_by=actor.id, created_at=now()))
            add_timeline(session, item, actor, "mail_linked", {"mail_item_id": mail.id, "source": "attachment"})

    def add_document_scope(session, item, document, actor):
        link_source_mail(session, item, document, actor)
        logical_id = session.scalar(select(MaterialVersion.logical_material_id).where(
            MaterialVersion.document_id == document.id
        ))
        if logical_id and not session.scalar(select(MaterialScope.id).where(
            MaterialScope.logical_material_id == logical_id,
            MaterialScope.scope_type == "business",
            MaterialScope.scope_id == item.id,
        )):
            session.add(MaterialScope(
                manager_id=item.manager_id, logical_material_id=logical_id,
                scope_type="business", scope_id=item.id,
                created_by=actor.id, created_at=now(),
            ))

    def touch(item, actor):
        item.revision += 1
        item.updated_by = actor.id
        item.updated_at = now()

    def matter_warnings(session, records, *, actor=None):
        """Look beyond this page for duplicates. Only writes check hidden conflicts."""
        if not records:
            return {}
        manager_id = records[0].manager_id
        ids = [item.id for item in records]
        visible = visible_matter_ids(session, actor, manager_id) if actor is not None else None
        refs = {item.external_business_ref for item in records if item.external_business_ref}
        by_ref = {}
        if refs:
            query = select(BusinessMatter.external_business_ref, BusinessMatter.id).where(
                BusinessMatter.manager_id == manager_id,
                BusinessMatter.external_business_ref.in_(refs),
            )
            if visible is not None:
                query = query.where(BusinessMatter.id.in_(visible))
            for ref, related_id in session.execute(query):
                by_ref.setdefault(ref, set()).add(related_id)

        link = BusinessMatterDocument
        other = aliased(BusinessMatterDocument)
        query = select(link.business_matter_id, other.business_matter_id).join(
            other, (other.document_id == link.document_id) & (other.manager_id == link.manager_id)
        ).where(
            link.manager_id == manager_id, link.business_matter_id.in_(ids),
            link.evidence_role == "confirmation", other.evidence_role == "confirmation",
            other.business_matter_id != link.business_matter_id,
        )
        if visible is not None:
            query = query.where(other.business_matter_id.in_(visible))
        by_confirmation = {}
        for matter_id, related_id in session.execute(query):
            by_confirmation.setdefault(matter_id, set()).add(related_id)

        # Keep decimal arithmetic in Python, including a real zero vs. no comparable event.
        units = {}
        event_link = BusinessMatterShareEvent
        for matter_id, delta in session.execute(
            select(event_link.business_matter_id, InvestorShareEvent.units_delta)
            .join(InvestorShareEvent, InvestorShareEvent.id == event_link.share_event_id)
            .where(event_link.manager_id == manager_id, event_link.business_matter_id.in_(ids),
                   InvestorShareEvent.units_delta.is_not(None))
        ):
            units[matter_id] = units.get(matter_id, Decimal("0")) + abs(delta)

        result = {}
        for item in records:
            warnings = []
            duplicate_ids = by_ref.get(item.external_business_ref, set()) - {item.id}
            if duplicate_ids:
                warnings.append({
                    "code": "duplicate_external_ref",
                    "message": "外部业务编号已被其他事项使用",
                    "related_ids": sorted(duplicate_ids),
                })
            if item.id in by_confirmation:
                warnings.append({
                    "code": "duplicate_confirmation_document",
                    "message": "确认材料已关联其他业务事项",
                    "related_ids": sorted(by_confirmation[item.id]),
                })
            if (item.requested_amount is not None and item.confirmed_amount is not None
                    and item.requested_amount != item.confirmed_amount):
                warnings.append({"code": "amount_mismatch", "message": "申请金额与确认金额不一致"})
            if (item.confirmed_shares is not None and item.id in units
                    and units[item.id] != item.confirmed_shares):
                warnings.append({"code": "shares_mismatch", "message": "确认份额与已关联份额流水不一致"})
            result[item.id] = warnings
        return result

    def summaries(session, actor, records):
        batch = ReadBatch(session)
        products = batch.load(Product, (item.product_id for item in records))
        investors = batch.load(Investor, (item.investor_id for item in records))
        shares = batch.load(ShareClass, (item.share_id for item in records))
        warnings = matter_warnings(session, records, actor=actor)
        return [{
            **row(item),
            "product_name": products[item.product_id].name,
            "investor_name": investors[item.investor_id].display_name,
            "share_name": shares[item.share_id].name if item.share_id else None,
            "warnings": warnings[item.id],
        } for item in records]

    def result(session, actor, item):
        base = summaries(session, actor, [item])[0]
        documents = list(session.scalars(select(BusinessMatterDocument).where(
            BusinessMatterDocument.business_matter_id == item.id
        ).order_by(BusinessMatterDocument.created_at, BusinessMatterDocument.id)))
        sources = DocumentAccessBatch(session, (link.document_id for link in documents))
        document_results = []
        for link in documents:
            document = get_document(session, actor, link.document_id, sources=sources)
            document_results.append({
                **row(link), "filename": document.filename, "size": document.size,
                "media_type": document.media_type,
            })
        mails = list(session.scalars(select(BusinessMatterMail).where(
            BusinessMatterMail.business_matter_id == item.id
        ).order_by(BusinessMatterMail.created_at, BusinessMatterMail.id)))
        linked_mails = sources.load(MailItem, (link.mail_item_id for link in mails))
        sources.load(Document, (mail.document_id for mail in linked_mails.values() if mail))
        mail_results = []
        for link in mails:
            mail = linked_mails[link.mail_item_id]
            if mail:
                mail_document = sources.get(Document, mail.document_id)
                mail_results.append({
                    **row(link), "subject": mail.title, "sender": mail.sender,
                    "received_at": mail_document.received_at if mail_document else mail.created_at,
                })
        event_links = list(session.scalars(select(BusinessMatterShareEvent).where(
            BusinessMatterShareEvent.business_matter_id == item.id
        ).order_by(BusinessMatterShareEvent.created_at, BusinessMatterShareEvent.id)))
        events = sources.load(InvestorShareEvent, (link.share_event_id for link in event_links))
        share_events = []
        for link in event_links:
            event = events[link.share_event_id]
            if event:
                share_events.append({**row(link), "event": row(event)})
        timeline = list(session.scalars(select(BusinessMatterTimeline).where(
            BusinessMatterTimeline.business_matter_id == item.id
        ).order_by(BusinessMatterTimeline.occurred_at, BusinessMatterTimeline.id)))
        actor_ids = {entry.actor_id for entry in timeline if entry.actor_id}
        actor_names = {
            record.id: record.name
            for record in session.scalars(select(User).where(User.id.in_(actor_ids)))
        } if actor_ids else {}
        base.update({
            "documents": document_results,
            "mails": mail_results,
            "share_events": share_events,
            "timeline": [{**row(entry), "actor_name": actor_names.get(entry.actor_id)} for entry in timeline],
            "packages": [
                {
                    **row(package, {"storage_key", "manifest_json"}),
                    "download_url": f"/business-matter-packages/{package.id}/download",
                }
                for package in session.scalars(select(BusinessMatterPackage).where(
                    BusinessMatterPackage.business_matter_id == item.id
                ).order_by(BusinessMatterPackage.created_at.desc(), BusinessMatterPackage.id.desc()))
            ],
        })
        return base

    @app.get("/api/managers/{manager_id}/business-matters")
    def list_matters(
        manager_id: str,
        product_id: str | None = None,
        investor_id: str | None = None,
        status: str | None = None,
        work_status: str | None = Query(None, pattern="^(pending|completed|cancelled)$"),
        business_type: str | None = None,
        q: str | None = None,
        paginated: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        session=Depends(db, scope="function"),
        actor=Depends(user),
    ):
        permissions(session, actor, manager_id)
        statement = select(BusinessMatter).where(
            BusinessMatter.id.in_(visible_matter_ids(session, actor, manager_id))
        )
        if product_id:
            require(session, actor, manager_id, "read", product_id)
            statement = statement.where(BusinessMatter.product_id == product_id)
        if investor_id:
            statement = statement.where(BusinessMatter.investor_id == investor_id)
        if status:
            statement = statement.where(BusinessMatter.status == status)
        if work_status:
            statement = statement.where(BusinessMatter.work_status == work_status)
        if business_type:
            statement = statement.where(BusinessMatter.business_type == business_type)
        if q:
            term = q.strip()
            statement = statement.join(
                Product,
                (Product.id == BusinessMatter.product_id)
                & (Product.manager_id == BusinessMatter.manager_id),
            ).join(
                Investor,
                (Investor.id == BusinessMatter.investor_id)
                & (Investor.manager_id == BusinessMatter.manager_id),
            ).where(or_(
                BusinessMatter.external_business_ref.icontains(term, autoescape=True),
                Product.code.icontains(term, autoescape=True),
                Product.name.icontains(term, autoescape=True),
                Investor.display_name.icontains(term, autoescape=True),
            ))
        total = session.scalar(select(func.count()).select_from(statement.subquery())) if paginated else None
        records = list(session.scalars(statement.order_by(
            BusinessMatter.updated_at.desc(), BusinessMatter.id
        ).offset(offset).limit(limit)))
        items = summaries(session, actor, records)
        return {"items": items, "total": total, "limit": limit, "offset": offset} if paginated else items

    @app.post("/api/managers/{manager_id}/business-matters")
    def create_matter(
        manager_id: str,
        payload: S.BusinessMatterCreate,
        session=Depends(db, scope="function"),
        actor=Depends(user),
    ):
        permissions(session, actor, manager_id, write=True)
        validate_entities(session, actor, manager_id, payload)
        validate_matter_opening(session, payload)
        data = values(payload)
        rule_dates = matter_rule_expectations(
            session, payload.product_id, payload.business_type,
            payload.open_date or payload.application_date,
        )
        timestamp = now()
        item = BusinessMatter(
            manager_id=manager_id, status="draft", **data, **rule_dates,
            created_by=actor.id, updated_by=actor.id,
            created_at=timestamp, updated_at=timestamp, revision=1,
        )
        session.add(item)
        session.flush()
        if payload.source_document_id:
            document = get_document(session, actor, payload.source_document_id)
            if document.manager_id != manager_id:
                raise HTTPException(422, "原件不属于当前牌照")
            session.add(BusinessMatterDocument(
                manager_id=manager_id, business_matter_id=item.id,
                document_id=document.id, evidence_role=payload.source_document_role,
                created_by=actor.id, created_at=timestamp,
            ))
            add_document_scope(session, item, document, actor)
        add_timeline(session, item, actor, "created", {
            "status": "draft", "business_type": item.business_type,
            "source_document_id": payload.source_document_id,
            "operation_rule_version_id": item.operation_rule_version_id,
            "expected_confirmation_date": item.expected_confirmation_date,
            "expected_payment_date": item.expected_payment_date,
        })
        audit(session, actor, manager_id, "business_matter.created", item.id, {
            "product_id": item.product_id, "investor_id": item.investor_id,
            "business_type": item.business_type,
        })
        session.flush()
        return result(session, actor, item)

    @app.get("/api/business-matters/{matter_id}")
    def get_matter(matter_id: str, session=Depends(db, scope="function"), actor=Depends(user)):
        return result(session, actor, matter(session, actor, matter_id))

    @app.put("/api/business-matters/{matter_id}")
    def update_matter(
        matter_id: str,
        payload: S.BusinessMatterUpdate,
        session=Depends(db, scope="function"),
        actor=Depends(user),
    ):
        item = matter(session, actor, matter_id, lock=True, write=True)
        check_revision(item, payload.revision)
        if item.status in TERMINAL_STATUSES or item.work_status != "pending":
            raise HTTPException(409, "终态业务事项不能再修改")
        validate_entities(session, actor, item.manager_id, payload)
        validate_matter_opening(session, payload)
        data = values(payload)
        identity_fields = {"product_id", "investor_id", "share_id", "business_type"}
        identity_changed = any(
            getattr(item, field) != data[field] for field in identity_fields
        )
        if identity_changed and item.status != "draft":
            raise HTTPException(409, "业务身份只能在草稿状态调整")
        if identity_changed and any(session.scalar(select(model.id).where(
            model.business_matter_id == item.id
        ).limit(1)) for model in (
            BusinessMatterDocument, BusinessMatterMail, BusinessMatterShareEvent
        )):
            raise HTTPException(409, "事项已关联证据，请先解除关联再调整产品、投资者或份额")
        changed = {}
        for field, value in data.items():
            before = getattr(item, field)
            if before != value:
                changed[field] = {"before": str(before) if before is not None else None,
                                  "after": str(value) if value is not None else None}
                setattr(item, field, value)
        if any(field in changed for field in (
            "product_id", "business_type", "open_date", "application_date"
        )):
            rule_dates = matter_rule_expectations(
                session, item.product_id, item.business_type,
                date.fromisoformat(item.open_date or item.application_date)
                if (item.open_date or item.application_date) else None,
            )
            for field, value in rule_dates.items():
                before = getattr(item, field)
                if before != value:
                    changed[field] = {
                        "before": str(before) if before is not None else None,
                        "after": str(value) if value is not None else None,
                    }
                    setattr(item, field, value)
        protected = {"confirmation_date", "payment_date", "confirmed_amount", "confirmed_shares", "fee_amount"}
        if any(field in protected and change["before"] is not None for field, change in changed.items()) and not payload.reason.strip():
            raise HTTPException(422, "更正已记录的确认或付款数据需要填写修改原因")
        if not changed:
            raise HTTPException(422, "没有可保存的变更")
        touch(item, actor)
        add_timeline(session, item, actor, "fields_updated", {
            "reason": payload.reason, "changes": changed,
        })
        audit(session, actor, item.manager_id, "business_matter.updated", item.id, {
            "changed_fields": sorted(changed), "reason": payload.reason,
        })
        session.flush()
        return result(session, actor, item)

    @app.put("/api/business-matters/{matter_id}/work-status")
    def set_work_status(matter_id: str, payload: S.BusinessWorkStatusUpdate,
                        session=Depends(db, scope="function"), actor=Depends(user)):
        item = matter(session, actor, matter_id, lock=True, write=True)
        check_revision(item, payload.revision)
        if item.status in TERMINAL_STATUSES:
            raise HTTPException(409, "历史终态业务保持只读")
        if payload.work_status == item.work_status:
            raise HTTPException(422, "跟进状态没有变化")
        if payload.exception_explanation is not None:
            if (item.work_status != "pending" or payload.work_status != "completed"
                    or item.exception_explanation.strip()):
                raise HTTPException(422, "仅可在办结待跟进记录时补填尚未记录的差异说明")
            # The explanation and completion share one lock, revision and transaction.
            changes = {"exception_explanation": {
                "before": item.exception_explanation, "after": payload.exception_explanation,
            }}
            item.exception_explanation = payload.exception_explanation
            add_timeline(session, item, actor, "fields_updated", {
                "reason": "办结时补充差异说明", "changes": changes,
            })
            audit(session, actor, item.manager_id, "business_matter.updated", item.id, {
                "changed_fields": list(changes), "reason": "办结时补充差异说明",
            })
        if (payload.work_status == "completed" and not item.exception_explanation.strip()
                and matter_warnings(session, [item])[item.id]):
            raise HTTPException(422, "存在重复或数值差异，请先填写差异说明")
        previous = item.work_status
        item.work_status = payload.work_status
        touch(item, actor)
        detail = {"from": previous, "to": item.work_status, "reason": payload.reason,
                  "meaning": "工作跟进状态，不代表托管确认或资金到账"}
        add_timeline(session, item, actor, "work_status_changed", detail)
        audit(session, actor, item.manager_id, "business_matter.work_status_changed", item.id, detail)
        session.flush()
        return result(session, actor, item)

    @app.post("/api/business-matters/{matter_id}/upload", status_code=201)
    async def upload_matter_document(matter_id: str, file: UploadFile = File(...),
                                    session=Depends(db, scope="function"), actor=Depends(user)):
        from .simple_archive import save_original
        content = await file.read(settings.max_upload + 1)
        await file.close()
        item = matter(session, actor, matter_id, lock=True, write=True)
        if item.status in TERMINAL_STATUSES or item.work_status != "pending":
            raise HTTPException(409, "请先恢复跟进，再添加资料")
        doc, duplicate = save_original(session, settings, item.manager_id, file.filename or "附件", content,
                                       actor, item.product_id, item.investor_id)
        linked = session.scalar(select(BusinessMatterDocument.id).where(
            BusinessMatterDocument.business_matter_id == item.id, BusinessMatterDocument.document_id == doc.id))
        if not linked:
            session.add(BusinessMatterDocument(manager_id=item.manager_id, business_matter_id=item.id,
                document_id=doc.id, evidence_role="other", created_by=actor.id, created_at=now()))
            touch(item, actor)
            add_timeline(session, item, actor, "document_linked", {"document_id": doc.id, "source": "upload"})
            audit(session, actor, item.manager_id, "business_matter.document_linked", item.id, {"document_id": doc.id})
        return {"id": doc.id, "duplicate": duplicate}

    @app.post("/api/business-matters/{matter_id}/transition")
    def transition_matter(
        matter_id: str,
        payload: S.BusinessMatterTransition,
        session=Depends(db, scope="function"),
        actor=Depends(user),
    ):
        item = matter(session, actor, matter_id, lock=True, write=True)
        check_revision(item, payload.revision)
        if item.status in TERMINAL_STATUSES or item.work_status != "pending":
            raise HTTPException(409, "终态业务事项不能再变更状态")
        if payload.status == item.status:
            raise HTTPException(422, "目标状态与当前状态相同")
        skipped = []
        if payload.status in MAIN_STATUSES:
            current_index = MAIN_STATUSES.index(item.status)
            target_index = MAIN_STATUSES.index(payload.status)
            if target_index <= current_index:
                raise HTTPException(422, "主流程状态不能倒退")
            skipped = MAIN_STATUSES[current_index + 1:target_index]
        elif payload.status not in {"failed", "withdrawn"}:
            raise HTTPException(422, "不支持的目标状态")
        current_warnings = matter_warnings(session, [item])[item.id]
        if payload.status == "completed":
            has_confirmation_document = bool(session.scalar(
                select(BusinessMatterDocument.id).where(
                    BusinessMatterDocument.business_matter_id == item.id,
                    BusinessMatterDocument.evidence_role == "confirmation",
                ).limit(1)
            ))
            has_confirmation_event = bool(session.scalar(
                select(BusinessMatterShareEvent.id)
                .join(InvestorShareEvent, InvestorShareEvent.id == BusinessMatterShareEvent.share_event_id)
                .where(
                    BusinessMatterShareEvent.business_matter_id == item.id,
                    InvestorShareEvent.evidence_stage == "confirmation",
                    InvestorShareEvent.status == "confirmed",
                ).limit(1)
            ))
            if not item.confirmation_date:
                raise HTTPException(422, "完成前必须填写确认日期")
            if not (has_confirmation_document or has_confirmation_event):
                raise HTTPException(422, "完成前必须关联确认单或已确认份额流水")
            if current_warnings and not item.exception_explanation.strip():
                raise HTTPException(422, "存在重复或数值差异，请先填写异常说明")
        previous = item.status
        item.status = payload.status
        if payload.status in TERMINAL_STATUSES:
            item.work_status = "completed" if payload.status == "completed" else "cancelled"
        touch(item, actor)
        add_timeline(session, item, actor, "status_changed", {
            "from": previous, "to": payload.status, "reason": payload.reason,
            "skipped_statuses": skipped, "warnings": current_warnings,
        })
        audit(session, actor, item.manager_id, "business_matter.status_changed", item.id, {
            "from": previous, "to": payload.status, "skipped_statuses": skipped,
            "reason": payload.reason,
        })
        session.flush()
        return result(session, actor, item)

    def add_relation(session, actor, item, relation, event_type, detail):
        session.add(relation)
        touch(item, actor)
        add_timeline(session, item, actor, event_type, detail)
        audit(session, actor, item.manager_id, f"business_matter.{event_type}", item.id, detail)
        session.flush()
        return result(session, actor, item)

    @app.post("/api/business-matters/{matter_id}/documents")
    def link_document(
        matter_id: str, payload: S.BusinessMatterDocumentLink,
        session=Depends(db, scope="function"), actor=Depends(user),
    ):
        item = matter(session, actor, matter_id, lock=True, write=True)
        check_revision(item, payload.revision)
        if item.status in TERMINAL_STATUSES or item.work_status != "pending":
            raise HTTPException(409, "终态业务事项不能调整证据")
        document = get_document(session, actor, payload.document_id)
        if document.manager_id != item.manager_id:
            raise HTTPException(422, "原件不属于业务事项牌照")
        add_document_scope(session, item, document, actor)
        return add_relation(session, actor, item, BusinessMatterDocument(
            manager_id=item.manager_id, business_matter_id=item.id,
            document_id=document.id, evidence_role=payload.evidence_role,
            created_by=actor.id, created_at=now(),
        ), "document_linked", {
            "document_id": document.id, "evidence_role": payload.evidence_role,
        })

    @app.post("/api/business-matters/{matter_id}/mails")
    def link_mail(
        matter_id: str, payload: S.BusinessMatterMailLink,
        session=Depends(db, scope="function"), actor=Depends(user),
    ):
        item = matter(session, actor, matter_id, lock=True, write=True)
        check_revision(item, payload.revision)
        if item.status in TERMINAL_STATUSES or item.work_status != "pending":
            raise HTTPException(409, "终态业务事项不能调整证据")
        mail = session.scalar(select(MailItem).where(
            MailItem.id == payload.mail_item_id, MailItem.manager_id == item.manager_id
        ))
        if not mail:
            raise HTTPException(422, "邮件不存在或不属于当前牌照")
        get_document(session, actor, mail.document_id)
        return add_relation(session, actor, item, BusinessMatterMail(
            manager_id=item.manager_id, business_matter_id=item.id,
            mail_item_id=mail.id, created_by=actor.id, created_at=now(),
        ), "mail_linked", {"mail_item_id": mail.id})

    @app.post("/api/business-matters/{matter_id}/share-events")
    def link_share_event(
        matter_id: str, payload: S.BusinessMatterShareEventLink,
        session=Depends(db, scope="function"), actor=Depends(user),
    ):
        item = matter(session, actor, matter_id, lock=True, write=True)
        check_revision(item, payload.revision)
        if item.status in TERMINAL_STATUSES or item.work_status != "pending":
            raise HTTPException(409, "终态业务事项不能调整证据")
        event = session.scalar(select(InvestorShareEvent).where(
            InvestorShareEvent.id == payload.share_event_id,
            InvestorShareEvent.manager_id == item.manager_id,
            InvestorShareEvent.product_id == item.product_id,
            InvestorShareEvent.investor_id == item.investor_id,
        ))
        if not event or (item.share_id and event.share_id and event.share_id != item.share_id):
            raise HTTPException(422, "份额流水不存在或与事项的产品、投资者、份额类别不一致")
        return add_relation(session, actor, item, BusinessMatterShareEvent(
            manager_id=item.manager_id, business_matter_id=item.id,
            share_event_id=event.id, created_by=actor.id, created_at=now(),
        ), "share_event_linked", {"share_event_id": event.id})

    def remove_relation(session, actor, item, relation_type, link_id, payload):
        model, event_type, target_field = {
            "documents": (BusinessMatterDocument, "document_unlinked", "document_id"),
            "mails": (BusinessMatterMail, "mail_unlinked", "mail_item_id"),
            "share-events": (BusinessMatterShareEvent, "share_event_unlinked", "share_event_id"),
        }[relation_type]
        link = session.scalar(select(model).where(
            model.id == link_id, model.business_matter_id == item.id
        ))
        if not link:
            raise HTTPException(404, "关联不存在")
        detail = {target_field: getattr(link, target_field), "reason": payload.reason}
        if isinstance(link, BusinessMatterDocument):
            detail["evidence_role"] = link.evidence_role
            logical_id = session.scalar(select(MaterialVersion.logical_material_id).where(
                MaterialVersion.document_id == link.document_id
            ))
        else:
            logical_id = None
        session.delete(link)
        session.flush()
        if logical_id and not session.scalar(
            select(BusinessMatterDocument.id)
            .join(MaterialVersion, MaterialVersion.document_id == BusinessMatterDocument.document_id)
            .where(
                BusinessMatterDocument.business_matter_id == item.id,
                MaterialVersion.logical_material_id == logical_id,
            ).limit(1)
        ):
            session.execute(delete(MaterialScope).where(
                MaterialScope.logical_material_id == logical_id,
                MaterialScope.scope_type == "business",
                MaterialScope.scope_id == item.id,
            ))
        touch(item, actor)
        add_timeline(session, item, actor, event_type, detail)
        audit(session, actor, item.manager_id, f"business_matter.{event_type}", item.id, detail)
        session.flush()
        return result(session, actor, item)

    @app.post("/api/business-matters/{matter_id}/{relation_type}/{link_id}/remove")
    def unlink_relation(
        matter_id: str, relation_type: str, link_id: str,
        payload: S.BusinessMatterRelationRemove,
        session=Depends(db, scope="function"), actor=Depends(user),
    ):
        if relation_type not in {"documents", "mails", "share-events"}:
            raise HTTPException(404, "不支持的关联类型")
        item = matter(session, actor, matter_id, lock=True, write=True)
        check_revision(item, payload.revision)
        if item.status in TERMINAL_STATUSES or item.work_status != "pending":
            raise HTTPException(409, "终态业务事项不能调整证据")
        return remove_relation(session, actor, item, relation_type, link_id, payload)

    @app.get("/api/business-matters/{matter_id}/timeline.csv")
    def export_timeline(matter_id: str, session=Depends(db, scope="function"), actor=Depends(user)):
        item = matter(session, actor, matter_id)
        require(session, actor, item.manager_id, "download")
        detail = result(session, actor, item)
        audit(session, actor, item.manager_id, "business_matter.timeline_exported", item.id, {
            "revision": item.revision, "timeline_count": len(detail["timeline"]),
        })
        return Response(
            content=_timeline_csv(detail, item), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="business-matter-{item.id}.csv"'},
        )

    @app.post("/api/business-matters/{matter_id}/evidence-packages", status_code=201)
    def create_evidence_package(
        matter_id: str,
        payload: S.BusinessMatterPackageCreate,
        session=Depends(db, scope="function"),
        actor=Depends(user),
    ):
        item = matter(session, actor, matter_id, lock=True, write=True)
        check_revision(item, payload.revision)
        require(session, actor, item.manager_id, "download")
        detail = result(session, actor, item)

        sources = []
        for link in session.scalars(select(BusinessMatterDocument).where(
            BusinessMatterDocument.business_matter_id == item.id
        ).order_by(BusinessMatterDocument.created_at, BusinessMatterDocument.id)):
            document = get_document(session, actor, link.document_id)
            sources.append((document, {"kind": "document", "role": link.evidence_role, "link_id": link.id}))
        for link in session.scalars(select(BusinessMatterMail).where(
            BusinessMatterMail.business_matter_id == item.id
        ).order_by(BusinessMatterMail.created_at, BusinessMatterMail.id)):
            mail = session.get(MailItem, link.mail_item_id)
            if mail:
                document = get_document(session, actor, mail.document_id)
                sources.append((document, {
                    "kind": "mail", "role": "original_email", "link_id": link.id,
                    "mail_item_id": mail.id, "subject": mail.title,
                }))
        if not sources:
            raise HTTPException(422, "业务事项尚未关联资料或邮件，不能生成证据包")

        used = {"业务事项.json".casefold(), "时间线.csv".casefold(), "文件清单.csv".casefold()}
        evidence = {}
        payloads = []
        for document, relationship in sources:
            existing = evidence.get(document.id)
            if existing:
                existing["relationships"].append(relationship)
                continue
            output_name = f"原件/{len(evidence) + 1:03d}-{_allocate_filename(document.filename, used)}"
            entry = {
                "document_id": document.id,
                "original_filename": document.filename,
                "output_path": output_name,
                "sha256": document.sha256,
                "size": document.size,
                "relationships": [relationship],
            }
            evidence[document.id] = entry
            payloads.append((output_name, read_verified(
                settings, document, subject="业务证据原件", action="生成单笔业务证据包"
            )))

        snapshot = {
            key: detail.get(key) for key in (
                "id", "manager_id", "product_id", "product_name", "investor_id", "investor_name",
                "share_id", "share_name", "business_type", "status", "work_status", *DATE_FIELDS, *DECIMAL_FIELDS,
                "external_business_ref", "operation_rule_version_id", "expected_confirmation_date",
                "expected_payment_date", "operation_rule_note", "exception_explanation", "notes",
                "revision", "created_at", "updated_at",
            )
        }
        manifest = {
            "schema_version": 1,
            "business_matter": snapshot,
            "evidence": list(evidence.values()),
            "share_event_ids": [link["share_event_id"] for link in detail["share_events"]],
            "timeline_entry_ids": [entry["id"] for entry in detail["timeline"]],
            "note": payload.note,
        }
        manifest_rows = []
        for entry in evidence.values():
            manifest_rows.append({
                "document_id": entry["document_id"],
                "original_filename": entry["original_filename"],
                "output_path": entry["output_path"],
                "sha256": entry["sha256"],
                "size": entry["size"],
                "relationships": json.dumps(entry["relationships"], ensure_ascii=False, sort_keys=True),
            })

        package_id = uid()
        package_name = _safe_filename(
            f"{item.external_business_ref or item.id}-业务证据包.zip", "业务证据包.zip"
        )
        directory = settings.storage / item.manager_id / "business-matter-packages"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{package_id}.zip"
        descriptor, temporary = tempfile.mkstemp(prefix="building-", suffix=".zip", dir=directory)
        os.close(descriptor)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as output:
                output.writestr("业务事项.json", json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True))
                output.writestr("时间线.csv", _timeline_csv(detail, item))
                for output_name, content in payloads:
                    output.writestr(output_name, content)
                stream = io.StringIO()
                writer = csv.DictWriter(stream, fieldnames=list(manifest_rows[0]))
                writer.writeheader()
                writer.writerows([{key: _csv_safe(value) for key, value in entry.items()} for entry in manifest_rows])
                output.writestr("文件清单.csv", "\ufeff" + stream.getvalue())
            os.replace(temporary, target)
            target.chmod(0o440)
        except Exception:
            Path(temporary).unlink(missing_ok=True)
            raise

        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        package = BusinessMatterPackage(
            id=package_id,
            manager_id=item.manager_id,
            business_matter_id=item.id,
            matter_revision=payload.revision,
            storage_key=str(target.relative_to(settings.storage)),
            filename=package_name,
            sha256=digest,
            size=target.stat().st_size,
            item_count=len(evidence),
            manifest_json=manifest,
            note=payload.note,
            created_by=actor.id,
        )
        session.add(package)
        touch(item, actor)
        add_timeline(session, item, actor, "evidence_package_created", {
            "package_id": package.id, "matter_revision": package.matter_revision,
            "document_ids": sorted(evidence), "sha256": digest, "note": payload.note,
        })
        audit(session, actor, item.manager_id, "business_matter.evidence_package_created", package.id, {
            "business_matter_id": item.id, "matter_revision": package.matter_revision,
            "document_count": package.item_count, "sha256": digest,
        })
        session.flush()
        return {
            **row(package, {"storage_key", "manifest_json"}),
            "download_url": f"/business-matter-packages/{package.id}/download",
            "business_matter_revision": item.revision,
        }

    @app.get("/api/business-matter-packages/{package_id}/download")
    def download_evidence_package(package_id: str, session=Depends(db, scope="function"), actor=Depends(user)):
        package = session.get(BusinessMatterPackage, package_id)
        if not package:
            raise HTTPException(404, "业务证据包不存在")
        item = matter(session, actor, package.business_matter_id)
        require(session, actor, item.manager_id, "download")
        for entry in package.manifest_json.get("evidence", []):
            get_document(session, actor, entry["document_id"])
        path = open_verified(settings, package, subject="业务证据包", action="下载")
        audit(session, actor, item.manager_id, "business_matter.evidence_package_downloaded", package.id, {
            "business_matter_id": item.id, "matter_revision": package.matter_revision,
        })
        return FileResponse(path, media_type="application/zip", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(package.filename)}"
        })
