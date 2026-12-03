from sqlalchemy import func, select

from app.models import (AuditEvent, BusinessMatter, DocumentMaterial, ExceptionTask, MailItem,
                        Membership, PositionImportJob, Product)
from app.position_imports import run_position_imports
from app.services import archive
from conftest import login, product
from test_position_import_jobs import source, job_for, snapshots
from test_product_candidates import incoming, run


def summary(client, manager):
    response = client.get(f'/api/managers/{manager}/mail-intake')
    assert response.status_code == 200, response.text
    return response.json()


def complete(client, manager, state, **values):
    return client.post(f'/api/managers/{manager}/mail-intake/complete',
                       json={'snapshot': state['snapshot'], **values})


def test_empty_and_undiscovered_originals_cannot_be_completed(env):
    app, client, ids = env; login(client)
    initial = summary(client, ids['a'])
    assert initial['mail_count'] == initial['discovered_products'] == 0
    assert complete(client, ids['a'], initial).status_code == 409
    incoming(env)
    state = summary(client, ids['a'])
    assert state['mail_count'] == 1 and state['discovering'] >= 1
    assert state['pending'] > 0 and not state['can_complete']
    assert complete(client, ids['a'], state).status_code == 409


def test_confirm_from_position_resumes_both_pipelines_and_preserves_good_rows(env):
    app, client, ids = env; login(client)
    p = product(client, ids['a'], 'KNOWN', shares=['总'])
    doc = source(app, ids, [[p['code'], p['name'], '已有投资者', '2026-10-01', 100],
                          ['NEW01', '待建档测试产品A类份额', '新投资者', '2026-10-01', 200]])
    mail, valuation = incoming(env)
    run_position_imports(app.state.factory, app.state.settings); run(env)
    first = snapshots(app)[0]
    initial_job = job_for(app, doc)
    state = summary(client, ids['a'])
    assert state['discovered_products'] == 2 and state['new_products'] == 1
    assert len(state['candidates']) == 1
    group = state['candidates'][0]
    assert group['source_count'] == 2 and set(group['candidate']['share_class'].split(',')) == {'总', 'A类'}
    assert state['facts']['positions'] == 1
    # Choose the holding statement as evidence; neither product nor investors are
    # created for its unresolved rows before the explicit product confirmation.
    response = client.post(f'/api/documents/{doc}/confirm-product', json={
        'code': 'NEW01', 'name': '待建档测试产品', 'shares': ['总', 'A类']})
    assert response.status_code == 201, response.text
    assert response.json()['requeued_documents'] == 2
    assert job_for(app, doc).status == 'queued'
    run_position_imports(app.state.factory, app.state.settings); run(env)
    assert job_for(app, doc).status == 'succeeded'
    assert job_for(app, doc).rows[0] == initial_job.rows[0]
    assert first.id in {s.id for s in snapshots(app)} and len(snapshots(app)) == 2
    final = summary(client, ids['a'])
    assert final['candidates'] == [] and final['known_products']
    assert final['facts']['positions'] == 2 and final['facts']['valuations'] == 1
    assert final['pending'] == 0
    assert run_position_imports(app.state.factory, app.state.settings) == 0


def test_complete_snapshot_is_idempotent_and_new_mail_invalidates_it(env):
    app, client, ids = env; login(client)
    incoming(env); run(env)
    state = summary(client, ids['a'])
    assert state['can_complete'] and state['has_followup']
    with app.state.factory() as db:
        tasks = [(t.id, t.status, t.revision) for t in db.scalars(select(ExceptionTask))]
    assert complete(client, ids['a'], state).status_code == 422
    assert complete(client, ids['a'], state, accept_pending=True, notes='先整理已收到材料').status_code == 200
    assert complete(client, ids['a'], state, accept_pending=True).status_code == 200
    current = summary(client, ids['a'])
    assert current['snapshot'] == state['snapshot']
    assert current['completion']['current'] and current['completion']['has_followup']
    assert current['completion']['notes'] == '先整理已收到材料'
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == 'mail_intake.completed')) == 1
        assert [(t.id, t.status, t.revision) for t in db.scalars(select(ExceptionTask))] == tasks
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 0
    incoming(env, code='NEXT', name='下一个产品', suffix='next')
    changed = summary(client, ids['a'])
    assert changed['snapshot'] != state['snapshot'] and not changed['completion']['current']
    assert complete(client, ids['a'], state, accept_pending=True).status_code == 409


def test_scope_excludes_uploads_other_managers_and_restricted_readers(env):
    app, client, ids = env; login(client)
    incoming(env); run(env)
    before = summary(client, ids['a'])
    incoming(env, code='SECRET', manager=ids['b'], suffix='secret'); run(env)
    with app.state.factory.begin() as db:
        archive(db, app.state.settings, ids['a'], '上传资料.txt', b'uploaded', 'upload')
    after = summary(client, ids['a'])
    assert before['snapshot'] == after['snapshot']
    assert after['mail_count'] == 1 and after['discovered_products'] == 1
    for name in ['fund', 'otherops', 'outsider']:
        login(client, name)
        assert client.get(f"/api/managers/{ids['a']}/mail-intake").status_code == 403
        assert complete(client, ids['a'], before, accept_pending=True).status_code == 403
    with app.state.factory.begin() as db:
        member = db.scalar(select(Membership).where(Membership.user_id == ids['fund'], Membership.manager_id == ids['a']))
        member.roles = ['compliance']
    login(client, 'fund')
    assert client.get(f"/api/managers/{ids['a']}/mail-intake").status_code == 200
    assert complete(client, ids['a'], before, accept_pending=True).status_code == 403


def test_position_only_candidates_require_sensitive_access_and_respect_manual_stop(env):
    app, client, ids = env; login(client)
    doc = source(app, ids, [['NEW', '新产品', '投资者', '2026-10-01', 100]])
    run_position_imports(app.state.factory, app.state.settings)
    groups = client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items']
    assert len(groups) == 1
    with app.state.factory.begin() as db:
        member = db.scalar(select(Membership).where(Membership.user_id == ids['fund'], Membership.manager_id == ids['a']))
        member.roles = ['manager_head']
    login(client, 'fund')
    assert client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items'] == []
    login(client)
    with app.state.factory.begin() as db:
        job = db.scalar(select(PositionImportJob).where(PositionImportJob.document_id == doc))
        mail = db.get(MailItem, job.source_mail_item_id)
        mail.classification_source = 'manual'; mail.handling_mode = 'archive'
    assert client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items'] == []
    response = client.post(f'/api/documents/{doc}/confirm-product', json={'code': 'NEW', 'name': '新产品', 'shares': ['总']})
    assert response.status_code == 409
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Product)) == 0


def test_manual_product_creation_queues_only_matching_unresolved_position_rows(env):
    app, client, ids = env; login(client)
    doc = source(app, ids, [['F001', '测试产品F001', '投资者', '2026-10-01', 100]])
    run_position_imports(app.state.factory, app.state.settings)
    product(client, ids['a'], 'F001', shares=['总'])
    assert job_for(app, doc).status == 'queued'
    run_position_imports(app.state.factory, app.state.settings)
    assert len(snapshots(app)) == 1
    assert job_for(app, doc).status == 'succeeded'


def test_reclassification_invalidates_review_and_undiscovered_positions_block_completion(env):
    app, client, ids = env; login(client)
    source(app, ids, [['F001', '测试产品F001', '投资者', '2026-10-01', 100]])
    first = summary(client, ids['a'])
    assert first['discovering'] == 1 and not first['can_complete']
    run_position_imports(app.state.factory, app.state.settings)
    state = summary(client, ids['a'])
    assert complete(client, ids['a'], state, accept_pending=True).status_code == 200
    with app.state.factory.begin() as db:
        mail = db.scalar(select(MailItem).where(MailItem.manager_id == ids['a']))
        mail.category = 'other'; mail.classification_source = 'manual'; mail.handling_mode = 'archive'; mail.revision += 1
    changed = summary(client, ids['a'])
    assert not changed['completion']['current']
    assert complete(client, ids['a'], state, accept_pending=True).status_code == 409


def test_stopping_source_after_confirmation_prevents_position_import(env):
    app, client, ids = env; login(client)
    doc = source(app, ids, [['NEW', '新产品', '投资者', '2026-10-01', 100]])
    run_position_imports(app.state.factory, app.state.settings)
    result = client.post(f'/api/documents/{doc}/confirm-product', json={'code': 'NEW', 'name': '新产品', 'shares': ['总']})
    assert result.status_code == 201
    with app.state.factory.begin() as db:
        material = db.get(DocumentMaterial, doc)
        material.organization_source = 'manual'; material.category = 'other'
    run_position_imports(app.state.factory, app.state.settings)
    assert snapshots(app) == []
    assert job_for(app, doc).error_code == 'source_stopped'


def test_nested_original_scope_and_upload_exclusion(env):
    app, client, ids = env; login(client)
    mail, doc = incoming(env); run(env)
    before = summary(client, ids['a'])
    with app.state.factory.begin() as db:
        archive(db, app.state.settings, ids['a'], '内部说明.txt', b'nested content', 'email', parent_id=doc)
        local = archive(db, app.state.settings, ids['a'], 'local.txt', b'local upload', 'upload')
        archive(db, app.state.settings, ids['a'], 'local-child.txt', b'local child', 'upload', parent_id=local.id)
    after = summary(client, ids['a'])
    assert after['document_count'] == before['document_count'] + 1
    assert after['snapshot'] != before['snapshot']


def test_concurrent_completion_keeps_one_audit_record(env):
    import pytest
    from concurrent.futures import ThreadPoolExecutor
    from fastapi.testclient import TestClient
    from conftest import ORIGIN
    app, client, ids = env
    if app.state.engine.dialect.name != 'postgresql':
        pytest.skip('PostgreSQL manager row lock')
    login(client); incoming(env); run(env)
    state = summary(client, ids['a'])
    cookies = dict(client.cookies)
    def submit():
        with TestClient(app, headers={'origin': ORIGIN}, cookies=cookies) as other:
            return complete(other, ids['a'], state, accept_pending=True).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda _: submit(), range(2))) == [200, 200]
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == 'mail_intake.completed')) == 1
