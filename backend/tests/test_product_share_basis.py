from decimal import Decimal

from sqlalchemy import select

from app.models import Document, EffectiveNav, NavRecord, NavSource, ValuationSelection
from app.nav import add_nav
from app.models import Product, ShareClass
from app.services import archive
from conftest import login, product
from test_valuations import put_file, run, workbook


def latest(client, ids, p):
    products = client.get(f"/api/managers/{ids['a']}/products").json()
    item = next(x for x in products if x['id'] == p['id'])
    return next(s['latest'] for s in item['shares'] if s['name'] == '总')


def test_selected_same_day_shares_have_previewable_basis_without_rewriting_nav(env):
    app, client, ids = env
    login(client)
    p = product(client, ids['a'], shares=['总', 'A类'])
    document_id = put_file(env, p)
    run(env)
    before = latest(client, ids, p)
    basis = before['total_shares_basis']
    assert basis['value'] == '1290'
    assert basis['label'] == '资产估值表'
    assert basis['valuation_date'] == before['valuation_date']
    assert basis['document_id'] == document_id
    assert '行' in basis['location']
    assert before['total_shares'] is None
    assert client.get(f'/api/documents/{document_id}/preview').status_code == 200
    with app.state.factory() as db:
        assert db.get(NavRecord, before['id']).total_shares is None
        assert db.scalar(select(EffectiveNav.record_id)) == before['id']
    login(client, 'colleague')
    assert latest(client, ids, p)['total_shares_basis']['value'] == '1290'
    assert client.get(f'/api/documents/{document_id}/preview').status_code == 403
    login(client, 'outsider')
    assert client.get(f"/api/managers/{ids['a']}/products").status_code == 403


def test_pending_estimate_and_other_dates_do_not_fill_share_count(env):
    app, client, ids = env
    login(client)
    p = product(client, ids['a'], shares=['总'])
    put_file(env, p)
    run(env)
    put_file(env, p, workbook(p, futures=1040))
    run(env)
    assert latest(client, ids, p)['total_shares_basis'] is None
    # Even a ready previous-day estimate cannot fill a new day's missing count.
    with app.state.factory.begin() as db:
        selection = db.scalar(select(ValuationSelection))
        selection.status = 'ready'
        add_nav(db, ids['a'], db.get(Product, p['id']), db.get(ShareClass, p['shares'][0]['id']),
                {'valuation_date': '2026-11-06', 'unit_nav': '1'}, None)
    assert latest(client, ids, p)['valuation_date'] == '2026-11-06'
    assert latest(client, ids, p)['total_shares_basis'] is None


def test_incompatible_nav_does_not_use_estimate(env):
    app, client, ids = env
    login(client)
    p = product(client, ids['a'], shares=['总'])
    with app.state.factory.begin() as db:
        add_nav(db, ids['a'], db.get(Product, p['id']), db.get(ShareClass, p['shares'][0]['id']),
                {'valuation_date': '2026-11-05', 'unit_nav': '1.1'}, None)
    put_file(env, p)
    run(env)
    assert latest(client, ids, p)['total_shares_basis'] is None


def test_existing_total_uses_its_field_source_not_primary_document(env):
    app, client, ids = env
    login(client)
    p = product(client, ids['a'], shares=['总'])
    with app.state.factory.begin() as db:
        wrong = archive(db, app.state.settings, ids['a'], 'unit-only.txt', b'unit only', 'email')
        original = archive(db, app.state.settings, ids['a'], 'shares.txt', b'total shares: 0', 'email')
        r = NavRecord(manager_id=ids['a'], product_id=p['id'], share_id=p['shares'][0]['id'],
                      valuation_date='2026-11-05', unit_nav=Decimal('1'), total_shares=Decimal('0'),
                      document_id=wrong.id, source='consolidated', row_key='unit:1', validation=[])
        db.add(r); db.flush()
        db.add(EffectiveNav(manager_id=ids['a'], share_id=r.share_id, valuation_date=r.valuation_date, record_id=r.id))
        db.add(NavSource(manager_id=ids['a'], share_id=r.share_id, valuation_date=r.valuation_date,
                         record_id=r.id, document_id=original.id, row_key='Sheet1:4', values={'total_shares': '0'}))
        original_id = original.id
    basis = latest(client, ids, p)['total_shares_basis']
    assert Decimal(basis['value']) == 0
    assert basis['document_id'] == original_id
    assert basis['location'] == 'Sheet1:4'
    assert basis['label'] == '净值邮件'


def test_stopped_source_does_not_supply_fallback(env):
    from app.models import ParseJob
    app, client, ids = env
    login(client)
    p = product(client, ids['a'], shares=['总'])
    document_id = put_file(env, p)
    run(env)
    with app.state.factory.begin() as db:
        job = db.scalar(select(ParseJob).where(ParseJob.document_id == document_id))
        job.status = 'skipped'
        job.result = {'mail_disposition': 'void'}
    assert latest(client, ids, p)['total_shares_basis'] is None
