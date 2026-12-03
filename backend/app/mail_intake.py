"""Review locally archived mail as a snapshot, without completing business work.

A completion is an immutable audit event. New originals, classifications, task
results or review decisions invalidate its fingerprint; no database reset or
mailbox write is part of this workflow.
"""
import hashlib
import json

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, literal, or_, select

from .db import now
from .models import (
    ArchiveExtractionJob, AuditEvent, Document, DocumentMaterial, DocumentMaterialProduct,
    EffectiveNav, ExceptionTask, InvestorPositionSnapshot, Mailbox, MailItem, MailItemProduct,
    NavRecord, ParseJob, PositionImportJob, Product, ValuationImport, ValuationSnapshot,
)
from .processing_progress import stage_definitions
from .product_candidates import candidate_groups
from .security import audit, require
from .valuations import lock_manager


def mail_document_scope(manager_id):
    roots = select(Document.id).where(Document.manager_id == manager_id,
        Document.source == 'email', Document.media_type == 'message/rfc822').cte('intake_documents', recursive=True)
    # The composite parent FK enforces the same manager along this chain. An
    # extra manager predicate here makes SQLite repeatedly scan that index
    # instead of building an automatic parent index for the recursive join.
    return roots.union(select(Document.id).join(roots, Document.parent_id == roots.c.id))


def intake_summary(session, actor, manager_id, get_document):
    require(session, actor, manager_id, 'archive')
    require(session, actor, manager_id, 'investor_read')
    scope = mail_document_scope(manager_id)
    scoped = select(scope.c.id)
    stamp_parts = []

    def evidence(query):
        rows = [tuple(row) for row in session.execute(query)]
        stamp_parts.append(rows)
        return rows

    docs = evidence(select(Document.id).where(Document.id.in_(scoped)).order_by(Document.id))
    doc_ids = {row[0] for row in docs}
    # Freeze the original set once. Expanding tens of thousands of IDs at every
    # IN clause is both slower and exceeds PostgreSQL's bind-parameter limit.
    # Both supported databases can expand one bound JSON array read-only.
    if session.bind.dialect.name == 'postgresql':
        from sqlalchemy.dialects.postgresql import JSONB
        scoped = select(func.jsonb_array_elements_text(literal(sorted(doc_ids), type_=JSONB)))
    else:
        values = func.json_each(json.dumps(sorted(doc_ids))).table_valued('value')
        scoped = select(values.c.value)
    mails = evidence(select(MailItem.id, MailItem.category, MailItem.handling_mode, MailItem.revision)
        .where(MailItem.manager_id == manager_id, MailItem.document_id.in_(scoped)).order_by(MailItem.id))
    groups = candidate_groups(session, actor, manager_id, get_document, document_ids=doc_ids)
    stamp_parts.append(groups)
    evidence(select(DocumentMaterial.document_id, DocumentMaterial.revision)
        .where(DocumentMaterial.document_id.in_(scoped)).order_by(DocumentMaterial.document_id))
    stages = []
    for key, label, model, pending, success, review in stage_definitions():
        query = select(model.document_id, model.status, model.updated_at).where(
            model.manager_id == manager_id, model.document_id.in_(scoped))
        if model is ParseJob:
            from .worker import allowed_parse_documents
            query = query.where(model.document_id.in_(allowed_parse_documents()))
            for other in (ValuationImport, PositionImportJob, ArchiveExtractionJob):
                query = query.where(~model.document_id.in_(select(other.document_id)))
        rows = evidence(query.order_by(model.document_id))
        stages.append({'key': key, 'label': label, 'pending': sum(r[1] in pending for r in rows),
            'succeeded': sum(r[1] in success for r in rows), 'review': sum(r[1] in review for r in rows)})

    # Unclaimed originals count too: an empty queue is not proof discovery ended.
    from .archive_extraction import package_condition
    from .position_imports import undiscovered_positions
    from .valuations import candidates, eligible
    undiscovered = [
        select(Document.id).where(Document.id.in_(scoped), Document.media_type == 'message/rfc822',
            ~Document.id.in_(select(MailItem.document_id))),
        select(Document.id).where(Document.id.in_(scoped), Document.source.in_(['email', 'upload']),
            package_condition(), ~exists(select(ArchiveExtractionJob.id).where(ArchiveExtractionJob.document_id == Document.id))),
        select(Document.id).where(Document.id.in_(scoped), candidates(), eligible(),
            ~exists(select(ValuationImport.document_id).where(ValuationImport.document_id == Document.id))),
        undiscovered_positions().with_only_columns(Document.id).where(Document.id.in_(scoped)),
    ]
    discovering = sum(len(evidence(q.order_by(Document.id))) for q in undiscovered)
    linked = select(MailItemProduct.product_id).where(MailItemProduct.manager_id == manager_id)
    material_links = select(DocumentMaterialProduct.product_id).where(DocumentMaterialProduct.document_id.in_(scoped))
    products = [dict(r) for r in session.execute(select(Product.id, Product.code, Product.name,
        Product.lifecycle_status).where(Product.manager_id == manager_id,
        or_(Product.id.in_(linked), Product.id.in_(material_links),
            Product.id.in_(select(NavRecord.product_id).where(NavRecord.document_id.in_(scoped))),
            Product.id.in_(select(ValuationSnapshot.product_id).where(ValuationSnapshot.document_id.in_(scoped))),
            Product.id.in_(select(InvestorPositionSnapshot.product_id).where(InvestorPositionSnapshot.source_document_id.in_(scoped)))))
        .order_by(Product.code)).mappings()]
    stamp_parts.append(products)
    issues = evidence(select(ExceptionTask.id, ExceptionTask.revision).where(
        ExceptionTask.manager_id == manager_id, ExceptionTask.status != 'resolved',
        or_(ExceptionTask.payload['document_id'].as_string().in_(scoped),
            ExceptionTask.product_id.in_([p['id'] for p in products]), ExceptionTask.kind == 'mailbox'))
        .order_by(ExceptionTask.id))
    facts = {}
    for label, query in [
        ('nav', select(NavRecord.id).where(NavRecord.document_id.in_(scoped))),
        ('effective_nav', select(EffectiveNav.record_id, EffectiveNav.revision).join(NavRecord,
            NavRecord.id == EffectiveNav.record_id).where(NavRecord.document_id.in_(scoped))),
        ('valuations', select(ValuationSnapshot.id).where(ValuationSnapshot.document_id.in_(scoped))),
        ('positions', select(InvestorPositionSnapshot.id).where(InvestorPositionSnapshot.source_document_id.in_(scoped))),
    ]:
        facts[label] = len(evidence(query.order_by(*query.selected_columns)))
    boxes = list(session.scalars(select(Mailbox).where(Mailbox.manager_id == manager_id).order_by(Mailbox.id)))
    # Poll timestamps do not invalidate a reviewed snapshot; scope/errors do.
    stamp_parts.append([(b.id, b.enabled, b.since, b.all_folders, b.error) for b in boxes])
    token = hashlib.sha256(json.dumps(stamp_parts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    known_codes = {p['code'] for p in products}
    discovered_keys = {'code:' + p['code'] for p in products}
    for group in groups:
        matches = group['matching_products']
        discovered_keys.add('code:' + matches[0]['code'] if len(matches) == 1
                            and (not group['candidate'].get('product_code') or group.get('share_code_product_id'))
                            else group['key'])
    followup = {'products': len(groups), 'parse_reviews': sum(s['review'] for s in stages),
        'unclassified_mail': sum(r[1] == 'unknown' for r in mails), 'exceptions': len(issues),
        'mailbox_errors': sum(bool(b.error) for b in boxes)}
    pending = discovering + sum(s['pending'] for s in stages)
    last = session.scalar(select(AuditEvent).where(AuditEvent.manager_id == manager_id,
        AuditEvent.action == 'mail_intake.completed').order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(1))
    return {'manager_id': manager_id, 'snapshot': token, 'updated_at': now(), 'mail_count': len(mails),
        'document_count': len(docs), 'discovered_products': len(discovered_keys), 'known_products': products,
        'new_products': sum(g['candidate'].get('product_code') not in known_codes and not g['matching_products'] for g in groups),
        'candidates': groups, 'stages': stages, 'discovering': discovering, 'pending': pending,
        'facts': facts, 'followup': followup, 'has_followup': any(followup.values()),
        'can_complete': bool(mails) and pending == 0,
        'mailboxes': [{'label': b.label, 'enabled': b.enabled, 'since': b.since,
            'all_folders': b.all_folders, 'last_sync': b.last_sync, 'error': b.error} for b in boxes],
        'completion': ({'at': last.created_at, 'notes': last.details.get('notes', ''),
            'has_followup': last.details.get('has_followup', False),
            'current': last.details.get('snapshot') == token} if last else None)}


class CompleteIntake(BaseModel):
    snapshot: str = Field(pattern=r'^[a-f0-9]{64}$')
    accept_pending: bool = False
    notes: str = Field(default='', max_length=2000)


def register_mail_intake_routes(app, db, user, get_document):
    @app.get('/api/managers/{manager_id}/mail-intake')
    def summary(manager_id: str, actor=Depends(user), session=Depends(db, scope='function')):
        return intake_summary(session, actor, manager_id, get_document)

    @app.post('/api/managers/{manager_id}/mail-intake/complete')
    def complete(manager_id: str, data: CompleteIntake, actor=Depends(user), session=Depends(db, scope='function')):
        require(session, actor, manager_id, 'write')
        require(session, actor, manager_id, 'investor_write')
        lock_manager(session, manager_id)
        result = intake_summary(session, actor, manager_id, get_document)
        if result['snapshot'] != data.snapshot:
            raise HTTPException(409, '邮件或处理结果已变化，请刷新并核对最新结果后再确认')
        if not result['can_complete']:
            raise HTTPException(409, '尚无已归档邮件，或仍有材料等待识别、解析，请处理结束后再确认')
        if result['has_followup'] and not data.accept_pending:
            raise HTTPException(422, '仍有待跟进事项，请明确确认保留这些事项后再完成本轮整理')
        if not result['completion'] or not result['completion']['current']:
            audit(session, actor, manager_id, 'mail_intake.completed', manager_id, {
                'snapshot': data.snapshot, 'notes': data.notes.strip(), 'has_followup': result['has_followup'],
                'mail_count': result['mail_count'], 'document_count': result['document_count'],
                'discovered_products': result['discovered_products'], 'facts': result['facts'],
                'followup': result['followup'], 'scope': 'currently_archived_mail',
            })
            session.flush()
        return {'completed': True, 'has_followup': result['has_followup']}
