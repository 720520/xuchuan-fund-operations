from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from sqlalchemy import func, select
from app.models import InvestorPositionSnapshot, InvestorShareEvent, BusinessMatter, PositionChange, PositionImportJob
from app.position_changes import run_position_change_checks
from conftest import login, product
from test_position_changes import setup, import_rows, receipt
from test_position_import_jobs import row


def check(setup):
    app, client, ids, _ = setup
    run_position_change_checks(app.state.factory, app.state.settings)
    result = client.get(f"/api/managers/{ids['a']}/position-changes")
    assert result.status_code == 200, result.text
    return [x for x in result.json()['items'] if x['change_kind'] == 'missing']


def missing(setup):
    p = setup[3]
    import_rows(setup, [row(p, day='2026-10-23', units=100), row(p, day='2026-10-23', name='另一投资者', units=10), row(p, day='2026-10-23', name='零余额', units=0)], 'baseline-missing')
    return import_rows(setup, [row(p, day='2026-10-26', name='另一投资者', units=10)], 'absent')


def test_missing_alert_is_not_zero_and_is_durable_deduplicated(setup):
    app, client, _, p = setup
    doc = missing(setup)
    rows = check(setup)
    assert len(rows) == 1
    change = rows[0]
    assert change['investor_name'] == '持仓投资者'
    assert change['after']['units'] is None and change['delta'] is None
    assert change['after']['document_id'] == doc
    assert change['before']['units'] == '100.000000'
    assert len(check(setup)) == 1
    import_rows(setup, [row(p, day='2026-10-27', name='另一投资者', units=10)], 'still-missing')
    assert [x['id'] for x in check(setup)] == [change['id']]
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(InvestorPositionSnapshot)) == 5
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0
    ledger = client.get(f"/api/investors/{change['investor_id']}/share-events").json()
    assert ledger['positions'][0]['current_units'] == '100.000000'


def test_missing_requires_manual_evidence_and_does_not_infer_transaction(setup):
    app, client, _, _ = setup
    missing(setup)
    receipt(setup, units='100')
    change = check(setup)[0]
    assert change['documents'] == []  # Missing is not a confirmed -100 delta.
    url = f"/api/position-changes/{change['id']}"
    assert client.post(url + '/documents', json={'revision':change['revision'],'document_id':change['after']['document_id']}).status_code == 422
    response = client.post(url + '/upload', data={'revision':change['revision']},files={'file':('托管核对确认.txt',b'checked evidence')})
    assert response.status_code == 200, response.text
    change=response.json()
    payload={'revision':change['revision'],'business_type':'redemption','confirmation_date':'2026-10-26'}
    assert client.post(url+'/complete',json=payload|{'create_matter':True}).status_code == 422
    payload['transaction']={'document_id':change['documents'][0]['document_id'],'confirmed_shares':'100','confirmed_amount':'125'}
    assert client.post(url+'/complete',json=payload).status_code == 200
    assert client.post(url+'/complete',json=payload).status_code == 409
    assert len(check(setup)) == 1 and check(setup)[0]['status']=='completed'
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 1
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0
        assert db.scalar(select(func.count()).select_from(InvestorPositionSnapshot)) == 4


def test_invalid_import_does_not_prove_absence(setup):
    app, _, _, p = setup
    import_rows(setup,[row(p,day='2026-10-23'),row(p,day='2026-10-23',name='另一投资者')],'base')
    import_rows(setup,[row(p,day='2026-10-26',name='另一投资者'),row(p,day='2026-10-26',units='broken')],'partial')
    assert check(setup)==[]


def test_scope_and_same_day_split_tables_are_unioned(setup):
    app, client, ids, p=setup
    other=product(client,ids['a'],'OTHER',shares=['总'])
    import_rows(setup,[row(p,day='2026-10-23'),row(p,day='2026-10-23',name='另一投资者'),row(other,day='2026-10-23',name='另一产品旧投资者')],'base')
    import_rows(setup,[row(p,day='2026-10-26',name='另一投资者')],'split-a')
    import_rows(setup,[row(p,day='2026-10-26')],'split-b')
    assert check(setup)==[]


def test_reappearance_then_new_absence_is_a_new_episode(setup):
    _,_,_,p=setup
    missing(setup);first=check(setup)[0]
    import_rows(setup,[row(p,day='2026-10-27'),row(p,day='2026-10-27',name='另一投资者',units=10)],'returns')
    assert len(check(setup))==1
    import_rows(setup,[row(p,day='2026-10-28',name='另一投资者',units=10)],'missing-again')
    rows=check(setup)
    assert len(rows)==2
    assert {r['before']['date'] for r in rows}=={'2026-10-23','2026-10-27'}


def test_late_history_does_not_repeat_existing_absence(setup):
    _,_,_,p=setup
    missing(setup);first=check(setup)[0]
    import_rows(setup,[row(p,day='2026-10-24')],'late-historical')
    assert [r['id'] for r in check(setup)]==[first['id']]


def test_two_workers_create_one_missing_alert_and_access_is_scoped(setup):
    app,client,ids,_=setup
    missing(setup)
    assert app.state.engine.dialect.name=='postgresql'
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _:run_position_change_checks(app.state.factory,app.state.settings),range(2)))
    rows=check(setup);assert len(rows)==1
    login(client,'otherops')
    assert client.get(f"/api/position-changes/{rows[0]['id']}").status_code==403
