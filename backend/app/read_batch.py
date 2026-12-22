"""Short-lived lookup tables for serializing one read result.

Never retain these across requests or reuse them after business mutations.
Chunk IN queries so large histories also work within database parameter limits.
"""
from sqlalchemy import inspect, select

from .models import (
    ArchiveExtractionJob, Document, DocumentMaterial, Investor,
    InvestorPositionSnapshot, InvestorShareEvent, MailItem, NavRecord, NavSource,
    Product, ReceiptExpectation, ShareClass, User, ValuationImport,
)


def chunks(values, size=500):
    values = list(dict.fromkeys(value for value in values if value is not None))
    for offset in range(0, len(values), size):
        yield values[offset:offset + size]


class ReadBatch:
    def __init__(self, session):
        self.session = session
        self.records = {}
        self.mails = {}

    def load(self, model, ids):
        records = self.records.setdefault(model, {})
        key = inspect(model).primary_key[0]
        for batch in chunks(value for value in ids if value not in records):
            records.update(dict.fromkeys(batch))
            for item in self.session.scalars(select(model).where(key.in_(batch))):
                records[getattr(item, key.key)] = item
        return records

    def get(self, model, key):
        if key is None:
            return None
        records = self.records.setdefault(model, {})
        if key not in records:
            records[key] = self.session.get(model, key)
        return records[key]

    def load_documents(self, ids, *, archive_ancestors=False):
        pending = set(ids) - {None}
        visited = set()
        while pending:
            records = self.load(Document, pending)
            visited.update(pending)
            parents = set()
            for key in pending:
                doc = records[key]
                if doc:
                    parents.add(doc.parent_id)
                    if archive_ancestors:
                        parents.add((doc.metadata_json or {}).get('archive_document_id'))
            pending = parents - visited - {None}
        for batch in chunks(visited - self.mails.keys()):
            self.mails.update(dict.fromkeys(batch))
            for mail in self.session.scalars(select(MailItem).where(MailItem.document_id.in_(batch))):
                self.mails[mail.document_id] = mail
                self.records.setdefault(MailItem, {})[mail.id] = mail

    def mail_for_document(self, document_id):
        return self.mails.get(document_id)


class DocumentAccessBatch(ReadBatch):
    """Preload the metadata used by get_document without running ingestion rules."""
    def __init__(self, session, ids, *, originals=None):
        super().__init__(session)
        self.records[Document] = {doc.id: doc for doc in originals or ()}
        self.load_documents(ids, archive_ancestors=originals is not None)
        self.load(DocumentMaterial, self.records[Document])
        self.extraction_parents = None

    def has_extraction(self, document_id):
        if self.extraction_parents is None:
            self.extraction_parents = set()
            for batch in chunks(self.records[Document]):
                self.extraction_parents.update(self.session.scalars(
                    select(Document.parent_id).join(ArchiveExtractionJob,
                        ArchiveExtractionJob.document_id == Document.id)
                    .where(Document.parent_id.in_(batch)).distinct()))
        return document_id in self.extraction_parents


class SourceReadBatch(DocumentAccessBatch):
    def __init__(self, session, documents):
        documents = list(documents)
        super().__init__(session, (doc.id for doc in documents), originals=documents)
        from .valuations import eligible

        self.eligible_documents = set()
        for batch in chunks(self.records[Document]):
            self.eligible_documents.update(session.scalars(
                select(Document.id).where(Document.id.in_(batch), eligible())))


class TaskReadBatch(ReadBatch):
    def __init__(self, session, issues):
        super().__init__(session)
        payloads = [issue.payload for issue in issues]
        self.load(NavRecord, (key for p in payloads for key in p.get('record_ids', [])))
        self.nav_sources = {}
        for ids in chunks(self.records[NavRecord]):
            for source in session.scalars(select(NavSource).where(NavSource.record_id.in_(ids))):
                self.nav_sources.setdefault(source.record_id, []).append(source)
        self.load(ShareClass, (r.share_id for r in self.records[NavRecord].values() if r))
        self.load(ReceiptExpectation, (p.get('expectation_id') for p in payloads))
        self.load(MailItem, (p.get('source_mail_item_id') for p in payloads))
        share_payloads = [issue.payload for issue in issues if issue.kind == 'investor_share']
        self.load(Investor, (p.get('investor_id') for p in share_payloads))
        events = self.load(InvestorShareEvent, (p.get('share_event_id') for p in share_payloads))
        snapshots = self.load(InvestorPositionSnapshot, (p.get('snapshot_id') for p in share_payloads))
        share_rows = [item for item in [*events.values(), *snapshots.values()] if item]
        self.load(Product, [issue.product_id for issue in issues] + [item.product_id for item in share_rows])
        self.load(ShareClass, (item.share_id for item in share_rows))
        self.load(User, (issue.assignee_id for issue in issues))
        self.load(MailItem, (item.source_mail_item_id for item in events.values() if item))
        document_ids = [p.get('document_id') for p in payloads]
        self.load(ValuationImport, document_ids)
        document_ids.extend(item.document_id for item in self.records[NavRecord].values() if item)
        document_ids.extend(source.document_id for sources in self.nav_sources.values() for source in sources)
        document_ids.extend(item.document_id for item in self.records[ReceiptExpectation].values() if item)
        document_ids.extend(item.source_document_id for item in events.values() if item)
        self.load_documents(document_ids)

    def nav_candidates(self, issue):
        records = self.records[NavRecord]
        return sorted((records[key] for key in dict.fromkeys(issue.payload.get('record_ids', []))
            if records.get(key) and records[key].manager_id == issue.manager_id),
            key=lambda record: (record.received_at, record.id))
