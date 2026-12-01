"""Read originals across products; optionally refresh unreviewed recognition caches.

No transactions, holding balances, completed reviews or document links are changed.
Use PYTHONPATH=backend .venv/bin/python scripts/check_confirmation_classes.py --output ...
Back up the database before adding --refresh-open (includes unattached evidence).
"""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from app.config import Settings
from app.db import connect, now
from app.models import Document, PositionChange, PositionChangeDocument, PositionConfirmation, Product, ShareClass
from app.position_changes import parse_confirmation, cache_confirmation, confirmation_cache_current, record_matches
from app.position_imports import lock_position_manager
from app.position_trade import identity_matches, total_redemption_matches
from app.storage import read_verified


def scan(factory, settings):
    rows = []
    with factory() as db:
        products = {p.code:p for p in db.scalars(select(Product))}
        open_reviews = list(db.scalars(select(PositionChange).where(PositionChange.status != 'completed')))
        docs = list(db.scalars(select(Document).where(Document.filename.contains('确认'),
            Document.filename.ilike('%.pdf')).order_by(Document.id)))
        for doc in docs:
            codes = [code for code in products if re.search(r'(?<![A-Z0-9])' + re.escape(code) + r'(?![A-Z0-9])', doc.filename)]
            row = {'document_id':doc.id, 'sha256':doc.sha256, 'product_codes':codes}
            changes = list(db.scalars(select(PositionChange).join(PositionChangeDocument,
                PositionChangeDocument.change_id == PositionChange.id).where(
                PositionChangeDocument.document_id == doc.id, PositionChangeDocument.method != 'rejected')))
            row['linked_reviews'] = [{'id':c.id,'status':c.status} for c in changes]
            cached = db.get(PositionConfirmation, doc.id)
            row['cache_current'] = bool(cached and confirmation_cache_current(cached))
            try:
                records = parse_confirmation(doc.filename, read_verified(settings, doc))
                row.update(status='recognized', product_codes=sorted({r['product_code'] for r in records}),
                    share_evidence=[{key:r.get(key) for key in ('share_name','fee_mode','fund_short_name','share_class_source', 'custodian_product_code', 'product_code_source')} for r in records],
                    open_matches=[c.id for c in changes if c.status != 'completed' and len([r for r in records if identity_matches(db,c,r)]) == 1],
                    old_open_matches=[c.id for c in changes if c.status != 'completed' and cached and len([r for r in cached.records if identity_matches(db,c,r)]) == 1])
                row['candidate_open_reviews'] = [c.id for c in open_reviews if c.manager_id == doc.manager_id and any(
                    identity_matches(db,c,r) and (total_redemption_matches(db,c,r) if c.missing_key else record_matches(db,c,r))
                    for r in records)]
            except Exception as exc:
                row.update(status='needs_manual', error=type(exc).__name__ + ':' + str(exc)[:150])
            rows.append(row)
        summary = []
        for code, product in sorted(products.items()):
            selected = [r for r in rows if code in r['product_codes']]
            summary.append({'code':code, 'name':product.name,
                'classes':list(db.scalars(select(ShareClass.name).where(ShareClass.product_id == product.id))),
                'documents':len(selected), 'recognized':sum(r['status']=='recognized' for r in selected),
                'explicit_classes':sum(any(e.get('share_class_source') for e in r.get('share_evidence',[])) for r in selected),
                'custodian_code_differs':sum(any(e.get('custodian_product_code') != code for e in r.get('share_evidence',[])) for r in selected if r['status']=='recognized'),
                'newly_matched_open_reviews':len({cid for r in selected for cid in set(r.get('open_matches',[]))-set(r.get('old_open_matches',[]))})})
    return {'created_at':now(),'summary':dict(Counter(r['status'] for r in rows)), 'products':summary,'documents':rows}


def refresh(factory, settings, report):
    updated = []
    for row in report['documents']:
        if row['status'] != 'recognized' or row['cache_current'] or (row['linked_reviews'] and all(c['status'] == 'completed' for c in row['linked_reviews'])):
            continue
        with factory.begin() as db:
            doc = db.get(Document, row['document_id'])
            lock_position_manager(db, doc.manager_id)
            if doc.sha256 != row['sha256']:
                raise ValueError('Original identity changed')
            changes = list(db.scalars(select(PositionChange).join(PositionChangeDocument,
                    PositionChangeDocument.change_id == PositionChange.id).where(
                    PositionChangeDocument.document_id == doc.id, PositionChangeDocument.method != 'rejected')))
            if changes and all(c.status == 'completed' for c in changes):
                continue
            cached = db.get(PositionConfirmation, doc.id)
            if cached and confirmation_cache_current(cached):
                continue
            cache_confirmation(db, settings, doc, retry_failed=True)
            updated.append(doc.id)
    return updated


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--refresh-open', action='store_true')
    args = parser.parse_args()
    settings = Settings()
    engine, factory = connect(settings.database_url)
    report = scan(factory, settings)
    if args.refresh_open:
        report['updated_document_ids'] = refresh(factory, settings, report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({'summary':report['summary'], 'products':report['products'],
        'updated':len(report.get('updated_document_ids',[]))}, ensure_ascii=False, indent=2))
