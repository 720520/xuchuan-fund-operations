from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import ArchiveExtractionJob, AuditEvent, ExceptionTask, Membership
from conftest import ORIGIN, login
from test_processing_progress import document


DAY = '2026-11-30'
STAMP = '2026-11-29T16:00:00+00:00'


def add_job(db, manager, *, stamp=STAMP, status='needs_review', error='RAR 解压工具不可用', resolved=False):
    doc = document(db, manager, '测试.rar')
    job = ArchiveExtractionJob(manager_id=manager, document_id=doc.id,
        status=status, updated_at=stamp, error=error,
        results={'/0': {'status': 'succeeded', 'filename': '已归档.txt', 'document_id': doc.id}})
    db.add(job)
    db.add(ExceptionTask(manager_id=manager, kind='archive_extraction',
        dedup_key='archive-extraction:' + doc.id, status='resolved' if resolved else 'open',
        payload={'document_id': doc.id}))
    db.flush()
    return job.id


def test_batch_retries_across_pages_preserving_results_and_scope(env):
    app, client, ids = env
    login(client)
    with app.state.factory.begin() as db:
        targets = [add_job(db, ids['a']) for _ in range(23)]
        excluded = [
            add_job(db, ids['b']),
            add_job(db, ids['a'], stamp='2026-11-29T15:59:59+00:00'),
            add_job(db, ids['a'], stamp='2026-11-30T16:00:00+00:00'),
            add_job(db, ids['a'], error='压缩包需要密码或密码不正确'),
            add_job(db, ids['a'], resolved=True),
            add_job(db, ids['a'], status='queued'),
            add_job(db, ids['a'], status='succeeded'),
        ]
        before = {key: (db.get(ArchiveExtractionJob, key).status, db.get(ArchiveExtractionJob, key).revision) for key in excluded}
    reviews = f"/api/managers/{ids['a']}/processing-reviews?stage=extraction&day={DAY}"
    page = client.get(reviews).json()
    assert len(page['items']) == 20
    assert page['total'] == 25 and page['extraction_retry_count'] == 23
    path = f"/api/managers/{ids['a']}/archive-extractions/retry-batch"
    result = client.post(path, json={'day': DAY})
    assert result.status_code == 200, result.text
    assert result.json() == {'queued': 23, 'skipped': 0}
    assert client.post(path, json={'day': DAY}).json() == {'queued': 0, 'skipped': 0}
    assert client.get(reviews).json()['extraction_retry_count'] == 0
    with app.state.factory() as db:
        for key in targets:
            job = db.get(ArchiveExtractionJob, key)
            assert job.status == 'queued' and job.revision == 2 and job.error is None
            assert job.results['/0']['filename'] == '已归档.txt'
            issue = db.scalar(select(ExceptionTask).where(ExceptionTask.dedup_key == 'archive-extraction:' + job.document_id))
            assert issue.status == 'open'  # Only a successful extraction closes it.
        for key in excluded:
            job = db.get(ArchiveExtractionJob, key)
            assert (job.status, job.revision) == before[key]
        events = list(db.scalars(select(AuditEvent).where(AuditEvent.action == 'archive.extraction_requeued')))
        assert len(events) == 23
        assert all(event.actor_id == ids['ops'] and event.details['via'] == 'batch_retry' for event in events)


def test_batch_permissions_and_parameters(env):
    app, client, ids = env
    path = f"/api/managers/{ids['a']}/archive-extractions/retry-batch"
    assert client.post(path, json={'day': DAY}).status_code == 401
    with app.state.factory.begin() as db:
        membership = db.scalar(select(Membership).where(Membership.user_id == ids['colleague']))
        membership.roles = ['compliance']
        job_id = add_job(db, ids['a'])
    for name in ('fund', 'otherops', 'outsider', 'colleague'):
        login(client, name)
        assert client.post(path, json={'day': DAY}).status_code == 403
    login(client)
    for body in ({}, {'day': 'bad-date'}):
        assert client.post(path, json=body).status_code == 422
    with app.state.factory() as db:
        assert db.get(ArchiveExtractionJob, job_id).status == 'needs_review'


def test_batch_limit_leaves_remaining_jobs_available(env, monkeypatch):
    from app import archive_extraction
    app, client, ids = env
    login(client)
    monkeypatch.setattr(archive_extraction, 'BATCH_RETRY_LIMIT', 2)
    with app.state.factory.begin() as db:
        for _ in range(3):
            add_job(db, ids['a'])
    path = f"/api/managers/{ids['a']}/archive-extractions/retry-batch"
    assert client.post(path, json={'day': DAY}).json()['queued'] == 2
    page = client.get(f"/api/managers/{ids['a']}/processing-reviews?day={DAY}").json()
    assert page['extraction_retry_count'] == 1 and page['extraction_retry_limit'] == 2
    assert client.post(path, json={'day': DAY}).json()['queued'] == 1


@pytest.mark.parametrize('body', [{'day': DAY}, {'scope': 'pending_exceptions'}])
def test_postgres_concurrent_batches_only_queue_each_job_once(env, body):
    app, _, ids = env
    if app.state.engine.dialect.name != 'postgresql':
        pytest.skip('Concurrent batch acceptance requires isolated PostgreSQL')
    with app.state.factory.begin() as db:
        targets = [add_job(db, ids['a']) for _ in range(23)]
    barrier = Barrier(2)
    def submit(name):
        with TestClient(app, headers={'origin': ORIGIN}) as client:
            login(client, name)
            barrier.wait(timeout=10)
            response = client.post(f"/api/managers/{ids['a']}/archive-extractions/retry-batch", json=body)
            assert response.status_code == 200, response.text
            return response.json()['queued']
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(submit, ['ops', 'colleague'])) == 23
    with app.state.factory() as db:
        assert all(db.get(ArchiveExtractionJob, key).revision == 2 for key in targets)
        events = list(db.scalars(select(AuditEvent).where(AuditEvent.action == 'archive.extraction_requeued')))
        assert len(events) == len({event.object_id for event in events}) == 23


def test_exception_center_includes_history_but_only_pending_extraction_issues(env):
    app, client, ids = env
    login(client)
    with app.state.factory.begin() as db:
        targets = [add_job(db, ids['a'], stamp=stamp) for stamp in (STAMP, '2026-09-01T00:00:00+00:00')]
        excluded = [add_job(db, ids['b']), add_job(db, ids['a'], resolved=True),
                    add_job(db, ids['a'], error='需要密码'), add_job(db, ids['a'], status='queued'),
                    add_job(db, ids['a'], status='succeeded')]
        orphan = add_job(db, ids['a'])
        wrong_kind = add_job(db, ids['a'])
        for key in (orphan, wrong_kind):
            job = db.get(ArchiveExtractionJob, key)
            issue = db.scalar(select(ExceptionTask).where(ExceptionTask.dedup_key == 'archive-extraction:' + job.document_id))
            if key == orphan:
                db.delete(issue)
            else:
                issue.kind = 'parse'
        excluded += [orphan, wrong_kind]
    base = f"/api/managers/{ids['a']}/archive-extractions"
    assert client.get(base + '/pending-retry').json() == {'count': 2, 'limit': 500}
    result = client.post(base + '/retry-batch', json={'scope': 'pending_exceptions'})
    assert result.status_code == 200, result.text
    assert result.json() == {'queued': 2, 'skipped': 0}
    assert client.get(base + '/pending-retry').json()['count'] == 0
    assert client.post(base + '/retry-batch', json={'scope': 'pending_exceptions'}).json()['queued'] == 0
    with app.state.factory() as db:
        assert all(db.get(ArchiveExtractionJob, key).revision == 2 for key in targets)
        assert all(db.get(ArchiveExtractionJob, key).revision == 1 for key in excluded)
        events = list(db.scalars(select(AuditEvent).where(AuditEvent.action == 'archive.extraction_requeued')))
        assert len(events) == 2
        assert all(event.details['scope'] == 'pending_exceptions' and event.details['day'] is None for event in events)


def test_exception_batch_permissions_and_explicit_scope(env):
    app, client, ids = env
    base = f"/api/managers/{ids['a']}/archive-extractions"
    assert client.get(base + '/pending-retry').status_code == 401
    for name in ('fund', 'otherops', 'outsider'):
        login(client, name)
        assert client.get(base + '/pending-retry').status_code == 403
        assert client.post(base + '/retry-batch', json={'scope': 'pending_exceptions'}).status_code == 403
    with app.state.factory.begin() as db:
        db.scalar(select(Membership).where(Membership.user_id == ids['colleague'])).roles = ['compliance']
    login(client, 'colleague')
    assert client.get(base + '/pending-retry').status_code == 200
    assert client.post(base + '/retry-batch', json={'scope': 'pending_exceptions'}).status_code == 403
    login(client)
    for body in ({}, {'scope': 'day'}, {'scope': 'pending_exceptions', 'day': DAY}, {'scope': 'all'}):
        assert client.post(base + '/retry-batch', json=body).status_code == 422
