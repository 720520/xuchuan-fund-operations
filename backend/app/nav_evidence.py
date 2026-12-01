"""Read-only provenance for NAV choices; title hints never decide the effective NAV."""
from sqlalchemy import select

from .models import Document, MailItem, NavSource, ShareClass


def candidate_evidence(db, record, batch=None):
    get = batch.get if batch is not None else db.get
    share = get(ShareClass, record.share_id)
    sources = batch.nav_sources.get(record.id, []) if batch is not None else list(
        db.scalars(select(NavSource).where(NavSource.record_id == record.id,
                                         NavSource.manager_id == record.manager_id)))
    references = [(record.document_id, record.row_key)] if record.document_id else []
    references.extend((s.document_id, s.row_key) for s in sources if s.manager_id == record.manager_id)
    evidence, seen = [], set()
    for document_id, row_key in references:
        if (document_id, row_key) in seen:
            continue
        seen.add((document_id, row_key))
        document = get(Document, document_id)
        if not document or document.manager_id != record.manager_id:
            continue
        current, visited, mail = document, set(), None
        while current and current.manager_id == record.manager_id and current.id not in visited:
            visited.add(current.id)
            mail = batch.mail_for_document(current.id) if batch is not None else db.scalar(
                select(MailItem).where(MailItem.document_id == current.id,
                                       MailItem.manager_id == record.manager_id))
            if mail and mail.manager_id == record.manager_id:
                break
            mail = None
            current = get(Document, current.parent_id) if current.parent_id else None
        evidence.append({
            'document_id': document.id, 'filename': document.filename,
            'row_key': row_key, 'received_at': document.received_at,
            'mail_item_id': mail.id if mail else None,
            'mail_title': mail.title if mail else None,
            'mail_category': mail.category if mail else None,
            'sender': mail.sender if mail else None,
        })
    return {'share_name': share.name if share and share.manager_id == record.manager_id else None,
            'evidence': evidence}
