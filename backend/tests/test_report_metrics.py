import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from app.models import ProductGrant, Product
from conftest import login, product
from test_weekly_report_center import create, add_nav
from test_weekly_report_designer import layout

DAY = '2026-11-27'


def setup(client, ids):
    login(client)
    p = product(client, ids['a'])
    url = f"/api/products/{p['id']}/report-metrics"
    scope = {'share_id': p['shares'][0]['id'], 'report_date': DAY}
    return p, url, scope


def define(client, manager, name='自定义规模'):
    r = client.post(f'/api/managers/{manager}/report-metric-definitions', json={
        'name': name, 'unit': '万元', 'decimals': 2, 'description': '报告截止日确认的规模，直接以万元录入'})
    assert r.status_code == 201, r.text
    return r.json()['key']


def value(client, url, key, scope, revision, number='12.345', note='依据已核签的规模表'):
    return client.post(f'{url}/{key}/value', json={**scope, 'revision': revision, 'value': number, 'source_note': note})


def review(client, url, key, scope, current, decision='verified', **overrides):
    return client.post(f'{url}/{key}/review', json={**scope, 'revision': current['cell_revision'],
        'fingerprint': current['fingerprint'], 'decision': decision, 'note': '已逐项对照来源原件', **overrides})


def test_manual_metric_review_refresh_history_and_optimistic_lock(env):
    app, client, ids = env
    p, url, scope = setup(client, ids); key = define(client, ids['a'])
    empty = client.get(url, params=scope).json()['metrics'][key]
    assert empty['review_status'] == 'missing_data' and not empty['can_review']
    submitted = value(client, url, key, scope, 0)
    assert submitted.status_code == 200, submitted.text
    pending = submitted.json()
    assert pending['raw'] is None and pending['display'] == '待核对'
    assert pending['candidate_display'] == '12.35万元'
    assert value(client, url, key, scope, 0).status_code == 409
    assert review(client, url, key, scope, pending, fingerprint='f'*64).status_code == 409
    assert review(client, url, key, scope, pending, note='  ').status_code == 422
    confirmed = review(client, url, key, scope, pending)
    assert confirmed.status_code == 200, confirmed.text
    checked = confirmed.json()
    assert checked['status'] == 'verified' and checked['display'] == '12.35万元'
    assert checked['review']['by'] == 'ops' and checked['review']['current']
    assert review(client, url, key, scope, pending).status_code == 409
    canvas = layout(); canvas['nodes'][1]['binding'] = key
    draft = create(client, ids['a'], p, canvas=canvas)
    path = f"/api/weekly-reports/{draft['id']}"
    assert client.get(path).json()['source_changed'] is False
    changed = value(client, url, key, scope, 2, '-0.125').json()
    assert changed['review_status'] == 'pending_review' and changed['raw'] is None
    assert changed['candidate_display'] == '-0.13万元'
    assert client.get(path).json()['source_changed'] is True
    assert client.get(path).json()['snapshot']['metrics'][key]['display'] == '12.35万元'
    refreshed = client.post(path + '/refresh', json={'revision': 1}).json()
    assert refreshed['snapshot']['metrics'][key]['raw'] is None
    assert client.get(path, params={'revision': 1}).json()['snapshot']['metrics'][key]['display'] == '12.35万元'
    rejected = review(client, url, key, scope, changed, 'rejected').json()
    assert rejected['review_status'] == 'rejected' and rejected['raw'] is None
    history = client.get(f'{url}/{key}/history', params=scope).json()
    assert history['total'] == 4
    assert [e['kind'] for e in history['items']] == ['rejected', 'submitted', 'verified', 'submitted']
    assert history['items'][0]['payload']['metric']['candidate_raw'] == '-0.125'
    assert client.get(f'{url}/{key}/history', params={**scope, 'offset': 4}).json()['items'] == []
    # A different report date must not silently reuse yesterday's manual value/review.
    assert client.get(url, params={**scope, 'report_date': '2026-11-28'}).json()['metrics'][key]['review_status'] == 'missing_data'
    with pytest.raises(DBAPIError):
        with app.state.factory.begin() as db:
            db.execute(text("UPDATE report_metric_definitions SET name='rewritten' WHERE key=:key"), {'key': key})
    with pytest.raises(DBAPIError):
        with app.state.factory.begin() as db:
            db.execute(text('DELETE FROM report_metric_events'))


def test_source_reviews_invalidate_on_corrections_and_block_anomalies(env):
    app, client, ids = env; p, url, scope = setup(client, ids)
    initial = client.get(url, params=scope).json()['metrics']
    assert initial['unit_nav']['review_status'] == 'missing_data'
    assert initial['annualized']['review_status'] == 'not_calculated'
    assert review(client, url, 'annualized', scope, initial['annualized']).status_code == 422
    assert review(client, url, 'unit_nav', scope, initial['unit_nav']).status_code == 422
    add_nav(client, ids['a'], p, '2026-11-20', '1.1')
    current = client.get(url, params=scope).json()['metrics']
    assert current['unit_nav']['source']['nav_date'] == '2026-11-20'
    assert current['net_assets']['display'] == '12345678.90元'
    assert current['total_shares']['raw'] is None
    assert current['unit_nav']['display'] == '1.1000'
    assert review(client, url, 'unit_nav', scope, current['unit_nav']).json()['review_status'] == 'verified'
    add_nav(client, ids['a'], p, DAY, '1.2')
    updated = client.get(url, params=scope).json()['metrics']['unit_nav']
    assert updated['review_status'] == 'pending_review' and updated['review']['current'] is False
    assert review(client, url, 'unit_nav', scope, current['unit_nav']).status_code == 409
    with app.state.factory.begin() as db:
        db.execute(text('UPDATE effective_nav SET reversal=true,revision=revision+1 WHERE share_id=:share AND valuation_date=:date'), {'share': scope['share_id'], 'date': DAY})
    anomaly = client.get(url, params=scope).json()['metrics']['unit_nav']
    assert anomaly['review_status'] == 'source_anomaly' and anomaly['raw'] is None
    assert anomaly['candidate_display'] == '1.1000' and not anomaly['can_review']
    assert review(client, url, 'unit_nav', scope, anomaly).status_code == 422
    assert value(client, url, 'unit_nav', scope, 1).status_code == 422
    with app.state.factory.begin() as db:
        db.get(Product, p['id']).currency = 'USD'
    assert client.get(url, params=scope).json()['metrics']['net_assets']['unit'] == 'USD'


def test_metric_permissions_share_isolation_and_custom_binding_validation(env):
    app, client, ids = env; p, url, scope = setup(client, ids)
    key = define(client, ids['a']); hidden = product(client, ids['a'], 'F002')
    other_scope = {**scope, 'share_id': hidden['shares'][0]['id']}
    assert value(client, url, key, other_scope, 0).status_code == 422
    assert client.get(url, params=other_scope).status_code == 422
    assert client.get(f'{url}/{key}/history', params=other_scope).status_code == 422
    catalog_url = f"/api/managers/{ids['a']}/report-metric-definitions"
    assert client.post(catalog_url, json={'name': '自定义规模', 'description': '重复'}).status_code == 409
    assert client.post(catalog_url, json={'name': '单位净值', 'description': '重复'}).status_code == 409
    canvas = layout(); canvas['nodes'][1]['binding'] = 'custom_' + 'a'*32
    data = {'product_id': p['id'], **scope, 'canvas': canvas}
    assert client.post(f"/api/managers/{ids['a']}/weekly-reports", json=data).status_code == 422
    assert client.post(f"/api/managers/{ids['a']}/weekly-report-templates", json={'name':'错误引用', 'canvas': canvas}).status_code == 422
    with app.state.factory.begin() as db:
        db.add(ProductGrant(user_id=ids['fund'], product_id=p['id']))
    login(client, 'fund')
    assert client.get(catalog_url).status_code == 200
    assert client.get(url, params=scope).status_code == 200
    assert client.get(f"/api/products/{hidden['id']}/report-metrics", params={**scope,'share_id':hidden['shares'][0]['id']}).status_code == 403
    assert value(client, url, key, scope, 0).status_code == 403
    current = client.get(url, params=scope).json()['metrics'][key]
    assert review(client, url, key, scope, current).status_code == 403
    assert client.post(catalog_url, json={'name':'无权', 'description':'测试'}).status_code == 403
    login(client, 'outsider')
    assert client.get(catalog_url).status_code == 403
    assert client.get(url, params=scope).status_code == 403
    assert client.get(f'{url}/{key}/history', params=scope).status_code == 403
    login(client, 'otherops'); other = product(client, ids['b'])
    canvas['nodes'][1]['binding'] = key
    assert client.post(f"/api/managers/{ids['b']}/weekly-report-templates", json={'name':'跨管理人', 'canvas':canvas}).status_code == 422


@pytest.mark.parametrize('number', ['NaN', 'Infinity', '1e100', '0.00000000001', 'not-a-number'])
def test_manual_values_require_finite_bounded_decimal(env, number):
    _, client, ids = env; p, url, scope = setup(client, ids); key = define(client, ids['a'])
    assert value(client, url, key, scope, 0, number).status_code == 422
    assert value(client, url, key, scope, 0, '0', '   ').status_code == 422
    zero = value(client, url, key, scope, 0, '0').json()
    assert zero['candidate_display'] == '0.00万元'
    assert review(client, url, key, scope, zero).json()['raw'] == '0'
