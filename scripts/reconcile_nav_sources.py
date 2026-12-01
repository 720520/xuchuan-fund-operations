"""Backfill evidence and reconcile a fixed conflict manifest, without changing originals.

Run only after the schema migration; DATABASE_URL can point at a rehearsal copy.
Each conflict has its own transaction and revision guard. Repeat runs are safe.
"""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from sqlalchemy import select

from app.config import Settings
from app.db import connect, now
from app.models import (NavRecord, NavSource, ParseJob, Document, ShareClass, Product,
                        EffectiveNav, ExceptionTask)
from app.nav_reconciliation import attach_source, observation, input_values, consolidate


def backfill(factory):
    count, unmatched = 0, 0
    with factory.begin() as db:
        records = list(db.scalars(select(NavRecord).where(NavRecord.source != 'consolidated')))
        for record in records:
            count += attach_source(db, record, record.document_id, record.row_key)
    with factory() as db:
        jobs = list(db.scalars(select(ParseJob).where(ParseJob.status.in_(['completed', 'review']))))
    for job in jobs:
        result = job.result or {}
        ids = result.get('record_ids', [])
        if not ids:
            continue
        with factory.begin() as db:
            candidates = list(db.scalars(select(NavRecord).where(NavRecord.id.in_(ids),
                NavRecord.manager_id == job.manager_id, NavRecord.source != 'consolidated')))
            by_value = defaultdict(list)
            for record in candidates:
                by_value[(record.valuation_date, tuple(observation(record).items()))].append(record)
            for item in result.get('records', []):
                matches = by_value.get((item['valuation_date'], tuple(input_values(item).items())), [])
                # A date/value coincidence across classes is not evidence of identity.
                matches = [r for r in matches if db.get(ShareClass, r.share_id).name == item.get('share_class')
                    and (db.get(Product, r.product_id).code == item.get('product_code')
                         or db.get(Product, r.product_id).name == item.get('product_name'))]
                if len(matches) != 1:
                    unmatched += 1
                    continue
                count += attach_source(db, matches[0], job.document_id, item['row_key'],
                                       item, result.get('parser_version'))
    return {'new_sources': count, 'unmatched_parsed_rows': unmatched}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--backfill', action='store_true')
    args = parser.parse_args()
    engine, factory = connect(Settings().database_url)
    manifest = json.loads(args.manifest.read_text())
    report = {'started_at': now(), 'items': []}
    if args.backfill:
        report['backfill'] = backfill(factory)
        print(json.dumps(report['backfill']), flush=True)
    for target in manifest['items']:
        with factory.begin() as db:
            # Match the online lock order: share first, then exception.
            db.scalar(select(ShareClass).where(ShareClass.id == target['share_id']).with_for_update())
            issue = db.scalar(select(ExceptionTask).where(ExceptionTask.id == target['id']).with_for_update())
            if not issue or issue.kind != 'conflict' or issue.share_id != target['share_id']:
                raise ValueError('Manifest does not match conflict')
            if issue.status == 'resolved':
                result = {'status': 'already_resolved'}
            elif issue.revision != target['revision']:
                result = {'status': 'concurrent_change_skipped'}
            else:
                records = list(db.scalars(select(NavRecord).where(
                    NavRecord.manager_id == issue.manager_id, NavRecord.share_id == issue.share_id,
                    NavRecord.valuation_date == issue.valuation_date)))
                effective = db.get(EffectiveNav, (issue.share_id, issue.valuation_date))
                result = consolidate(db, records, effective, issue)
            report['items'].append({'issue_id': issue.id, **result})
        if len(report['items']) % 25 == 0:
            print(json.dumps({'processed': len(report['items'])}), flush=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    report['counts'] = dict(Counter(r['status'] for r in report['items']))
    report['finished_at'] = now()
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report['counts']), flush=True)
    engine.dispose()


if __name__ == '__main__':
    main()
