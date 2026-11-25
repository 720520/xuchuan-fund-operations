import hashlib
from decimal import Decimal

import pytest
from sqlalchemy import select, func, text
from sqlalchemy.exc import DBAPIError

from app.models import Document, NavRecord, NavSource, Product, ShareClass, EffectiveNav, ExceptionTask, Mailbox
from app.nav import add_nav, process_document
from app.nav_reconciliation import consolidate, source_details
from app.exceptions import open_issue
from app.worker import run_once
from conftest import login, product


def observe(app, ids, p, tag, **values):
    with app.state.factory.begin() as db:
        document = Document(manager_id=ids['a'], filename=tag + '.xlsx',
            sha256=hashlib.sha256(tag.encode()).hexdigest(), storage_key=tag,
            size=100, media_type='application/octet-stream', source='email', metadata_json={})
        db.add(document); db.flush()
        record = add_nav(db, ids['a'], db.get(Product, p['id']),
            db.get(ShareClass, p['shares'][0]['id']),
            {'valuation_date': '2026-08-28', 'unit_nav': '1.25', **values},
            document=document, row_key='净值表:2')
        return record.id, document.id


def effective(app, p):
    with app.state.factory() as db:
        pointer = db.get(EffectiveNav, (p['shares'][0]['id'], '2026-08-28'))
        return db.get(NavRecord, pointer.record_id)


def test_complementary_fields_preserve_raw_values_and_each_field_source(env):
    app, client, ids = env; login(client); p = product(client, ids['a'])
    a, ad = observe(app, ids, p, 'assets', net_assets='125', cash='0')
    b, bd = observe(app, ids, p, 'shares', total_shares='100')
    merged = effective(app, p)
    assert merged.source == 'consolidated'
    assert merged.net_assets == Decimal('125') and merged.total_shares == Decimal('100')
    assert merged.reported_metrics['cash'] == '0'
    with app.state.factory() as db:
        assert db.get(NavRecord, a).total_shares is None
        assert db.get(NavRecord, b).net_assets is None
        assert db.scalar(select(func.count()).select_from(ExceptionTask)) == 0
    sources = client.get(f'/api/nav/{merged.id}/sources').json()['sources']
    facts = {s['document_id']: {f['field']: f['value'] for f in s['fields']} for s in sources}
    assert 'net_assets' in facts[ad] and 'total_shares' not in facts[ad]
    assert 'total_shares' in facts[bd] and 'net_assets' not in facts[bd]
    assert facts[ad]['cash'] == '0'
    assert all(s['row_key'] == '净值表:2' for s in sources)
    observe(app, ids, p, 'less-complete')
    assert effective(app, p).id == merged.id  # Never erase a populated field.
    with pytest.raises(DBAPIError), app.state.engine.begin() as db:
        db.execute(text("UPDATE nav_sources SET row_key='bad'"))
    login(client, 'outsider')
    assert client.get(f'/api/nav/{merged.id}/sources').status_code in (403, 404)


def test_actual_conflict_zero_and_metrics_are_not_hidden_by_missing_values(env):
    app, client, ids = env; login(client); p = product(client, ids['a'])
    first, _ = observe(app, ids, p, 'zero', net_assets='0', cash='0')
    observe(app, ids, p, 'different', net_assets='125', cash='10')
    observe(app, ids, p, 'bridge', total_shares='100')
    with app.state.factory() as db:
        issue = db.scalar(select(ExceptionTask).where(ExceptionTask.kind == 'conflict'))
        assert issue.status == 'open'
        assert set(issue.payload['fields']) == {'net_assets', 'cash'}
    assert effective(app, p).id == first


def test_full_source_reused_without_synthetic_and_old_null_conflict_closed_once(env):
    app, client, ids = env; login(client); p = product(client, ids['a'])
    first, _ = observe(app, ids, p, 'partial', net_assets='125')
    second, _ = observe(app, ids, p, 'full', net_assets='125', total_shares='100')
    assert effective(app, p).id == second
    with app.state.factory.begin() as db:
        records = [db.get(NavRecord, id) for id in (first, second)]
        e = db.get(EffectiveNav, (records[0].share_id, records[0].valuation_date))
        e.record_id = first
        issue = open_issue(db, ids['a'], 'conflict', f'conflict:{e.share_id}:{e.valuation_date}',
            {'record_ids': [first, second]}, p['id'], e.share_id, e.valuation_date)
        result = consolidate(db, records, e, issue)
        assert result['filled_fields'] == ['total_shares']
        assert issue.status == 'resolved'
        revision = issue.revision
        source_count = db.scalar(select(func.count()).select_from(NavSource))
        consolidate(db, records, e, issue)
        assert issue.revision == revision
        assert db.scalar(select(func.count()).select_from(NavSource)) == source_count


def test_duplicate_parse_keeps_both_documents_without_new_nav_and_metrics_compared(env):
    app, client, ids = env; login(client); p = product(client, ids['a'])
    docs = []
    for suffix, cash in [('a', '0'), ('b', '0'), ('c', '10')]:
        raw = f'产品代码,份额类别,估值日期,单位净值,资产净值,现金,备注\nF001,A,2026-08-28,1.25,125,{cash},{suffix}\n'.encode()
        response = client.post(f"/api/managers/{ids['a']}/documents",
            files={'file': (suffix + '.csv', raw, 'text/csv')})
        assert response.status_code == 201
        docs.append(response.json()['id'])
        run_once(app.state.factory, app.state.settings)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 2
        e = effective(app, p)
        sources = source_details(db, e)['sources']
        assert {s['document_id'] for s in sources} == set(docs[:2])
        issue = db.scalar(select(ExceptionTask).where(ExceptionTask.kind == 'conflict'))
        assert issue.payload['fields'] == ['cash']


def test_identical_bytes_expand_to_two_mailboxes_without_reparsing(env):
    app, client, ids = env; login(client); p = product(client, ids['a'])
    rid, did = observe(app, ids, p, 'same-bytes', net_assets='125')
    with app.state.factory.begin() as db:
        original = db.get(Document, did)
        for number in (1, 2):
            box = Mailbox(manager_id=ids['a'], label=f'邮箱{number}', env_prefix=f'BOX{number}',
                          username=f'test{number}@example.com', since='2026-01-01')
            db.add(box); db.flush()
            db.add(Document(manager_id=ids['a'], filename='copy.xlsx', sha256=original.sha256,
                storage_key=original.storage_key, size=100, media_type=original.media_type,
                source='email', metadata_json={'mailbox_id':box.id, 'folder':'INBOX'}))
    sources = client.get(f'/api/nav/{rid}/sources').json()['sources']
    assert {o['mailbox'] for s in sources for o in s['origins']} == {'邮箱1', '邮箱2'}
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 1


def test_validation_and_cross_share_do_not_merge(env):
    app, client, ids = env; login(client); p = product(client, ids['a'])
    rid, _ = observe(app, ids, p, 'valid', net_assets='125')
    bad, _ = observe(app, ids, p, 'negative', total_shares='-1')
    assert effective(app, p).id == rid
    q = product(client, ids['a'], code='F002')
    other, _ = observe(app, ids, q, 'other', total_shares='100')
    with app.state.factory.begin() as db:
        records = [db.get(NavRecord, id) for id in [rid, other]]
        with pytest.raises(ValueError):
            consolidate(db, records)
        result = consolidate(db, [db.get(NavRecord, rid), db.get(NavRecord, bad)])
        assert result['status'] == 'validation_pending'


def test_parallel_complements_have_one_effective_and_all_sources(env):
    from concurrent.futures import ThreadPoolExecutor
    app, client, ids = env
    if app.state.engine.dialect.name != 'postgresql':
        pytest.skip('requires PostgreSQL row locks')
    login(client); p = product(client, ids['a'])
    def receive(item):
        tag, values = item
        return observe(app, ids, p, tag, **values)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(receive, [('assets', {'net_assets':'125'}), ('shares', {'total_shares':'100'})]))
    merged = effective(app, p)
    assert merged.net_assets == Decimal('125') and merged.total_shares == Decimal('100')
    with app.state.factory() as db:
        assert len(source_details(db, merged)['sources']) == 2
        assert db.scalar(select(func.count()).select_from(EffectiveNav)) == 1
        assert db.scalar(select(func.count()).select_from(ExceptionTask)) == 0
