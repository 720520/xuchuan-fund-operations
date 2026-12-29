"""File archive display only. No changes to originals, routing or material state."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from .archive_extraction import package_condition
from .models import (
    BusinessMatterDocument,
    Document,
    DocumentMaterial,
    MailAttachmentRoute,
    MailItem,
    MaterialScope,
    MaterialVersion,
    MaterialVersionState,
)


def saved_between(query, start, end):
    """Stored timestamps are UTC. Match the Shanghai dates displayed in the UI."""
    def midnight(day):
        local = datetime.combine(day, datetime.min.time(), ZoneInfo("Asia/Shanghai"))
        return local.astimezone(timezone.utc).isoformat()

    if start and start > date.min:
        query = query.where(Document.received_at >= midnight(start))
    if end and end < date.max:
        query = query.where(Document.received_at < midnight(end + timedelta(days=1)))
    return query


def _data_members(manager_id, visible, linked, attention, archive_id):
    # Extracted mail files have the mail as their parent, not the ZIP. Only
    # group a member if its actual package is still present in the same mail.
    package = aliased(Document)
    # Direct version verification and account/business scopes can be set
    # independently of the original file's automatic classification.
    scoped = select(MaterialScope.logical_material_id).where(
        MaterialScope.manager_id == manager_id, MaterialScope.scope_type != "manager",
    )
    reviewed = select(MaterialVersionState.version_id).where(
        MaterialVersionState.manager_id == manager_id,
        MaterialVersionState.verification_status != "pending_verification",
    )
    protected = select(MaterialVersion.document_id).where(
        MaterialVersion.manager_id == manager_id,
        or_(MaterialVersion.logical_material_id.in_(scoped), MaterialVersion.id.in_(reviewed)),
    )
    member = select(Document.id.label("member_id"), package.id.label("package_id")).join(
        package, package.id == Document.metadata_json["archive_document_id"].as_string()
    ).join(DocumentMaterial, DocumentMaterial.document_id == Document.id).join(
        MailItem, MailItem.document_id == Document.parent_id
    ).where(
        Document.manager_id == manager_id, Document.source == "email",
        func.lower(func.substr(Document.filename, func.length(Document.filename) - 3)).in_((".dbf", ".txt", ".xml")),
        package.id.in_(visible), package.source == "email",
        package.parent_id == Document.parent_id, package_condition(package),
        MailItem.manager_id == manager_id,
        MailItem.category.in_(("unknown", "futures_settlement", "reconciliation_data")),
        DocumentMaterial.organization_source == "automatic",
        DocumentMaterial.status == "pending", DocumentMaterial.category == "other",
        DocumentMaterial.material_type.is_(None), ~linked, ~attention, ~Document.id.in_(protected),
        ~Document.id.in_(select(BusinessMatterDocument.document_id).where(
            BusinessMatterDocument.manager_id == manager_id)),
        ~Document.id.in_(select(MailAttachmentRoute.document_id).where(
            MailAttachmentRoute.manager_id == manager_id,
            MailAttachmentRoute.confirmed_business_matter_id.is_not(None))),
    )
    if archive_id:
        member = member.where(package.id == archive_id)
    return member.cte("data_members")


def archive_page(session, filtered, *, manager_id, visible, linked, attention,
                 archive_condition, archive_id, searching, offset, limit):
    """Apply display grouping before counting and paging, only in the archive view."""
    rows = filtered
    if visible is not None:
        members = _data_members(manager_id, visible, linked, attention, archive_id)
        if archive_id:
            rows = rows.where(Document.id.in_(select(members.c.member_id)))
        else:
            groups = select(
                members.c.package_id, func.count().label("folded_count")
            ).group_by(members.c.package_id).subquery()
            ordinary = ~archive_condition
            if not searching:
                ordinary &= ~Document.id.in_(select(members.c.member_id))
            rows = rows.outerjoin(groups, groups.c.package_id == Document.id).where(
                or_(ordinary, groups.c.package_id.is_not(None))
            ).add_columns(groups.c.folded_count)
    else:
        rows = rows.where(~archive_condition)

    # A single snapshot for the page and its total. Don't load extraction
    # results or material details for the thousands of hidden members.
    page = session.execute(rows.add_columns(func.count().over().label("total")).order_by(
        Document.received_at.desc(), Document.id.desc()
    ).offset(offset).limit(limit)).mappings().all()
    if not page:
        total = session.scalar(select(func.count()).select_from(rows.subquery())) if offset else 0
        return [], {}, total
    ids = [item["id"] for item in page]
    by_id = {doc.id: doc for doc in session.scalars(select(Document).where(Document.id.in_(ids)))}
    counts = {item["id"]: item["folded_count"] for item in page if item.get("folded_count")}
    return [by_id[key] for key in ids], counts, page[0]["total"]
