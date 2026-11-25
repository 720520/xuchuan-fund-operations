from sqlalchemy import select

from app.models import Product, ProductGrant, ValuationSelection
from conftest import login, product
from test_valuations import put_file, run, workbook


def test_same_day_coverage_no_older_fallback_and_conflicts(env):
    app, client, ids = env
    login(client)
    first = product(client, ids['a'], 'H001', ['总'])
    older = product(client, ids['a'], 'H002', ['总'])
    missing = product(client, ids['a'], 'H003', ['总'])
    put_file(env, first, day='2026-11-05')
    put_file(env, older, day='2026-11-04')
    run(env)
    path = f"/api/managers/{ids['a']}/holdings-overview"
    response = client.get(path)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['date'] == '2026-11-05'
    assert data['scope'] == 'manager'
    items = {p['id']: p for p in data['products']}
    assert items[first['id']]['snapshot']['summary']['net_assets'] == '1290'
    assert len(items[first['id']]['snapshot']['holdings']) == 2  # No futures offset row.
    assert [a['code'] for a in items[first['id']]['snapshot']['accounts']] == ['1002', '1031']
    assert items[older['id']]['snapshot'] is None
    assert items[older['id']]['status'] == 'missing'
    assert items[missing['id']]['snapshot'] is None
    historical = client.get(path, params={'valuation_date': '2026-11-04'}).json()
    assert [p['id'] for p in historical['products'] if p['snapshot']] == [older['id']]
    # A new unresolved date remains visible, rather than falling back to an older version.
    put_file(env, first, day='2026-11-06')
    run(env)
    put_file(env, first, workbook(first, day='2026-11-06', futures=1040), day='2026-11-06')
    run(env)
    data = client.get(path).json()
    assert data['date'] == '2026-11-06'
    item = next(p for p in data['products'] if p['id'] == first['id'])
    assert item['status'] == 'conflict' and item['snapshot'] is None
    assert not any(p['snapshot'] for p in data['products'])
    assert client.get(path, params={'valuation_date': 'not-a-date'}).status_code == 422


def test_grants_scope_dates_and_manager_isolation(env):
    app, client, ids = env
    login(client)
    allowed = product(client, ids['a'], 'H001', ['总'])
    hidden = product(client, ids['a'], 'H002', ['总'])
    archived = product(client, ids['a'], 'H003', ['总'])
    put_file(env, allowed, day='2026-11-04')
    put_file(env, hidden, day='2026-11-05')
    put_file(env, archived, day='2026-11-06')
    run(env)
    with app.state.factory.begin() as db:
        db.get(Product, archived['id']).lifecycle_status = 'archived'
        db.add(ProductGrant(user_id=ids['fund'], product_id=allowed['id']))
    path = f"/api/managers/{ids['a']}/holdings-overview"
    all_data = client.get(path).json()
    assert all_data['date'] == '2026-11-05'
    assert len(all_data['products']) == 2
    login(client, 'fund')
    data = client.get(path).json()
    assert data['scope'] == 'authorized_products'
    assert data['date'] == '2026-11-04'  # Hidden products do not reveal their dates.
    assert [p['id'] for p in data['products']] == [allowed['id']]
    assert data['products'][0]['snapshot']
    assert hidden['name'] not in str(data)
    login(client, 'outsider')
    assert client.get(path).status_code == 403
    login(client, 'otherops')  # Existing group-wide read remains supported.
    assert client.get(path).json()['scope'] == 'manager'


def test_empty_and_invalid_versions_are_not_zero_holdings(env):
    app, client, ids = env
    login(client)
    path = f"/api/managers/{ids['a']}/holdings-overview"
    assert client.get(path).json() == {'date': None, 'scope': 'manager', 'products': []}
    p = product(client, ids['a'], 'H001', ['总'])
    data = client.get(path).json()
    assert data['date'] is None and data['products'][0]['snapshot'] is None
    put_file(env, p, workbook(p, bad_balance=True))
    run(env)
    data = client.get(path).json()
    assert data['date'] == '2026-11-05'
    assert data['products'][0]['status'] == 'needs_review'
    assert data['products'][0]['snapshot'] is None
    # Reads leave the adopted selection unchanged.
    with app.state.factory() as db:
        selection = db.scalar(select(ValuationSelection))
        assert selection.status == 'needs_review' and selection.snapshot_id is None
