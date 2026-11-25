"""Preview a product's NAV gaps; apply only a reviewed, unchanged manifest."""
import argparse
import hashlib
import json
from pathlib import Path

from sqlalchemy import select, text

from app.config import Settings
from app.db import connect
from app.models import AuditEvent, Document, EffectiveNav, Product, ValuationSelection, ValuationSnapshot
from app.security import audit
from app.valuation_nav import selected_valuation_nav, total_share
from app.valuations import lock_manager, sync_parse_job


def plan_row(db, selection):
    snapshot = db.get(ValuationSnapshot, selection.snapshot_id) if selection.snapshot_id else None
    share = total_share(db, selection.product_id)
    effective = db.get(EffectiveNav, (share.id, selection.valuation_date)) if share else None
    document = db.get(Document, snapshot.document_id) if snapshot else None
    return {'product_id': selection.product_id, 'manager_id': selection.manager_id,
            'date': selection.valuation_date, 'snapshot_id': selection.snapshot_id,
            'selection_revision': selection.revision, 'selection_status': selection.status,
            'valid': snapshot.valid if snapshot else False,
            'share_id': share.id if share else None,
            'document_id': document.id if document else None, 'sha256': document.sha256 if document else None,
            'unit_nav': snapshot.payload['summary']['unit_nav'] if snapshot else None,
            'effective_id': effective.record_id if effective else None,
            'effective_revision': effective.revision if effective else None,
            'action': 'fill' if snapshot and snapshot.valid and share and not effective and selection.status == 'ready' else 'skip'}


def apply_manifest(factory, settings, manifest, digest):
    results = []
    for planned in manifest['rows']:
        if planned['action'] != 'fill':
            results.append({'date': planned['date'], 'status': 'skipped'})
            continue
        with factory.begin() as db:
            lock_manager(db, planned['manager_id'])
            selected = db.get(ValuationSelection, (planned['product_id'], planned['date']))
            previous = db.scalar(select(AuditEvent).where(
                AuditEvent.manager_id == planned['manager_id'], AuditEvent.object_id == planned['product_id'],
                AuditEvent.action == 'valuation.nav_backfilled',
                AuditEvent.details['manifest_sha256'].as_string() == digest,
                AuditEvent.details['before']['date'].as_string() == planned['date']))
            if previous:
                results.append({'date': planned['date'], 'status': 'already_applied'})
                continue
            if not selected or plan_row(db, selected) != planned:
                raise ValueError(f"{planned['date']} 的数据已变化；请重新生成清单")
            result = selected_valuation_nav(db, settings, selected, allow_history=True)
            if result['status'] != 'recorded':
                raise ValueError(f"{planned['date']} 未通过入库检查：{result}")
            snapshot = db.get(ValuationSnapshot, selected.snapshot_id)
            from app.models import ValuationImport
            for doc in db.scalars(select(Document).join(ValuationImport, ValuationImport.document_id == Document.id)
                                  .where(ValuationImport.snapshot_id == snapshot.id)):
                sync_parse_job(db, doc, snapshot, None, nav_result=result)
            audit(db, None, planned['manager_id'], 'valuation.nav_backfilled', planned['product_id'],
                  {'manifest_sha256': digest, 'reason': manifest['reason'], 'before': planned, 'result': result})
            results.append({'date': planned['date'], **result})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--product-id')
    parser.add_argument('--dates', nargs='+')
    parser.add_argument('--reason')
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--expected-sha256')
    args = parser.parse_args()
    settings = Settings(); engine, factory = connect(settings.database_url)
    try:
        if args.apply:
            raw = args.manifest.read_bytes(); digest = hashlib.sha256(raw).hexdigest()
            if not args.expected_sha256 or digest != args.expected_sha256:
                raise ValueError('执行前必须提供已核对清单的 SHA-256')
            results = apply_manifest(factory, settings, json.loads(raw), digest)
            print(json.dumps({'manifest_sha256': digest, 'results': results}, ensure_ascii=False, indent=2))
        else:
            if not args.product_id or not args.dates or not (args.reason or '').strip():
                raise ValueError('预览必须明确产品、日期和处理原因')
            with factory() as db:
                if engine.dialect.name == 'sqlite':
                    db.execute(text('PRAGMA query_only=ON'))
                product = db.get(Product, args.product_id)
                if not product:
                    raise ValueError('产品不存在')
                selections = list(db.scalars(select(ValuationSelection).where(
                    ValuationSelection.product_id == product.id, ValuationSelection.valuation_date.in_(args.dates))
                    .order_by(ValuationSelection.valuation_date)))
                if {s.valuation_date for s in selections} != set(args.dates):
                    raise ValueError('指定日期未全部取得估值版本')
                manifest = {'product_code': product.code, 'reason': args.reason, 'rows': [plan_row(db, s) for s in selections]}
            raw = (json.dumps(manifest, ensure_ascii=False, indent=2)+'\n').encode()
            args.manifest.write_bytes(raw)
            print(json.dumps({'manifest': str(args.manifest), 'sha256': hashlib.sha256(raw).hexdigest(), 'rows': manifest['rows']}, ensure_ascii=False, indent=2))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
