from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from sqlalchemy import func, select

from app.models import BusinessMatter, OperationWorkItem, ProductOperationException, ProductOperationRuleVersion
from app.operation_rules import calculate_opening_dates, opening_occurrences, refresh_reminder_items
from conftest import login, product
from test_business_matters import setup_business


def config(mode='monthly', **changes):
    return {'mode': mode, 'day': 15, 'quarter_month': 3, 'holiday_policy': 'postpone',
            'weekdays': [4], 'calendar_basis': 'trading_day', 'short_month_policy': 'month_end', **changes}


@pytest.mark.parametrize('rule,start,end,expected', [
    (config(day=31), '2026-02-03', '2026-03-03', ['2026-03-02']),
    (config(day=31, short_month_policy='skip'), '2026-02-03', '2026-03-03', []),
    (config(month_end=True), '2026-02-03', '2026-03-03', ['2026-03-02']),
    (config('quarterly'), '2026-01-01', '2026-12-31', ['2026-03-16', '2026-06-15', '2026-09-15', '2026-12-15']),
    (config('weekly', weekdays=[5], calendar_basis='workday'), '2026-10-10', '2026-10-10', ['2026-10-10']),
    (config('weekly', weekdays=[5]), '2026-10-10', '2026-10-12', ['2026-10-12']),
    (config(day=1), '2026-10-08', '2026-10-08', ['2026-10-08']),
    (config(day=1, holiday_policy='skip'), '2026-10-01', '2026-10-15', []),
    (config('quarterly_first_n_trading_days', quarter_month=1, business_days=2), '2026-10-09', '2026-10-31', ['2026-10-09']),
])
def test_calendar_dates_and_partial_query_consistency(rule, start, end, expected):
    result, errors = calculate_opening_dates(rule, date.fromisoformat(start), date.fromisoformat(end))
    assert [d.isoformat() for d in result] == expected
    assert not errors


def test_shifted_dates_and_unverified_year():
    items, _ = opening_occurrences(config(day=1), date(2026, 10, 8), date(2026, 10, 8))
    assert items == [{'date': date(2026, 10, 8), 'nominal_dates': [date(2026, 10, 1)]}]
    for basis in ['workday', 'trading_day']:
        result, errors = calculate_opening_dates(config(calendar_basis=basis), date(2027, 1, 1), date(2027, 12, 31))
        assert not result and errors and '2027' in errors[0][1]


def save(client, p, base=None, effective='2026-09-01', **rule):
    return client.put(f"/api/products/{p['id']}/opening-settings", json={
        'base_version_id': base, 'effective_from': effective, 'redemption_rule': config(**rule), 'source_note': '测试合同',
    })


def schedule(client, p, start='2026-10-01', days=31, **args):
    return client.get(f"/api/products/{p['id']}/opening-dates", params={'start': start, 'days': days, **args})


def test_setting_permissions_validation_and_concurrent_edits(env):
    app, client, ids = env
    login(client)
    p = product(client, ids['a'])
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(lambda _: save(client, p), range(2)))
    assert sorted(r.status_code for r in attempts) == [200, 409]
    first = next(r.json() for r in attempts if r.status_code == 200)
    assert first['redemption_rule']['archive_only']
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(OperationWorkItem)) == 0
    invalid = save(client, p, first['id'], mode='weekly', weekdays=[])
    assert invalid.status_code == 422
    login(client, 'colleague')
    assert schedule(client, p).status_code == 200
    assert save(client, p, first['id']).status_code == 403
    login(client, 'outsider')
    assert schedule(client, p).status_code == 403
    assert save(client, p, first['id']).status_code == 403


def test_date_linking_history_and_stale_selection(env):
    app, client, ids = env
    login(client)
    p, investor = setup_business(client, ids)
    first = save(client, p, day=15).json()
    dates = schedule(client, p).json()
    assert dates['items'][0]['date'] == '2026-10-15'
    payload = {'product_id': p['id'], 'investor_id': investor['id'], 'business_type': 'redemption',
               'application_date': '2026-10-01', 'open_date': '2026-10-15', 'validate_opening_date': True,
               'opening_settings_version_id': dates['settings_version_id']}
    created = client.post(f"/api/managers/{ids['a']}/business-matters", json=payload)
    assert created.status_code == 200, created.text
    record = created.json()
    assert record['operation_rule_version_id'] == first['id']
    assert record['confirmation_date'] is None and record['expected_confirmation_date'] is None
    second = save(client, p, first['id'], effective='2026-10-01', day=20).json()
    assert schedule(client, p).json()['items'][0]['date'] == '2026-10-20'
    assert client.post(f"/api/managers/{ids['a']}/business-matters", json=payload).status_code == 409
    payload['opening_settings_version_id'] = second['id']
    assert client.post(f"/api/managers/{ids['a']}/business-matters", json=payload).status_code == 409
    # Ordinary notes edit on a saved business preserves the historical rule and date.
    update = client.put(f"/api/business-matters/{record['id']}", json={**payload, 'validate_opening_date': False,
        'revision': record['revision'], 'notes': '补充备注'})
    assert update.status_code == 200, update.text
    assert update.json()['operation_rule_version_id'] == first['id']
    assert update.json()['open_date'] == '2026-10-15'
    payload.update(open_date=None, application_date=None, opening_settings_version_id=None)
    assert client.post(f"/api/managers/{ids['a']}/business-matters", json=payload).status_code == 200
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 2


def test_reminders_preserve_rules_exceptions_and_no_duplicate_tasks(env, monkeypatch):
    import app.operation_rules as rules
    monkeypatch.setattr(rules, 'local_today', lambda: date(2026, 10, 21))
    app, client, ids = env
    login(client)
    p = product(client, ids['a'])
    first = save(client, p).json()
    with app.state.factory.begin() as db:
        exception = ProductOperationException(manager_id=ids['a'], product_id=p['id'], event_date='2026-11-18',
            business_type='redemption', action='open', note='临时开放', created_by=ids['ops'])
        db.add(exception); db.flush(); exception_id = exception.id
    reminder = client.put(f"/api/products/{p['id']}/reminder-settings", json={
        'base_version_id': first['id'], 'disclosure_months': [11, 12], 'disclosure_day': 25,
        'term_end': '2026-12-31'})
    assert reminder.status_code == 200, reminder.text
    assert reminder.json()['redemption_rule'] == first['redemption_rule']
    with app.state.factory() as db:
        assert db.get(ProductOperationException, exception_id).status == 'active'
        count = db.scalar(select(func.count()).select_from(OperationWorkItem))
    next_version = save(client, p, reminder.json()['id'], effective='2026-10-21', day=20)
    assert next_version.status_code == 200, next_version.text
    assert next_version.json()['disclosure_day'] == 25
    assert next_version.json()['term_end'] == '2026-12-31'
    refresh_reminder_items(app.state.factory)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(OperationWorkItem)) == count
    dates = schedule(client, p, start='2026-11-01', days=30).json()
    assert [i['date'] for i in dates['items']] == ['2026-11-18', '2026-11-20']


def test_scoped_closed_and_future_rules(env):
    app, client, ids = env
    login(client)
    p = product(client, ids['a'], shares=['A', 'B'])
    first = save(client, p).json()
    with app.state.factory.begin() as db:
        rule = db.get(ProductOperationRuleVersion, first['id'])
        rule.share_class_ids = [p['shares'][0]['id']]
        rule.closed_period_end = '2026-10-20'
    assert not schedule(client, p).json()['items']
    assert not schedule(client, p, share_id=p['shares'][0]['id']).json()['items']
    future = save(client, p, first['id'], effective='2026-12-01', day=20)
    assert future.status_code == 200
    dates = schedule(client, p, start='2026-11-01', days=60, share_id=p['shares'][0]['id']).json()['items']
    assert [item['date'] for item in dates] == ['2026-11-16', '2026-12-21']
    assert [item['rule_version_id'] for item in dates] == [first['id'], future.json()['id']]
