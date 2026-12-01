from dataclasses import replace

import pytest
from sqlalchemy import func, select

from app.models import (Document, EffectiveNav, ExceptionTask, Membership, NavRecord,
                        ParseJob, Product, ShareClass, User, ValuationImport, ValuationSelection)
from app.nav import add_nav, process_document
from app.product_candidates import requeue_product_sources
from app.valuation_nav import selected_valuation_nav
from conftest import login, product
from test_product_candidates import incoming
from test_valuations import put_file, run, workbook


def test_selected_unit_nav_is_idempotent_and_visible_to_product_and_history(env):
    app, client, ids = env; login(client)
    p = product(client, ids['a'], shares=['总', 'A'])
    docs = [put_file(env, p), put_file(env, p, workbook(p, shift=True))]
    run(env)
    with app.state.factory.begin() as db:
        for doc in docs:
            process_document(db, app.state.settings, db.get(Document, doc))
        records = list(db.scalars(select(NavRecord)))
        assert len(records) == 1
        nav = records[0]
        assert nav.source == 'valuation_table' and str(nav.unit_nav) == '1.0000000000'
        assert nav.accumulated_nav is None and nav.net_assets is None and nav.total_shares is None
        assert db.scalar(select(EffectiveNav)).revision == 1
        assert all(db.scalar(select(ParseJob).where(ParseJob.document_id == d)).result['record_ids'] == [nav.id] for d in docs)
    shown = next(x for x in client.get(f"/api/managers/{ids['a']}/products").json() if x['id'] == p['id'])
    assert next(s for s in shown['shares'] if s['name'] == '总')['latest']['source'] == 'valuation_table'
    assert next(s for s in shown['shares'] if s['name'] == 'A')['latest'] is None


@pytest.mark.parametrize('value', ['1', '1.00004'])
def test_existing_effective_is_never_replaced_by_valuation(env, value):
    app, client, ids = env; login(client); p = product(client, ids['a'], shares=['总'])
    with app.state.factory.begin() as db:
        nav = add_nav(db, ids['a'], db.get(Product, p['id']), db.get(ShareClass, p['shares'][0]['id']),
                      {'valuation_date': '2026-11-05', 'unit_nav': value})
        original = nav.id
    put_file(env, p); run(env)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 1
        assert db.scalar(select(EffectiveNav)).record_id == original
    detail = client.get(f"/api/products/{p['id']}/valuations/2026-11-05").json()
    assert detail['nav_check']['status'] == ('incomplete' if value == '1' else 'different')


@pytest.mark.parametrize('shares', [['A'], ['总', '总份额']])
def test_requires_unique_total_share_and_resumes_after_adding_it(env, shares):
    app, client, ids = env; login(client); p = product(client, ids['a'], shares=shares)
    doc = put_file(env, p); run(env)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 0
        assert db.scalar(select(ParseJob)).status == 'review'
    if shares == ['A']:
        assert client.post(f"/api/products/{p['id']}/shares", json={'name': '总'}).status_code == 201
        with app.state.factory() as db:
            assert db.get(ValuationImport, doc).status == 'queued'
        run(env)
        with app.state.factory() as db:
            assert db.scalar(select(func.count()).select_from(EffectiveNav)) == 1


def test_rollout_boundary_and_scoped_history_replay(env):
    app, client, ids = env; login(client); p = product(client, ids['a'], shares=['总'])
    app.state.settings = replace(app.state.settings, valuation_nav_auto_from_date='2026-11-12')
    put_file(env, p); run(env)
    with app.state.factory.begin() as db:
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 0
        selected = db.scalar(select(ValuationSelection))
        result = selected_valuation_nav(db, app.state.settings, selected, db.get(User, ids['ops']), allow_history=True)
        assert result['status'] == 'recorded'
    with app.state.factory.begin() as db:
        result = selected_valuation_nav(db, app.state.settings, db.scalar(select(ValuationSelection)))
        assert result['status'] == 'recorded'
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 1


def test_ordinary_registration_resumes_history_in_same_transaction(env):
    app, client, ids = env; login(client)
    _, doc = incoming(env, code='NEWAPI', name='测试产品NEWAPI'); run(env)
    p = product(client, ids['a'], code='NEWAPI', shares=['总'])
    with app.state.factory.begin() as db:
        assert db.get(ValuationImport, doc).status == 'queued'
        assert requeue_product_sources(db, db.get(User, ids['ops']), db.get(Product, p['id'])) == []
    run(env)
    with app.state.factory() as db:
        assert db.scalar(select(EffectiveNav)) is not None


def test_resume_rechecks_actor_permission_before_worker_executes(env):
    app, client, ids = env; login(client)
    _, doc = incoming(env, code='REVOKE', name='测试产品REVOKE'); run(env)
    product(client, ids['a'], code='REVOKE', shares=['总'])
    with app.state.factory.begin() as db:
        membership = db.scalar(select(Membership).where(Membership.user_id == ids['ops'], Membership.manager_id == ids['a']))
        membership.roles = ['manager_head']
    run(env)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 0
        assert db.scalar(select(ParseJob).where(ParseJob.document_id == doc)).status == 'skipped'


def test_invalid_snapshot_never_publishes_and_new_version_keeps_old_nav(env):
    app, client, ids = env; login(client); p = product(client, ids['a'], shares=['总'])
    put_file(env, p, workbook(p, bad_balance=True)); run(env)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 0
    # A good day followed by a different version keeps the previously published NAV.
    put_file(env, p, day='2026-11-04'); run(env)
    with app.state.factory() as db:
        original = db.scalar(select(EffectiveNav)).record_id
    put_file(env, p, workbook(p, day='2026-11-04', futures=1040), day='2026-11-04'); run(env)
    with app.state.factory() as db:
        assert db.scalar(select(EffectiveNav)).record_id == original
        issue = db.scalar(select(ExceptionTask).where(ExceptionTask.kind == 'conflict'))
        assert issue.payload['reason'] == 'valuation_version_changed'
        assert issue.payload['record_ids'] == [original]


def test_selecting_first_valid_version_fills_gap_without_waiting_for_another_mail(env):
    app, client, ids = env; login(client); p = product(client, ids['a'], shares=['总'])
    put_file(env, p, workbook(p, bad_balance=True)); run(env)
    put_file(env, p); run(env)
    path = f"/api/products/{p['id']}/valuations/2026-11-05"
    detail = client.get(path).json()
    chosen = next(v['id'] for v in detail['versions'] if v['valid'])
    result = client.post(path+'/select', json={'snapshot_id': chosen, 'revision': detail['revision'], 'reason': '核对正确补发表'})
    assert result.status_code == 200, result.text
    with app.state.factory() as db:
        assert db.scalar(select(EffectiveNav)) is not None


def test_history_manifest_detects_drift_and_repeat_is_a_noop(env):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location('valuation_backfill', Path(__file__).resolve().parents[2] / 'scripts/backfill_valuation_nav.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    app, client, ids = env; login(client); p = product(client, ids['a'], shares=['总'])
    app.state.settings = replace(app.state.settings, valuation_nav_auto_from_date='2026-11-12')
    put_file(env, p); run(env)
    with app.state.factory() as db:
        plan = module.plan_row(db, db.scalar(select(ValuationSelection)))
    wrong = {**plan, 'unit_nav': '2'}
    with pytest.raises(ValueError, match='数据已变化'):
        module.apply_manifest(app.state.factory, app.state.settings, {'reason': 'test', 'rows': [wrong]}, 'wrong')
    manifest = {'reason': 'test', 'rows': [plan]}
    assert module.apply_manifest(app.state.factory, app.state.settings, manifest, 'reviewed')[0]['status'] == 'recorded'
    assert module.apply_manifest(app.state.factory, app.state.settings, manifest, 'reviewed')[0]['status'] == 'already_applied'
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 1
