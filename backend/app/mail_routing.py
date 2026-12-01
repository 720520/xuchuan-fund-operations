"""Attachment-level, explainable mail routing with human-only confirmation."""

import logging
import re
from time import perf_counter
from email.utils import parseaddr

from fastapi import Depends, HTTPException, Query
from sqlalchemy import func, or_, select

from . import schemas as S
from .business_matters import visible_matter_ids
from .db import now
from .models import (
    BusinessMatter,
    BusinessMatterDocument,
    BusinessMatterMail,
    BusinessMatterTimeline,
    Document,
    Investor,
    MailAttachmentCandidate,
    MailAttachmentDecision,
    MailAttachmentRoute,
    MailItem,
    MailMatchRule,
    Product,
)
from .security import audit, require


CATEGORY_LABELS = {
    "subscription_redemption_confirmation": "申赎确认",
    "account_opening_feedback": "开户反馈",
    "contract": "合同",
    "nav": "净值",
    "ordinary_notice": "普通通知",
    "pending": "待整理",
}
TERMINAL_STATUSES = {"completed", "failed", "withdrawn"}
log = logging.getLogger(__name__)


def _lower(value):
    return str(value or "").strip().lower()


def _sender_domain(sender):
    address = parseaddr(sender or "")[1]
    return address.rsplit("@", 1)[-1].lower() if "@" in address else ""


def _contains(text, token):
    return bool(token and _lower(token) in _lower(text))


def classify_attachment(filename, subject, excerpt):
    """Filename leads so two attachments in one mail may be routed differently."""
    name = _lower(filename)
    combined = f"{name} {_lower(subject)} {_lower(excerpt)}"
    if any(word in name for word in ("净值", "估值", "nav")) or (
        name.endswith((".xls", ".xlsx", ".xlsm", ".csv"))
        and any(word in combined for word in ("净值", "估值", "nav"))
    ):
        return "nav", "high" if any(word in name for word in ("净值", "估值", "nav")) else "medium"
    if any(word in name for word in ("认购", "申购", "赎回")) and any(
        word in combined for word in ("确认", "回执", "受理", "成交")
    ):
        return "subscription_redemption_confirmation", "high"
    if any(word in combined for word in ("认购确认", "申购确认", "赎回确认", "业务确认", "交易确认")):
        return "subscription_redemption_confirmation", "medium"
    if any(word in name for word in ("开户", "账户")) and any(
        word in combined for word in ("反馈", "回执", "补件", "结果", "通知")
    ):
        return "account_opening_feedback", "high"
    if any(word in combined for word in ("开户反馈", "开户回执", "开户补件")):
        return "account_opening_feedback", "medium"
    if any(word in name for word in ("合同", "协议", "contract")):
        return "contract", "high"
    if any(word in name for word in ("通知", "公告", "说明", "notice")):
        return "ordinary_notice", "medium"
    return "pending", "low"


def _confidence(score):
    return "high" if score >= 70 else "medium" if score >= 40 else "low"


def _candidate_status(session, route_id):
    scores = list(session.scalars(
        select(MailAttachmentCandidate.score)
        .where(MailAttachmentCandidate.route_id == route_id)
        .order_by(MailAttachmentCandidate.score.desc(), MailAttachmentCandidate.id)
    ))
    unique_top = len(scores) == 1 or (len(scores) > 1 and scores[0] - scores[1] >= 15)
    return "suggested" if scores and scores[0] >= 40 and unique_top else "pending"


def _matter_candidates(session, route, item, document):
    subject, filename, excerpt = item.title, document.filename, item.excerpt
    text = f"{subject} {filename} {excerpt}"
    sender_domain = _sender_domain(item.sender)
    matters = list(session.scalars(
        select(BusinessMatter).where(BusinessMatter.manager_id == route.manager_id)
        .order_by(BusinessMatter.created_at.desc())
    ))
    products = {p.id: p for p in session.scalars(
        select(Product).where(Product.manager_id == route.manager_id)
    )}
    investors = {i.id: i for i in session.scalars(
        select(Investor).where(Investor.manager_id == route.manager_id)
    )}
    rules = list(session.scalars(select(MailMatchRule).where(
        MailMatchRule.manager_id == route.manager_id, MailMatchRule.active.is_(True)
    )))
    type_words = {
        "subscription": ("认购",), "purchase": ("申购",), "redemption": ("赎回",)
    }
    ranked = []
    for matter in matters:
        score, reasons = 0, []
        product, investor = products.get(matter.product_id), investors.get(matter.investor_id)
        if matter.external_business_ref and _contains(text, matter.external_business_ref):
            score += 70
            reasons.append({"code": "external_business_ref", "message": "外部业务编号精确命中"})
        if product and len(product.code or "") >= 3 and _contains(text, product.code):
            score += 35
            reasons.append({"code": "product_code", "message": "产品代码命中"})
        if product and len(product.name or "") >= 3 and _contains(text, product.name):
            score += 22
            reasons.append({"code": "product_name", "message": "产品名称命中"})
        if investor and len(investor.display_name or "") >= 2 and _contains(text, investor.display_name):
            score += 30
            reasons.append({"code": "investor_name", "message": "投资者名称命中"})
        if any(word in text for word in type_words[matter.business_type]):
            score += 12
            reasons.append({"code": "business_type", "message": "业务类型词命中"})
        for rule in rules:
            if rule.product_id and rule.product_id != matter.product_id:
                continue
            if rule.business_type and rule.business_type != matter.business_type:
                continue
            features = []
            if rule.sender_domain:
                features.append(rule.sender_domain == sender_domain)
            if rule.subject_token:
                features.append(_contains(subject, rule.subject_token))
            if rule.filename_token:
                features.append(_contains(filename, rule.filename_token))
            if rule.category:
                features.append(rule.category == route.category)
            if features and all(features):
                score += 35
                reasons.append({"code": "manual_rule", "message": "命中人工确认规则"})
        if score:
            ranked.append((min(100, score), matter, reasons))
    ranked.sort(key=lambda value: (-value[0], value[1].created_at, value[1].id))
    return ranked[:3]


def ensure_attachment_routes(session, item):
    """Idempotently backfill routes for every archived attachment of a mail item."""
    from .archive_extraction import mail_attachment_condition
    documents = list(session.scalars(select(Document).where(
        Document.manager_id == item.manager_id, mail_attachment_condition(item.document_id)
    ).order_by(Document.received_at, Document.id)))
    created = []
    from .archive_extraction import is_package
    for document in documents:
        if is_package(document.filename):
            continue
        route = session.scalar(select(MailAttachmentRoute).where(
            MailAttachmentRoute.document_id == document.id,
            MailAttachmentRoute.manager_id == item.manager_id,
        ))
        if route:
            continue
        category, level = classify_attachment(document.filename, item.title, item.excerpt)
        duplicate = session.scalar(select(Document).where(
            Document.manager_id == item.manager_id,
            Document.source == "email",
            Document.sha256 == document.sha256,
            Document.id != document.id,
            Document.parent_id.is_not(None),
            Document.received_at <= document.received_at,
        ).order_by(Document.received_at, Document.id).limit(1))
        route = MailAttachmentRoute(
            manager_id=item.manager_id, mail_item_id=item.id, document_id=document.id,
            category=category, classification_source="rule", confidence_level=level,
            status="pending", duplicate_of_document_id=duplicate.id if duplicate else None,
            created_at=now(), updated_at=now(), revision=1,
        )
        session.add(route)
        session.flush()
        ranked = _matter_candidates(session, route, item, document)
        for score, matter, reasons in ranked:
            session.add(MailAttachmentCandidate(
                manager_id=item.manager_id, route_id=route.id,
                business_matter_id=matter.id, score=score,
                confidence_level=_confidence(score), reasons=reasons, created_at=now(),
            ))
        if ranked:
            unique_top = len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 15
            if unique_top and ranked[0][0] >= 40:
                route.status = "suggested"
                route.confidence_level = _confidence(ranked[0][0])
        created.append(route)
    return created


def mails_needing_routes(session, manager_id):
    """Find legacy gaps in bulk instead of rescanning every historical email."""
    from .archive_extraction import package_condition
    missing = session.execute(select(
        Document.parent_id, Document.metadata_json['zip_sha256'].as_string(),
    ).where(
        Document.manager_id == manager_id,
        or_(Document.parent_id.is_not(None),
            Document.metadata_json['zip_sha256'].as_string().is_not(None)),
        ~package_condition(),
        ~select(MailAttachmentRoute.id).where(
            MailAttachmentRoute.manager_id == manager_id,
            MailAttachmentRoute.document_id == Document.id,
        ).exists(),
    )).all()
    parents = {parent for parent, _ in missing if parent}
    hashes = sorted({sha for _, sha in missing if sha})
    # Legacy extracted files may link to the package through zip_sha256.
    for offset in range(0, len(hashes), 400):
        parents.update(session.scalars(select(Document.parent_id).where(
            Document.manager_id == manager_id, package_condition(),
            Document.sha256.in_(hashes[offset:offset + 400]),
            Document.parent_id.is_not(None),
        )))
    parents = sorted(parents)
    item_ids = set()
    for offset in range(0, len(parents), 400):
        item_ids.update(session.scalars(select(MailItem.id).where(
            MailItem.manager_id == manager_id,
            MailItem.document_id.in_(parents[offset:offset + 400]),
        )))
    return sorted(item_ids)


def _unlink_created_relations(session, route, matter):
    prior = session.scalar(select(MailAttachmentDecision).where(
        MailAttachmentDecision.route_id == route.id,
        MailAttachmentDecision.business_matter_id == matter.id,
        MailAttachmentDecision.decision.in_(["confirmed", "corrected"]),
    ).order_by(MailAttachmentDecision.created_at.desc(), MailAttachmentDecision.id.desc()).limit(1))
    details = (prior.details or {}) if prior else {}
    if details.get("document_link_created") and details.get("document_link_id"):
        link = session.get(BusinessMatterDocument, details["document_link_id"])
        if link and link.business_matter_id == matter.id:
            session.delete(link)
    if details.get("mail_link_id"):
        other = session.scalar(select(MailAttachmentRoute.id).where(
            MailAttachmentRoute.mail_item_id == route.mail_item_id,
            MailAttachmentRoute.confirmed_business_matter_id == matter.id,
            MailAttachmentRoute.status == "confirmed",
            MailAttachmentRoute.id != route.id,
        ).limit(1))
        link = session.get(BusinessMatterMail, details["mail_link_id"])
        decisions = list(session.scalars(select(MailAttachmentDecision).where(
            MailAttachmentDecision.manager_id == route.manager_id,
            MailAttachmentDecision.business_matter_id == matter.id,
            MailAttachmentDecision.decision.in_(["confirmed", "corrected"]),
        )))
        routing_owned = any(
            (decision.details or {}).get("mail_link_id") == details["mail_link_id"]
            and (decision.details or {}).get("mail_link_created")
            for decision in decisions
        )
        if link and link.business_matter_id == matter.id and not other and routing_owned:
            session.delete(link)
    session.flush()


def _add_relations(session, route, matter, actor):
    role = "confirmation" if route.category == "subscription_redemption_confirmation" else "other"
    document_link = session.scalar(select(BusinessMatterDocument).where(
        BusinessMatterDocument.business_matter_id == matter.id,
        BusinessMatterDocument.document_id == route.document_id,
        BusinessMatterDocument.evidence_role == role,
    ))
    document_created = not document_link
    if not document_link:
        document_link = BusinessMatterDocument(
            manager_id=matter.manager_id, business_matter_id=matter.id,
            document_id=route.document_id, evidence_role=role,
            created_by=actor.id, created_at=now(),
        )
        session.add(document_link)
    mail_link = session.scalar(select(BusinessMatterMail).where(
        BusinessMatterMail.business_matter_id == matter.id,
        BusinessMatterMail.mail_item_id == route.mail_item_id,
    ))
    mail_created = not mail_link
    if not mail_link:
        mail_link = BusinessMatterMail(
            manager_id=matter.manager_id, business_matter_id=matter.id,
            mail_item_id=route.mail_item_id, created_by=actor.id, created_at=now(),
        )
        session.add(mail_link)
    session.flush()
    return {
        "document_link_id": document_link.id, "document_link_created": document_created,
        "mail_link_id": mail_link.id, "mail_link_created": mail_created,
        "evidence_role": role,
    }


def register_mail_routing_routes(app, db, user, row):
    def route_result(session, route, actor):
        document = session.get(Document, route.document_id)
        item = session.get(MailItem, route.mail_item_id)
        visible_ids = visible_matter_ids(session, actor, route.manager_id)
        candidates = []
        for candidate, matter, product, investor in session.execute(
            select(MailAttachmentCandidate, BusinessMatter, Product, Investor)
            .join(BusinessMatter, BusinessMatter.id == MailAttachmentCandidate.business_matter_id)
            .join(Product, Product.id == BusinessMatter.product_id)
            .join(Investor, Investor.id == BusinessMatter.investor_id)
            .where(
                MailAttachmentCandidate.route_id == route.id,
                BusinessMatter.id.in_(visible_ids),
            )
            .order_by(MailAttachmentCandidate.score.desc(), MailAttachmentCandidate.id)
        ):
            candidates.append({
                **row(candidate), "product_name": product.name,
                "investor_name": investor.display_name,
                "business_type": matter.business_type,
                "external_business_ref": matter.external_business_ref,
                "matter_status": matter.status, "matter_revision": matter.revision,
            })
        decision_records = list(session.scalars(
            select(MailAttachmentDecision).where(
                MailAttachmentDecision.route_id == route.id,
                or_(MailAttachmentDecision.business_matter_id.is_(None),
                    MailAttachmentDecision.business_matter_id.in_(visible_ids)),
            )
            .order_by(MailAttachmentDecision.created_at, MailAttachmentDecision.id)
        ))
        previous_ids = {(entry.details or {}).get("previous_business_matter_id") for entry in decision_records} - {None}
        visible_previous = set(session.scalars(visible_ids.where(BusinessMatter.id.in_(previous_ids)))) if previous_ids else set()
        decisions = []
        for entry in decision_records:
            detail = dict(entry.details or {})
            if detail.get("previous_business_matter_id") not in visible_previous:
                detail.pop("previous_business_matter_id", None)
            decisions.append({**row(entry), "details": detail})
        confirmed = session.scalar(select(BusinessMatter).where(
            BusinessMatter.id == route.confirmed_business_matter_id,
            BusinessMatter.id.in_(visible_ids),
        )) if route.confirmed_business_matter_id else None
        return {
            **row(route), "confirmed_business_matter_id": confirmed.id if confirmed else None,
            "filename": document.filename if document else "",
            "size": document.size if document else 0, "sha256": document.sha256 if document else "",
            "mail_subject": item.title if item else "", "mail_sender": item.sender if item else "",
            "mail_created_at": item.created_at if item else route.created_at,
            "category_label": CATEGORY_LABELS.get(route.category, route.category),
            "candidates": candidates, "decisions": decisions,
            "confirmed_matter_revision": confirmed.revision if confirmed else None,
        }

    @app.get("/api/managers/{manager_id}/mail-attachment-routes")
    def list_routes(
        manager_id: str, status: str = Query("all", pattern="^(all|pending|suggested|confirmed|dismissed)$"),
        category: str = "", q: str = Query("", max_length=200),
        paginated: bool = False, offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500), actor=Depends(user), session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "archive")
        require(session, actor, manager_id, "investor_read")
        started = perf_counter()
        scanned = created = 0
        for item_id in mails_needing_routes(session, manager_id):
            item = session.scalar(select(MailItem).where(
                MailItem.id == item_id, MailItem.manager_id == manager_id,
            ).with_for_update())
            scanned += 1
            created += len(ensure_attachment_routes(session, item))
        log.info("Attachment route backfill: scanned=%d created=%d elapsed_ms=%.1f",
                 scanned, created, (perf_counter() - started) * 1000)
        from .archive_extraction import package_condition
        query = select(MailAttachmentRoute).where(MailAttachmentRoute.manager_id == manager_id,
            ~MailAttachmentRoute.document_id.in_(select(Document.id).where(package_condition())))
        query = query.where(or_(
            MailAttachmentRoute.confirmed_business_matter_id.is_(None),
            MailAttachmentRoute.confirmed_business_matter_id.in_(visible_matter_ids(session, actor, manager_id)),
        ))
        if status != "all":
            query = query.where(MailAttachmentRoute.status == status)
        if category:
            if category not in CATEGORY_LABELS:
                raise HTTPException(422, "不支持的附件分类")
            query = query.where(MailAttachmentRoute.category == category)
        if q.strip():
            query = query.join(Document, Document.id == MailAttachmentRoute.document_id).join(
                MailItem, MailItem.id == MailAttachmentRoute.mail_item_id
            ).where(or_(Document.filename.contains(q.strip(), autoescape=True), MailItem.title.contains(q.strip(), autoescape=True)))
        total = session.scalar(select(func.count()).select_from(query.subquery())) if paginated else None
        routes = list(session.scalars(query.order_by(
            MailAttachmentRoute.updated_at.desc(), MailAttachmentRoute.id.desc()
        ).offset(offset).limit(limit)))
        result = {"items": [route_result(session, value, actor) for value in routes], "count": len(routes)}
        if paginated:
            result.update(total=total, limit=limit, offset=offset)
        return result

    @app.post("/api/mail-attachment-routes/dismiss-batch")
    def dismiss_batch(payload: S.MailAttachmentBatchDismiss, actor=Depends(user), session=Depends(db, scope="function")):
        route_ids = sorted(item.route_id for item in payload.items)
        routes = {value.id: value for value in session.scalars(
            select(MailAttachmentRoute).where(MailAttachmentRoute.id.in_(route_ids))
            .order_by(MailAttachmentRoute.id).with_for_update()
        )}
        if len(routes) != len(route_ids):
            raise HTTPException(404, "附件分流记录不存在")
        manager_ids = {value.manager_id for value in routes.values()}
        if len(manager_ids) != 1:
            raise HTTPException(422, "一次只能整理同一牌照的附件")
        manager_id = next(iter(manager_ids))
        require(session, actor, manager_id, "investor_write")
        require(session, actor, manager_id, "write")
        # Validate the entire batch before recording any decision.
        for request in payload.items:
            route = routes[request.route_id]
            if route.revision != request.route_revision:
                raise HTTPException(409, "附件分流已被其他人更新，请刷新后重试")
            if route.confirmed_business_matter_id or route.status not in {"pending", "suggested"}:
                raise HTTPException(409, "仅未关联、尚未整理的附件可以标记已整理")
        for request in payload.items:
            route = routes[request.route_id]
            before = route.status
            route.status, route.updated_at = "dismissed", now()
            route.revision += 1
            session.add(MailAttachmentDecision(
                manager_id=manager_id, route_id=route.id, decision="dismissed",
                actor_id=actor.id, reason=payload.reason,
                details={"before_status": before, "after_status": "dismissed", "without_business_matter": True},
                created_at=now(),
            ))
            audit(session, actor, manager_id, "mail_attachment.dismissed", route.id, {
                "reason": payload.reason, "before_status": before,
                "without_business_matter": True,
            })
        session.flush()
        return {"items": [route_result(session, routes[item.route_id], actor) for item in payload.items]}

    @app.post("/api/mail-attachment-routes/{route_id}/reopen")
    def reopen_route(route_id: str, payload: S.MailAttachmentReopen, actor=Depends(user), session=Depends(db, scope="function")):
        route = session.scalar(select(MailAttachmentRoute).where(
            MailAttachmentRoute.id == route_id
        ).with_for_update())
        if not route:
            raise HTTPException(404, "附件分流记录不存在")
        require(session, actor, route.manager_id, "investor_write")
        require(session, actor, route.manager_id, "write")
        if route.revision != payload.revision:
            raise HTTPException(409, "附件分流已被其他人更新，请刷新后重试")
        if route.status != "dismissed" or route.confirmed_business_matter_id:
            raise HTTPException(409, "仅无需关联的已整理附件可以恢复待整理")
        route.status, route.updated_at = "pending", now()
        route.revision += 1
        session.add(MailAttachmentDecision(
            manager_id=route.manager_id, route_id=route.id, decision="reopened",
            actor_id=actor.id, reason=payload.reason,
            details={"before_status": "dismissed", "after_status": "pending"}, created_at=now(),
        ))
        audit(session, actor, route.manager_id, "mail_attachment.reopened", route.id, {"reason": payload.reason})
        session.flush()
        return route_result(session, route, actor)

    @app.post("/api/mail-attachment-routes/confirm-batch")
    def confirm_batch(payload: S.MailAttachmentBatchConfirm, actor=Depends(user), session=Depends(db, scope="function")):
        route_ids = sorted(item.route_id for item in payload.items)
        routes = {value.id: value for value in session.scalars(
            select(MailAttachmentRoute).where(MailAttachmentRoute.id.in_(route_ids)).order_by(MailAttachmentRoute.id).with_for_update()
        )}
        if len(routes) != len(route_ids):
            raise HTTPException(404, "附件分流记录不存在")
        manager_ids = {value.manager_id for value in routes.values()}
        if len(manager_ids) != 1:
            raise HTTPException(422, "一次只能确认同一牌照的附件")
        manager_id = next(iter(manager_ids))
        require(session, actor, manager_id, "investor_write")
        require(session, actor, manager_id, "write")
        selected_ids = sorted({item.business_matter_id for item in payload.items})
        old_ids = {value.confirmed_business_matter_id for value in routes.values() if value.confirmed_business_matter_id}
        matters = {value.id: value for value in session.scalars(
            select(BusinessMatter).where(BusinessMatter.id.in_(sorted(set(selected_ids) | old_ids))).order_by(BusinessMatter.id).with_for_update()
        )}
        touched = set()
        for request in payload.items:
            route, matter = routes[request.route_id], matters.get(request.business_matter_id)
            if route.revision != request.route_revision:
                raise HTTPException(409, "附件分流已被其他人更新，请刷新后重试")
            if route.status == "dismissed":
                raise HTTPException(409, "附件已标记无需关联，请先恢复待整理")
            if not matter or matter.manager_id != manager_id:
                raise HTTPException(422, "业务事项不存在或不属于当前牌照")
            require(session, actor, manager_id, "read", matter.product_id)
            if matter.revision != request.matter_revision:
                raise HTTPException(409, "业务事项已被其他人更新，请刷新后重试")
            if matter.status in TERMINAL_STATUSES or matter.work_status != "pending":
                raise HTTPException(409, "终态业务事项不能调整证据")
        for request in payload.items:
            route, matter = routes[request.route_id], matters[request.business_matter_id]
            previous_id = route.confirmed_business_matter_id
            if previous_id and previous_id != matter.id:
                previous = matters[previous_id]
                require(session, actor, manager_id, "read", previous.product_id)
                if previous.status in TERMINAL_STATUSES or previous.work_status != "pending":
                    raise HTTPException(409, "原业务事项已进入终态，不能改选")
                _unlink_created_relations(session, route, previous)
                touched.add(previous.id)
            relation_details = _add_relations(session, route, matter, actor)
            decision_type = "corrected" if previous_id and previous_id != matter.id else "confirmed"
            decision = MailAttachmentDecision(
                manager_id=manager_id, route_id=route.id, decision=decision_type,
                business_matter_id=matter.id, actor_id=actor.id, reason=payload.reason,
                details={**relation_details, "previous_business_matter_id": previous_id}, created_at=now(),
            )
            session.add(decision)
            session.flush()
            if payload.save_rule:
                document, item = session.get(Document, route.document_id), session.get(MailItem, route.mail_item_id)
                stem_tokens = [token for token in re.split(r"[^0-9a-zA-Z\u4e00-\u9fff]+", document.filename) if len(token) >= 2]
                domain = _sender_domain(item.sender)
                if domain or stem_tokens:
                    session.add(MailMatchRule(
                        manager_id=manager_id, sender_domain=domain or None,
                        filename_token=(stem_tokens[0][:100] if stem_tokens else None),
                        product_id=matter.product_id, business_type=matter.business_type,
                        category=route.category, created_from_decision_id=decision.id,
                        created_by=actor.id, active=True, created_at=now(), revision=1,
                    ))
            route.confirmed_business_matter_id = matter.id
            route.status = "confirmed"
            route.updated_at = now()
            route.revision += 1
            touched.add(matter.id)
            session.add(BusinessMatterTimeline(
                manager_id=manager_id, business_matter_id=matter.id,
                event_type="mail_attachment_confirmed", actor_id=actor.id, occurred_at=now(),
                details={"route_id": route.id, "document_id": route.document_id,
                         "mail_item_id": route.mail_item_id, "reason": payload.reason,
                         "category": route.category},
            ))
            audit(session, actor, manager_id, "mail_attachment.confirmed", route.id, {
                "business_matter_id": matter.id, "decision": decision_type,
                "save_rule": payload.save_rule,
            })
        for matter_id in touched:
            matter = matters[matter_id]
            matter.revision += 1
            matter.updated_by = actor.id
            matter.updated_at = now()
        session.flush()
        return {"ok": True, "items": [route_result(session, routes[value.route_id], actor) for value in payload.items]}

    @app.put("/api/mail-attachment-routes/{route_id}/classification")
    def correct_classification(route_id: str, payload: S.MailAttachmentClassification, actor=Depends(user), session=Depends(db, scope="function")):
        route = session.scalar(select(MailAttachmentRoute).where(MailAttachmentRoute.id == route_id).with_for_update())
        if not route:
            raise HTTPException(404, "附件分流记录不存在")
        require(session, actor, route.manager_id, "investor_write")
        require(session, actor, route.manager_id, "write")
        if route.revision != payload.revision:
            raise HTTPException(409, "附件分流已被其他人更新，请刷新后重试")
        if route.confirmed_business_matter_id:
            raise HTTPException(409, "请先解除业务关联，再修正附件分类")
        before = route.category
        route.category, route.classification_source = payload.category, "manual"
        route.confidence_level, route.updated_at = "high", now()
        route.revision += 1
        session.add(MailAttachmentDecision(
            manager_id=route.manager_id, route_id=route.id,
            decision="classification_corrected", business_matter_id=route.confirmed_business_matter_id,
            actor_id=actor.id, reason=payload.reason,
            details={"before": before, "after": payload.category}, created_at=now(),
        ))
        audit(session, actor, route.manager_id, "mail_attachment.classification_corrected", route.id, {
            "before": before, "after": payload.category,
        })
        return route_result(session, route, actor)

    @app.post("/api/mail-attachment-routes/{route_id}/unlink")
    def unlink_route(route_id: str, payload: S.MailAttachmentUnlink, actor=Depends(user), session=Depends(db, scope="function")):
        route = session.scalar(select(MailAttachmentRoute).where(MailAttachmentRoute.id == route_id).with_for_update())
        if not route:
            raise HTTPException(404, "附件分流记录不存在")
        require(session, actor, route.manager_id, "investor_write")
        require(session, actor, route.manager_id, "write")
        if route.revision != payload.revision:
            raise HTTPException(409, "附件分流已被其他人更新，请刷新后重试")
        if not route.confirmed_business_matter_id:
            raise HTTPException(409, "附件当前未关联业务事项")
        matter = session.scalar(select(BusinessMatter).where(
            BusinessMatter.id == route.confirmed_business_matter_id
        ).with_for_update())
        require(session, actor, route.manager_id, "read", matter.product_id)
        if matter.revision != payload.matter_revision:
            raise HTTPException(409, "业务事项已被其他人更新，请刷新后重试")
        if matter.status in TERMINAL_STATUSES or matter.work_status != "pending":
            raise HTTPException(409, "终态业务事项不能调整证据")
        old_id = matter.id
        _unlink_created_relations(session, route, matter)
        route.confirmed_business_matter_id = None
        route.status = _candidate_status(session, route.id)
        route.updated_at = now()
        route.revision += 1
        matter.revision += 1
        matter.updated_by, matter.updated_at = actor.id, now()
        session.add(MailAttachmentDecision(
            manager_id=route.manager_id, route_id=route.id, decision="unlinked",
            business_matter_id=old_id, actor_id=actor.id, reason=payload.reason,
            details={"document_id": route.document_id, "mail_item_id": route.mail_item_id}, created_at=now(),
        ))
        session.add(BusinessMatterTimeline(
            manager_id=route.manager_id, business_matter_id=old_id,
            event_type="mail_attachment_unlinked", actor_id=actor.id, occurred_at=now(),
            details={"route_id": route.id, "document_id": route.document_id,
                     "mail_item_id": route.mail_item_id, "reason": payload.reason},
        ))
        audit(session, actor, route.manager_id, "mail_attachment.unlinked", route.id, {
            "business_matter_id": old_id, "reason": payload.reason,
        })
        session.flush()
        return route_result(session, route, actor)
