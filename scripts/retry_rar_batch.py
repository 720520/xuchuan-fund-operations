"""Resume a fixed, reviewed RAR manifest in bounded batches, retaining originals.

Run with PYTHONPATH=backend. The manifest is prepared from archive_extraction_jobs
and contains items with job_id, document_id, sha256 and revision. Existing successful
jobs are skipped; concurrently edited jobs are never overwritten. No mail access.
"""
import argparse
import json
from collections import Counter
from pathlib import Path
from sqlalchemy import update

from app.archive_extraction import process_extraction
from app.config import Settings
from app.db import connect, now
from app.models import ArchiveExtractionJob, Document
from app.security import audit


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--batch-size', type=int, default=10)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.batch_size <= 50:
        parser.error('batch-size must be between 1 and 50')
    targets = json.loads(args.manifest.read_text())['items']
    if len({t['job_id'] for t in targets}) != len(targets):
        raise ValueError('Manifest contains duplicate jobs')
    settings = Settings()
    engine, factory = connect(settings.database_url)
    outcomes = []
    started = now()
    for start in range(0, len(targets), args.batch_size):
        for target in targets[start:start + args.batch_size]:
            outcome = {'job_id': target['job_id'], 'document_id': target['document_id']}
            try:
                with factory.begin() as db:
                    job = db.get(ArchiveExtractionJob, target['job_id'])
                    doc = db.get(Document, target['document_id'])
                    if not job or not doc or job.document_id != doc.id or doc.sha256 != target['sha256'] or not doc.filename.lower().endswith('.rar'):
                        raise ValueError('Manifest does not match original')
                    if job.status == 'succeeded':
                        outcome['action'] = 'already_succeeded'
                    elif job.status != 'needs_review' or job.revision != target['revision']:
                        outcome['action'] = 'concurrent_change_skipped'
                    else:
                        changed = db.execute(update(ArchiveExtractionJob).where(
                            ArchiveExtractionJob.id == job.id,
                            ArchiveExtractionJob.status == 'needs_review',
                            ArchiveExtractionJob.revision == target['revision'],
                        ).values(status='queued', error=None, updated_at=now(),
                                 revision=target['revision'] + 1)).rowcount
                        if changed != 1:
                            raise RuntimeError('Package was concurrently edited; retry cancelled')
                        audit(db, None, job.manager_id, 'archive.extraction_requeued', job.id,
                              {'via': 'requested_rar_batch', 'manifest': args.manifest.name, 'revision': job.revision})
                        db.flush()
                        if not process_extraction(db, settings, job.id):
                            raise RuntimeError('Package was not claimed')
                        outcome['action'] = 'processed'
                    outcome.update(status=job.status, error=job.error,
                        saved=len({r['document_id'] for r in (job.results or {}).values() if r['status']=='succeeded'}),
                        empty=sum(r['status']=='skipped_empty' for r in (job.results or {}).values()))
            except Exception as exc:
                # The package transaction rolls back; retain the original reminder.
                outcome.update(action='technical_failure', error=type(exc).__name__)
            outcomes.append(outcome)
        args.report.write_text(json.dumps({'started_at':started, 'updated_at':now(),
            'target_count':len(targets), 'items':outcomes}, ensure_ascii=False, indent=2))
        print(json.dumps({'done':len(outcomes), 'total':len(targets),
            'statuses':dict(Counter(r.get('status',r['action']) for r in outcomes))},ensure_ascii=False), flush=True)
    engine.dispose()


if __name__ == '__main__':
    main()
