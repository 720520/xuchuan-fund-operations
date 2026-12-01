"""Scoped, replay-safe repair of virtual-reference and compatible-source exceptions.

Create a frozen manifest with --plan; rehearse against a SQLite backup with --apply.
Original documents and NAV records are never edited. Every resolution is audited.
"""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from app.config import Settings
from app.db import connect, now
from app.models import (Document, EffectiveNav, ExceptionTask, NavRecord, NavSource,
                        ParseJob, ShareClass, ValuationSelection)
from app.nav import process_document
from app.nav_reconciliation import consolidate, observation
from app.nav_reference import TITLE, VERSION
from app.storage import read_verified
from app.valuations import processing_allowed


def candidates(db, issue):
    effective = db.get(EffectiveNav, (issue.share_id, issue.valuation_date))
    ids = set(issue.payload.get('record_ids', []))
    if effective:
        ids.add(effective.record_id)
    records = list(db.scalars(select(NavRecord).where(NavRecord.id.in_(ids),
        NavRecord.manager_id == issue.manager_id, NavRecord.share_id == issue.share_id,
        NavRecord.valuation_date == issue.valuation_date).order_by(NavRecord.id)))
    if len(records) != len(ids):
        raise ValueError('候选净值范围不一致')
    return records, effective


def state(db, issue):
    result = {'id': issue.id, 'kind': issue.kind, 'manager_id': issue.manager_id,
              'revision': issue.revision, 'share_id': issue.share_id, 'payload': issue.payload}
    if issue.kind == 'conflict':
        records, effective = candidates(db, issue)
        selection = db.get(ValuationSelection, (issue.product_id, issue.valuation_date))
        result.update(records=[{'id': r.id, 'values': observation(r)} for r in records],
            effective=[effective.record_id, effective.revision] if effective else None,
            selection=[selection.snapshot_id, selection.status, selection.revision] if selection else None)
    else:
        document = db.get(Document, issue.dedup_key.removeprefix('parse:'))
        job = db.scalar(select(ParseJob).where(ParseJob.document_id == document.id))
        result.update(document_id=document.id, sha256=document.sha256,
                      job_status=job.status, job_result=job.result)
    encoded = json.dumps(result, ensure_ascii=False, sort_keys=True).encode()
    return {**result, 'state_hash': hashlib.sha256(encoded).hexdigest()}


def make_plan(factory):
    with factory() as db:
        items = []
        for issue in db.scalars(select(ExceptionTask).where(ExceptionTask.status != 'resolved').order_by(ExceptionTask.id)):
            if issue.kind == 'conflict' and issue.payload.get('reason') == 'valuation_source_choice':
                items.append(state(db, issue))
            elif issue.kind == 'parse' and issue.dedup_key.startswith('parse:'):
                doc = db.get(Document, issue.dedup_key.removeprefix('parse:'))
                if doc and TITLE in doc.filename and doc.filename.lower().endswith(('.xls', '.xlsx', '.csv')):
                    items.append(state(db, issue))
        return {'rule': VERSION+'+compatible-nav-v2', 'created_at': now(), 'items': items}


def apply_item(db, settings, target):
    if target['share_id']:
        db.scalar(select(ShareClass).where(ShareClass.id == target['share_id']).with_for_update())
    issue = db.scalar(select(ExceptionTask).where(ExceptionTask.id == target['id']).with_for_update())
    if not issue or issue.manager_id != target['manager_id'] or issue.kind != target['kind']:
        raise ValueError('修复清单与异常身份不符')
    if issue.status == 'resolved':
        return {'status': 'already_resolved'}
    if state(db, issue)['state_hash'] != target['state_hash']:
        raise ValueError('修复清单数据已变化，请重新检查')
    if issue.kind == 'parse':
        document = db.get(Document, target['document_id'])
        if not processing_allowed(db, document):
            return {'status': 'source_stopped'}
        read_verified(settings, document)
        job = process_document(db, settings, document)
        if job.status == 'completed' and job.result.get('reference', {}).get('kind') == 'virtual_nav':
            return {'status': 'reference_archived', 'document_id': document.id}
        return {'status': 'review_retained', 'document_id': document.id}
    if issue.payload.get('reason') != 'valuation_source_choice':
        raise ValueError('只修复旧版来源择选异常')
    records, effective = candidates(db, issue)
    document_ids = {r.document_id for r in records if r.document_id}
    document_ids.update(db.scalars(select(NavSource.document_id).where(NavSource.record_id.in_([r.id for r in records]))))
    for did in document_ids:
        document = db.get(Document, did)
        if not processing_allowed(db, document):
            return {'status': 'source_stopped'}
        read_verified(settings, document)
    return consolidate(db, records, effective, issue)


def apply_plan(factory, settings, plan):
    results = []
    # Atomic batch: any drift or original-integrity failure rolls back the batch.
    with factory.begin() as db:
        for target in plan['items']:
            result = apply_item(db, settings, target)
            results.append({'issue_id': target['id'], 'kind': target['kind'], **result})
    return {'finished_at': now(), 'items': results, 'counts': dict(Counter(r['status'] for r in results))}


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--plan', type=Path)
    mode.add_argument('--apply', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    settings = Settings(); engine, factory = connect(settings.database_url)
    try:
        if args.plan:
            result = make_plan(factory)
            args.plan.write_text(json.dumps(result, ensure_ascii=False, indent=2))
            print(dict(Counter(r['kind'] for r in result['items'])))
        else:
            if not args.report:
                parser.error('--apply requires --report')
            result = apply_plan(factory, settings, json.loads(args.apply.read_text()))
            args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2))
            print(json.dumps(result['counts']))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
