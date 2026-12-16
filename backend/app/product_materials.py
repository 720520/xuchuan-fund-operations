"""Read-only grouping of product files; never alter original attribution."""
from sqlalchemy import func, or_, select, union

from .models import (
    Document, DocumentMaterial, InvestorPositionSnapshot, InvestorShareEvent,
    MailAttachmentRoute, MailItem, NavRecord, ValuationImport,
)


def share_source_ids(manager_id, product_id=None):
    snapshots = select(InvestorPositionSnapshot.source_document_id).where(
        InvestorPositionSnapshot.manager_id == manager_id,
        InvestorPositionSnapshot.source_document_id.is_not(None),
    )
    confirmations = select(InvestorShareEvent.source_document_id).where(
        InvestorShareEvent.manager_id == manager_id,
        InvestorShareEvent.source_document_id.is_not(None),
        InvestorShareEvent.evidence_stage.in_(["snapshot", "confirmation"]),
    )
    if product_id:
        snapshots = snapshots.where(InvestorPositionSnapshot.product_id == product_id)
        confirmations = confirmations.where(InvestorShareEvent.product_id == product_id)
    return union(snapshots, confirmations)


def product_file_groups(manager_id):
    """SQL predicates run before counting/pagination, including legacy mail ZIPs."""
    nav_mails = select(MailItem.document_id).where(
        MailItem.manager_id == manager_id,
        MailItem.category.in_(["nav_valuation", "virtual_nav"]),
    )
    nav_mail_ids = select(MailItem.id).where(
        MailItem.manager_id == manager_id,
        MailItem.category.in_(["nav_valuation", "virtual_nav"]),
    )
    containers = select(Document.id).where(
        Document.manager_id == manager_id, Document.parent_id.in_(nav_mails),
    )
    container_hashes = select(Document.sha256).where(
        Document.manager_id == manager_id, Document.parent_id.in_(nav_mails),
    )
    name = func.lower(Document.filename)
    nav = or_(
        Document.id.in_(select(DocumentMaterial.document_id).where(
            DocumentMaterial.manager_id == manager_id, DocumentMaterial.category == "nav_valuation")),
        Document.id.in_(select(NavRecord.document_id).where(
            NavRecord.manager_id == manager_id, NavRecord.document_id.is_not(None))),
        Document.id.in_(select(ValuationImport.document_id).where(ValuationImport.manager_id == manager_id)),
        Document.id.in_(select(MailAttachmentRoute.document_id).where(
            MailAttachmentRoute.manager_id == manager_id,
            or_(MailAttachmentRoute.category == "nav", MailAttachmentRoute.mail_item_id.in_(nav_mail_ids)))),
        Document.parent_id.in_(nav_mails),
        Document.parent_id.in_(containers),
        Document.metadata_json["archive_document_id"].as_string().in_(containers),
        Document.metadata_json["zip_sha256"].as_string().in_(container_hashes),
        name.contains("净值"), name.contains("估值"), name.contains("valuation"),
        name.startswith("nav"), name.contains("_nav"), name.contains("-nav"), name.contains(" nav"),
    )
    shares = or_(
        Document.id.in_(select(DocumentMaterial.document_id).where(
            DocumentMaterial.manager_id == manager_id,
            DocumentMaterial.material_type.in_(["position_statement", "share_confirmation"]))),
        Document.id.in_(share_source_ids(manager_id)),
        Document.id.in_(select(MailAttachmentRoute.document_id).where(
            MailAttachmentRoute.manager_id == manager_id,
            MailAttachmentRoute.category == "subscription_redemption_confirmation")),
        *(name.contains(token) for token in (
            "投资者份额", "投资人份额", "持有人份额", "持有份额", "份额确认", "交易确认",
            "持仓份额", "投资者持仓", "投资人持仓", "申购确认", "认购确认", "赎回确认",
        )),
    )
    # NULL parent IDs / absent JSON keys must not remove ordinary uploaded files.
    return func.coalesce(nav, False), func.coalesce(shares, False)
