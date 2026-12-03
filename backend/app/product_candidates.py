"""Product suggestions from parsed originals; explicit creation and source linking."""
import re
from fastapi import Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from .archive_extraction import mail_attachment_condition
from .candidate_shares import normalize_candidate
from .db import now
from .models import (Document, DocumentMaterial, DocumentMaterialProduct, MailItem, Manager,
                     MailItemProduct, ParseJob, PositionImportJob, Product, ShareClass, ValuationImport)
from .security import audit, require, rights
from .valuations import eligible, lock_manager, processing_allowed


def parsed_candidates(job):
    if isinstance(job, PositionImportJob):
        from .position_imports import position_candidates
        return [normalize_candidate(candidate) for candidate in position_candidates(job)]
    return [normalize_candidate(error['candidate']) for error in (job.result or {}).get('errors', [])
            if isinstance(error.get('candidate'), dict)
            and (error['candidate'].get('product_code') or error['candidate'].get('product_name'))]


def identity_matches(candidate, code, name):
    candidate_code = str(candidate.get('product_code') or '').strip()
    candidate_name = str(candidate.get('product_name') or '').strip()
    return (candidate_code == code if candidate_code else candidate_name == name) and (
        not candidate_name or candidate_name == name)


def custodian_share_candidate(job, candidate):
    return ((isinstance(job, PositionImportJob) or (isinstance(job, ParseJob)
            and (job.result or {}).get('parser_version', '').startswith('custodian:')))
            and bool(re.fullmatch(r'[A-Z]类', candidate.get('share_class') or '')))


def matches_product(db, job, candidate, product):
    from .product_identity import share_alias
    try:
        alias = share_alias(db, product.manager_id, candidate.get('product_code'),
                            candidate.get('product_name'), candidate.get('share_class'))
    except ValueError:
        return False
    if alias:
        return alias[0].id == product.id
    if identity_matches(candidate, product.code, product.name):
        return True
    # Custodian share codes are not fund registration codes. This is the same
    # unique-name fallback used by the NAV importer, bounded to explicit classes.
    if not custodian_share_candidate(job, candidate) or candidate.get('product_name') != product.name:
        return False
    owners = list(db.scalars(select(Product.id).where(Product.manager_id == product.manager_id,
        Product.lifecycle_status != 'archived',
        (Product.code == candidate.get('product_code')) | (Product.name == product.name))))
    return owners == [product.id]


def merge_share_groups(groups, products):
    """Only a unique total-share identity can anchor unregistered class codes."""
    by_name = {}
    for group in groups.values():
        if len(group['names']) == 1:
            by_name.setdefault(next(iter(group['names'])), []).append(group)
    for name, related in by_name.items():
        anchors = [g for g in related if '总' in g['shares'] or '总份额' in g['shares']]
        known = [p for p in products if p.name == name]
        if len(anchors) != 1 or len(known) > 1:
            continue
        anchor = anchors[0]
        if known and known[0].code != anchor['candidate'].get('product_code'):
            continue
        for group in related:
            if group is anchor or not group['class_only']:
                continue
            if any(p.code == group['candidate'].get('product_code') for p in products):
                continue
            anchor['documents'].update(group['documents'])
            anchor['shares'].update(group['shares'])
            anchor['codes'].update(group['codes'])
            anchor['in_mail'] |= group['in_mail']
            # Keep the total-share original as the confirmation evidence even
            # when the current mail only contains the class-specific attachment.
            groups.pop(group['key'])


def visible_jobs(db, actor, manager_id, get_document, *, include_positions=False,
                 batch_read=False, document_ids=None):
    jobs = list(db.execute(select(ParseJob, Document).join(Document, Document.id == ParseJob.document_id)
        .where(ParseJob.manager_id == manager_id, ParseJob.status == 'review', eligible())
        .order_by(Document.received_at.desc(), Document.id)))
    positions = []
    if include_positions and (actor is None or rights(db, actor, manager_id)['investor_read']):
        positions = list(db.execute(select(PositionImportJob, Document).join(
            Document, Document.id == PositionImportJob.document_id).where(
            PositionImportJob.manager_id == manager_id, PositionImportJob.status == 'needs_review')
            .order_by(Document.received_at.desc(), Document.id)))
    jobs = [(job, doc) for job, doc in jobs if parsed_candidates(job)
            and (document_ids is None or doc.id in document_ids)]
    positions = [(job, doc) for job, doc in positions if parsed_candidates(job)
                 and (document_ids is None or doc.id in document_ids)]
    sources = None
    if batch_read:
        from .read_batch import SourceReadBatch
        sources = SourceReadBatch(db, [doc for _, doc in jobs + positions])
    access_options = {'sources': sources} if sources is not None else {}
    for job, doc in jobs:
        try:
            get_document(db, actor, doc.id, **access_options)
        except HTTPException as exc:
            if exc.status_code == 403:
                continue
            raise
        if processing_allowed(db, doc, check_resume=False, sources=sources):
            yield job, doc
    if positions:
        from .position_imports import source_allowed
        for job, doc in positions:
            if not source_allowed(db, doc, sources=sources):
                continue
            try:
                get_document(db, actor, doc.id, **access_options)
            except HTTPException as exc:
                if exc.status_code == 403:
                    continue
                raise
            yield job, doc


def candidate_groups(db, actor, manager_id, get_document, mail_document_id=None, *, document_ids=None):
    require(db, actor, manager_id, 'archive')
    mail_ids = set(db.scalars(select(Document.id).where(Document.manager_id == manager_id,
        mail_attachment_condition(mail_document_id)))) if mail_document_id else None
    products = list(db.scalars(select(Product).where(Product.manager_id == manager_id,
        Product.lifecycle_status != 'archived')))
    groups = {}
    for job, doc in visible_jobs(db, actor, manager_id, get_document, include_positions=True,
                                 batch_read=True, document_ids=document_ids):
        for candidate in parsed_candidates(job):
            code, name = candidate.get('product_code') or '', candidate.get('product_name') or ''
            key = 'code:' + code if code else 'name:' + name
            group = groups.setdefault(key, {'key': key, 'document': {'id': doc.id,
                'filename': doc.filename, 'source': doc.source}, 'candidate': dict(candidate),
                'names': set(), 'shares': set(), 'documents': set(), 'in_mail': False,
                'codes': {}, 'class_only': True})
            group['documents'].add(doc.id)
            if name:
                group['names'].add(name)
            group['shares'].update(s.strip() for s in (candidate.get('share_class') or '').split(',') if s.strip())
            group['class_only'] &= custodian_share_candidate(job, candidate)
            group['codes'].setdefault(code, set()).update(
                s.strip() for s in (candidate.get('share_class') or '').split(',') if s.strip())
            if mail_ids is not None and doc.id in mail_ids:
                # The action must reference an original in the displayed mail.
                if not group['in_mail']:
                    group['document'] = {'id': doc.id, 'filename': doc.filename, 'source': doc.source}
                    group['candidate'] = dict(candidate)
                group['in_mail'] = True
    merge_share_groups(groups, products)
    result = []
    for group in groups.values():
        if mail_ids is not None and not group['in_mail']:
            continue
        candidate = group['candidate']
        candidate['share_class'] = ','.join(sorted(group['shares']))
        matches = [p for p in products if p.code == candidate.get('product_code') or p.name in group['names']]
        share_product = (matches[0].id if group['class_only'] and len(matches) == 1
            and len(group['names']) == 1 and matches[0].name == candidate.get('product_name') else None)
        result.append({'key': group['key'], 'document': group['document'], 'candidate': candidate,
            'source_count': len(group['documents']), 'name_variants': sorted(group['names']),
            'code_variants': [{'code': code, 'shares': sorted(shares)} for code, shares in sorted(group['codes'].items())],
            'share_code_product_id': share_product,
            'matching_products': [{'id': p.id, 'code': p.code, 'name': p.name} for p in matches]})
    return result


def source_access(db, actor, document_id, *, sources=None):
    get = sources.get if sources is not None else db.get
    doc = get(Document, document_id)
    if actor:
        require(db, actor, doc.manager_id, 'archive')
        material = get(DocumentMaterial, doc.id)
        if material and material.sensitivity == 'investor_sensitive':
            require(db, actor, doc.manager_id, 'investor_read')
    return doc


def requeue_product_sources(db, actor, product, get_document=source_access):
    """Respect stopped jobs and unambiguous identities; preserve original metadata."""
    document_ids = []
    if product.lifecycle_status in {'liquidated', 'archived'}:
        return document_ids
    if actor:
        permissions = rights(db, actor, product.manager_id)
        if not permissions['write'] or not permissions['archive']:
            return document_ids
    lock_manager(db, product.manager_id)
    db.flush()
    shares = list(db.scalars(select(ShareClass).where(ShareClass.product_id == product.id)))
    for job, doc in visible_jobs(db, actor, product.manager_id, get_document):
        if not any(matches_product(db, job, c, product) for c in parsed_candidates(job)):
            continue
        if doc.product_id and doc.product_id != product.id:
            continue
        if not processing_allowed(db, doc, check_resume=False):
            continue
        from .valuation_parser import is_valuation_file
        matching = [c for c in parsed_candidates(job) if matches_product(db, job, c, product)]
        if is_valuation_file(doc.filename):
            if len([s for s in shares if s.name in {'总', '总份额'}]) != 1:
                continue
        elif not any(len([s for s in shares if not c.get('share_class') or s.name == c['share_class']]) == 1 for c in matching):
            continue
        material = db.get(DocumentMaterial, doc.id)
        if not material:
            material = DocumentMaterial(document_id=doc.id, manager_id=doc.manager_id,
                category='nav_valuation', title=doc.filename, status='pending', organization_source='system_parse')
            db.add(material)
            db.flush()
        if not db.scalar(select(DocumentMaterialProduct.id).where(
                DocumentMaterialProduct.document_id == doc.id, DocumentMaterialProduct.product_id == product.id)):
            db.add(DocumentMaterialProduct(manager_id=doc.manager_id, document_id=doc.id, product_id=product.id))
            material.revision += 1
            material.updated_at = now()
        # Direct attachments and repeated archives can have several source mails.
        roots = {doc.parent_id or doc.id}
        package_hash = (doc.metadata_json or {}).get('zip_sha256')
        if package_hash:
            roots.update(db.scalars(select(Document.parent_id).where(
                Document.manager_id == doc.manager_id, Document.sha256 == package_hash)))
        for mail in db.scalars(select(MailItem).where(MailItem.manager_id == doc.manager_id,
                MailItem.document_id.in_(roots - {None}))):
            if not db.scalar(select(MailItemProduct.id).where(MailItemProduct.mail_item_id == mail.id,
                    MailItemProduct.product_id == product.id)):
                db.add(MailItemProduct(manager_id=doc.manager_id, mail_item_id=mail.id, product_id=product.id))
        job.status, job.updated_at = 'queued', now()
        job.result = {**(job.result or {}), 'resume_actor_id': actor.id if actor else None}
        valuation = db.get(ValuationImport, doc.id)
        if valuation:
            valuation.status, valuation.updated_at = 'queued', now()
        document_ids.append(doc.id)
    from .position_imports import requeue_product_positions
    document_ids.extend(requeue_product_positions(db, actor, product, get_document))
    document_ids = list(dict.fromkeys(document_ids))
    if document_ids:
        audit(db, actor, product.manager_id, 'product.inputs_resumed', product.id,
              {'document_ids': document_ids})
    return document_ids


def require_candidate(db, actor, doc, code, name):
    position = db.scalar(select(PositionImportJob).where(PositionImportJob.document_id == doc.id).with_for_update())
    if position and position.status == 'needs_review' and any(
            identity_matches(c, code, name) for c in parsed_candidates(position)):
        from .position_imports import source_allowed
        require(db, actor, doc.manager_id, 'investor_write')
        if not source_allowed(db, doc):
            raise HTTPException(409, '资料已停止处理，请先核对分类或归档状态')
        return
    job = db.scalar(select(ParseJob).where(ParseJob.document_id == doc.id).with_for_update())
    product = db.scalar(select(Product).where(Product.manager_id == doc.manager_id,
        Product.code == code, Product.name == name))
    if not job or job.status != 'review' or not any(
            identity_matches(c, code, name) or (product and matches_product(db, job, c, product))
            for c in parsed_candidates(job)):
        raise HTTPException(409, '待确认产品已经变化或名称与附件不一致，请刷新后核对')
    if not processing_allowed(db, doc, check_resume=False):
        raise HTTPException(409, '资料已停止解析，请先核对邮件分类或归档状态')


def confirm_candidate(db, actor, doc, data, get_document, build_product):
    require(db, actor, doc.manager_id, 'write')
    lock_manager(db, doc.manager_id)
    require_candidate(db, actor, doc, data.code, data.name)
    if db.scalar(select(Product.id).where(Product.manager_id == doc.manager_id, Product.code == data.code)):
        raise HTTPException(409, '此产品代码已建档，请选择关联已有产品；名称不一致时需先核对台账')
    job = db.scalar(select(ParseJob).where(ParseJob.document_id == doc.id))
    for existing in db.scalars(select(Product).where(Product.manager_id == doc.manager_id, Product.name == data.name)):
        if job and any(matches_product(db, job, c, existing) for c in parsed_candidates(job)):
            raise HTTPException(409, '此份额对应的产品已建档，请关联已有产品，不要重复建立')
    product = build_product(db, doc.manager_id, data)
    ids = requeue_product_sources(db, actor, product, get_document)
    audit(db, actor, doc.manager_id, 'product.confirmed_from_document', product.id,
          {'document_id': doc.id, 'historical_documents_requeued': len(ids), **data.model_dump()})
    return {'id': product.id, 'parse_status': 'queued', 'requeued_documents': len(ids)}


class LinkProduct(BaseModel):
    product_id: str


def register_product_candidate_routes(app, db, user, get_document):
    @app.get('/api/managers/{manager_id}/product-candidates')
    def list_candidates(manager_id: str, actor=Depends(user), session=Depends(db, scope='function')):
        return {'items': candidate_groups(session, actor, manager_id, get_document)}

    @app.get('/api/mail-items/{item_id}/product-candidates')
    def mail_candidates(item_id: str, actor=Depends(user), session=Depends(db, scope='function')):
        mail = session.get(MailItem, item_id)
        if not mail:
            raise HTTPException(404, '邮件记录不存在')
        get_document(session, actor, mail.document_id)
        return {'manager_id': mail.manager_id, 'manager_name': session.get(Manager, mail.manager_id).name,
                'items': candidate_groups(session, actor, mail.manager_id, get_document, mail.document_id)}

    @app.post('/api/documents/{document_id}/link-product')
    def link_product(document_id: str, data: LinkProduct, actor=Depends(user), session=Depends(db, scope='function')):
        doc = get_document(session, actor, document_id)
        require(session, actor, doc.manager_id, 'write')
        lock_manager(session, doc.manager_id)
        product = session.get(Product, data.product_id)
        if not product or product.manager_id != doc.manager_id:
            raise HTTPException(422, '请选择本管理人的产品')
        require_candidate(session, actor, doc, product.code, product.name)
        if doc.product_id and doc.product_id != product.id:
            raise HTTPException(409, '原件已指定其他产品，请核对资料归属')
        ids = requeue_product_sources(session, actor, product, get_document)
        audit(session, actor, doc.manager_id, 'product.linked_from_document', product.id,
              {'document_id': doc.id, 'historical_documents_requeued': len(ids)})
        return {'id': product.id, 'parse_status': 'queued', 'requeued_documents': len(ids)}
