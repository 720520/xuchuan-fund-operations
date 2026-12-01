import pytest
from sqlalchemy import select, func

from app.models import (Document, EffectiveNav, ExceptionTask, NavRecord, NavSource,
                        Product, ShareClass, ValuationSelection)
from app.nav import add_nav
from app.nav_reconciliation import consolidate, source_details
from app.exceptions import open_issue
from conftest import login, product
from test_valuations import put_file, run


def incoming(db, ids, p, **fields):
    return add_nav(db, ids['a'], db.get(Product, p['id']), db.get(ShareClass, p['shares'][0]['id']),
                   {'valuation_date': '2026-11-05', 'unit_nav': '1', **fields})


def setup(env):
    app, client, ids = env; login(client); p = product(client, ids['a'], shares=['总'])
    did = put_file(env, p); run(env)
    return app, ids, p, did


def test_adopted_valuation_and_complete_nav_merge_keep_evidence_and_close_legacy_once(env):
    app, ids, p, did = setup(env)
    with app.state.factory.begin() as db:
        e = db.scalar(select(EffectiveNav)); original = db.get(NavRecord, e.record_id)
        new = incoming(db, ids, p, accumulated_nav='1', net_assets='1290', total_shares='1290')
        assert e.record_id == new.id
        assert db.scalar(select(func.count()).select_from(ExceptionTask)) == 0
        assert original.total_shares is None
        assert any(s['document_id'] == did for s in source_details(db, new)['sources'])
        e.record_id = original.id
        issue = open_issue(db, ids['a'], 'conflict', f'conflict:{e.share_id}:{e.valuation_date}',
            {'record_ids': [original.id, new.id], 'reason': 'valuation_source_choice'}, p['id'], e.share_id, e.valuation_date)
        result = consolidate(db, [original, new], e, issue)
        assert result['status'] == 'completed' and issue.status == 'resolved'
        revision = issue.revision
        count = db.scalar(select(func.count()).select_from(NavSource))
        consolidate(db, [original, new], e, issue)
        assert issue.revision == revision and db.scalar(select(func.count()).select_from(NavSource)) == count


@pytest.mark.parametrize('fields,reason', [({'unit_nav': '1.01'}, None),
    ({'total_shares': '1291'}, 'valuation_summary_difference'),
    ({'net_assets': '1291'}, 'valuation_summary_difference'),
    ({'accumulated_nav': '1.01'}, 'valuation_summary_difference')])
def test_real_differences_stay_open_including_fields_missing_from_valuation_nav(env, fields, reason):
    app, ids, p, _ = setup(env)
    with app.state.factory.begin() as db:
        before = db.scalar(select(EffectiveNav)).record_id
        incoming(db, ids, p, **fields)
        issue = db.scalar(select(ExceptionTask).where(ExceptionTask.kind == 'conflict'))
        assert issue.status == 'open' and issue.payload.get('reason') == reason
        assert db.scalar(select(EffectiveNav)).record_id == before


def test_later_fill_still_checks_inherited_valuation_evidence(env):
    app, ids, p, _ = setup(env)
    with app.state.factory.begin() as db:
        first = incoming(db, ids, p, net_assets='1290')
        assert db.scalar(select(EffectiveNav)).record_id == first.id
        incoming(db, ids, p, net_assets='1290', total_shares='1291')
        assert db.scalar(select(EffectiveNav)).record_id == first.id
        assert db.scalar(select(ExceptionTask)).payload['reason'] == 'valuation_summary_difference'


def test_pending_version_prevents_automatic_source_selection(env):
    app, ids, p, _ = setup(env)
    with app.state.factory.begin() as db:
        db.scalar(select(ValuationSelection)).status = 'needs_review'
        before = db.scalar(select(EffectiveNav)).record_id
        incoming(db, ids, p, total_shares='1290')
        assert db.scalar(select(EffectiveNav)).record_id == before
        assert db.scalar(select(ExceptionTask)).payload['reason'] == 'valuation_version_changed'


def test_stopped_valuation_original_prevents_merge(env):
    from app.models import ParseJob
    app, ids, p, did = setup(env)
    with app.state.factory.begin() as db:
        job = db.scalar(select(ParseJob).where(ParseJob.document_id == did))
        job.status = 'skipped'; job.result = {**job.result, 'mail_disposition': 'void'}
        before = db.scalar(select(EffectiveNav)).record_id
        incoming(db, ids, p, total_shares='1290')
        assert db.scalar(select(EffectiveNav)).record_id == before
        assert db.scalar(select(ExceptionTask)).payload['reason'] == 'valuation_source_stopped'


def test_repair_manifest_rejects_drift_and_replay_does_not_write(env):
    import importlib.util
    from pathlib import Path
    from app.models import AuditEvent
    spec = importlib.util.spec_from_file_location('repair_recurring_nav', Path(__file__).resolve().parents[2] / 'scripts/repair_recurring_nav.py')
    repair = importlib.util.module_from_spec(spec); spec.loader.exec_module(repair)
    app, ids, p, _ = setup(env)
    with app.state.factory.begin() as db:
        e = db.scalar(select(EffectiveNav)); original = db.get(NavRecord, e.record_id)
        new = incoming(db, ids, p, total_shares='1290')
        e.record_id = original.id
        open_issue(db, ids['a'], 'conflict', f'conflict:{e.share_id}:{e.valuation_date}',
            {'record_ids': [original.id, new.id], 'reason': 'valuation_source_choice'}, p['id'], e.share_id, e.valuation_date)
    plan = repair.make_plan(app.state.factory)
    wrong = {**plan, 'items': [{**plan['items'][0], 'state_hash': 'changed'}]}
    with pytest.raises(ValueError, match='数据已变化'):
        repair.apply_plan(app.state.factory, app.state.settings, wrong)
    assert repair.apply_plan(app.state.factory, app.state.settings, plan)['counts'] == {'completed': 1}
    with app.state.factory() as db:
        count = db.scalar(select(func.count()).select_from(AuditEvent))
    assert repair.apply_plan(app.state.factory, app.state.settings, plan)['counts'] == {'already_resolved': 1}
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == count
