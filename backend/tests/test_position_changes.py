"""Synthetic holding-change and confirmation follow-up acceptance tests."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from app import services
from app.models import (AuditEvent, BusinessMatter, BusinessMatterDocument, ExceptionTask,
    Investor, InvestorPositionSnapshot, InvestorShareEvent, MailItem, PositionChange,
    PositionChangeDocument, PositionChangeMatter, PositionChangeWatch, PositionConfirmation)
from app.position_changes import parse_confirmation, run_position_change_checks
from app.position_imports import run_position_imports
from conftest import login, product
from test_position_import_jobs import row, source


@pytest.fixture
def setup(env):
    app, client, ids = env
    login(client)
    p = product(client, ids['a'], 'WATCH', shares=['总'])
    with app.state.factory.begin() as db:
        db.add(PositionChangeWatch(manager_id=ids['a'], started_at='2020-01-01T00:00:00+00:00'))
    return app, client, ids, p


def import_rows(setup, rows, tag, **kwargs):
    app, _, ids, _ = setup
    doc = source(app, ids, rows, tag=tag, **kwargs)
    run_position_imports(app.state.factory, app.state.settings)
    return doc


def make_change(setup, *, ambiguous=False):
    _, client, ids, p = setup
    import_rows(setup, [row(p, day='2026-10-23', units=100)], 'baseline')
    rows = [row(p, day='2026-10-26', units=80)]
    import_rows(setup, rows * (2 if ambiguous else 1), 'changed')
    response = client.get(f"/api/managers/{ids['a']}/position-changes")
    assert response.status_code == 200, response.text
    assert response.json()['total'] == 1
    return response.json()['items'][0]


def receipt(setup, *, units='20', name='持仓投资者', share='总', day='2026-10-26', kind='赎回', content=None, suffix='txt', tag='receipt'):
    app, _, ids, p = setup
    body = content or f"产品代码：{p['code']}\n投资者名称：{name}\n份额类别：{share}\n确认日期：{day}\n业务类型：{kind}\n确认份额：{units}\n".encode()
    with app.state.factory.begin() as db:
        parent = services.archive(db, app.state.settings, ids['a'], f'{tag}.eml', f'From: qa@invalid\nSubject: {tag} 确认单\n\n确认单'.encode(), 'email')
        mail = MailItem(manager_id=ids['a'], document_id=parent.id, title=f'{tag}确认单', sender='qa@invalid', category='investor_redemption', handling_mode='receipt')
        db.add(mail); db.flush()
        doc = services.archive(db, app.state.settings, ids['a'], f'{tag}确认单.{suffix}', body, 'email_attachment', parent_id=parent.id)
        return doc.id


def detail(setup, change):
    return setup[1].get(f"/api/position-changes/{change['id']}").json()


def test_baseline_same_units_duplicates_late_history_and_activation_cutoff(setup):
    app, client, ids, p = setup
    import_rows(setup, [row(p, day='2026-10-23', units=100)], 'base')
    import_rows(setup, [row(p, day='2026-10-24', units=100)], 'same')
    import_rows(setup, [row(p, day='2026-10-24', units=100)], 'duplicate')
    import_rows(setup, [row(p, day='2026-10-01', units=1)], 'late')
    import_rows(setup, [row(p, day='2026-10-25', units=90)], 'old-receipt', received_at='2019-01-01T00:00:00+00:00')
    assert client.get(f"/api/managers/{ids['a']}/position-changes").json()['total'] == 0
    import_rows(setup, [row(p, day='2026-10-26', units=0)], 'zero')
    change = client.get(f"/api/managers/{ids['a']}/position-changes").json()['items'][0]
    assert change['before']['units'] == '90.000000' and change['after']['units'] == '0.000000'
    run_position_imports(app.state.factory, app.state.settings)
    assert client.get(f"/api/managers/{ids['a']}/position-changes").json()['total'] == 1
    tasks = client.get(f"/api/managers/{ids['a']}/tasks").json()
    assert len([t for t in tasks if t['payload'].get('position_change_id')]) == 1


@pytest.mark.parametrize('before', [False, True])
def test_receipt_before_or_after_change_auto_links_but_never_completes(setup, before):
    app, client, _, _ = setup
    if before:
        doc_id = receipt(setup)
        run_position_change_checks(app.state.factory, app.state.settings)
    change = make_change(setup)
    if not before:
        doc_id = receipt(setup)
    run_position_change_checks(app.state.factory, app.state.settings)
    change = detail(setup, change)
    assert change['status'] == 'needs_review'
    assert change['documents'][0]['document_id'] == doc_id
    assert change['documents'][0]['method'] == 'automatic'
    assert change['documents'][0]['recognized'][0]['business_type'] == 'redemption'
    revision = change['revision']
    run_position_change_checks(app.state.factory, app.state.settings)
    assert detail(setup, change)['revision'] == revision
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0


@pytest.mark.parametrize('values', [{'name': '另一投资者'}, {'units': '21'}, {'share': 'B类'}, {'day': '2026-10-23'}, {'kind': '申购'}])
def test_receipt_mismatch_never_auto_links(setup, values):
    app, _, _, _ = setup
    change = make_change(setup)
    receipt(setup, **values)
    run_position_change_checks(app.state.factory, app.state.settings)
    assert not detail(setup, change)['documents']


def test_duplicate_source_names_are_reviewed_not_inferred(setup):
    app, client, _, _ = setup
    change = make_change(setup, ambiguous=True)
    assert change['review_reason'] == 'duplicate_statement_rows'
    receipt(setup)
    run_position_change_checks(app.state.factory, app.state.settings)
    assert not detail(setup, change)['documents']
    response = client.post(f"/api/position-changes/{change['id']}/upload", data={'revision': change['revision']}, files={'file': ('确认单.txt', b'corrected identity evidence')})
    assert response.status_code == 200, response.text
    change = response.json()
    bad = client.post(f"/api/position-changes/{change['id']}/complete", json={'revision': change['revision'], 'business_type': 'redemption', 'confirmation_date': '2026-10-26', 'transaction': {'document_id':change['documents'][0]['document_id'], 'confirmed_shares':'20', 'confirmed_amount':'25'}})
    assert bad.status_code == 200  # Evidence required; supplemental notes are optional.


def test_manual_upload_complete_creates_case_without_changing_balance(setup):
    app, client, ids, _ = setup
    change = make_change(setup)
    with app.state.factory() as db:
        facts = list(db.scalars(select(InvestorPositionSnapshot.id)))
    url = f"/api/position-changes/{change['id']}"
    response = client.post(url + '/upload', data={'revision': change['revision']}, files={'file': ('赎回确认单.txt', b'confirmation signed')})
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated['status'] == 'needs_review'
    assert client.post(url + '/complete', json={'revision': change['revision'], 'business_type': 'redemption', 'confirmation_date': '2026-10-26'}).status_code == 409
    payload = {'revision': updated['revision'], 'business_type': 'redemption', 'confirmation_date': '2026-10-26', 'create_matter': True, 'transaction': {'document_id': updated['documents'][0]['document_id'], 'confirmed_shares':'20', 'confirmed_amount':'25'}}
    response = client.post(url + '/complete', json=payload)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'completed'
    assert client.post(url + '/complete', json=payload).status_code == 409
    with app.state.factory() as db:
        assert set(db.scalars(select(InvestorPositionSnapshot.id))) == set(facts)
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0
        matter = db.scalar(select(BusinessMatter))
        assert matter.confirmed_shares == Decimal(20) and matter.status == 'confirmed'
        assert db.scalar(select(BusinessMatterDocument)).evidence_role == 'confirmation'
        task = db.scalar(select(ExceptionTask).where(ExceptionTask.dedup_key == f"position_change:{change['id']}"))
        assert task.status == 'resolved'
    ledger = client.get(f"/api/investors/{change['investor_id']}/share-events").json()
    assert ledger['positions'][0]['current_units'] == '80.000000'


def test_existing_matter_multiple_evidence_and_revision_protection(setup):
    app, client, ids, p = setup
    change = make_change(setup)
    with app.state.factory.begin() as db:
        matter = BusinessMatter(manager_id=ids['a'], investor_id=change['investor_id'], product_id=p['id'], share_id=change['share_id'], business_type='redemption', confirmation_date='2026-10-26', confirmed_shares=20, created_by=ids['ops'], updated_by=ids['ops'])
        db.add(matter); db.flush(); mid = matter.id
    run_position_change_checks(app.state.factory, app.state.settings)
    change = detail(setup, change)
    assert change['matters'][0]['id'] == mid
    for i in range(2):
        response = client.post(f"/api/position-changes/{change['id']}/upload", data={'revision': change['revision']}, files={'file': (f'确认单{i}.txt', f'evidence-{i}'.encode())})
        assert response.status_code == 200
        change = response.json()
    with app.state.factory.begin() as db:
        db.get(BusinessMatter, mid).revision += 1
    payload = {'revision': change['revision'], 'business_type': 'multiple', 'matter_revisions': {mid: change['matters'][0]['revision']}}
    response = client.post(f"/api/position-changes/{change['id']}/complete", json=payload)
    assert response.status_code == 409
    change = detail(setup, change)
    payload['matter_revisions'][mid] = change['matters'][0]['revision']
    response = client.post(f"/api/position-changes/{change['id']}/complete", json=payload)
    assert response.status_code == 200, response.text
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 1
        assert db.scalar(select(func.count()).select_from(BusinessMatterDocument)) == 2
        assert db.get(BusinessMatter, mid).work_status == 'pending'


def test_rejected_auto_match_stays_removed_and_can_be_manually_restored(setup):
    app, client, _, _ = setup
    change = make_change(setup); doc = receipt(setup)
    run_position_change_checks(app.state.factory, app.state.settings); change = detail(setup, change)
    url = f"/api/position-changes/{change['id']}"
    response = client.post(url + f'/documents/{doc}/remove', json={'revision': change['revision']})
    assert response.status_code == 200 and response.json()['documents'] == []
    run_position_change_checks(app.state.factory, app.state.settings)
    change = detail(setup, change); assert not change['documents']
    response = client.post(url + '/documents', json={'revision': change['revision'], 'document_id': doc})
    assert response.status_code == 200 and response.json()['documents'][0]['method'] == 'manual'


def test_permissions_source_boundary_and_no_generic_mail_resolution(setup):
    app, client, ids, _ = setup
    change = make_change(setup)
    for who in ('otherops', 'fund', 'outsider'):
        login(client, who)
        assert client.get(f"/api/managers/{ids['a']}/position-changes").status_code == 403
        assert client.get(f"/api/position-changes/{change['id']}").status_code == 403
    login(client)
    url = f"/api/position-changes/{change['id']}"
    assert client.post(url + '/documents', json={'revision': change['revision'], 'document_id': change['after']['document_id']}).status_code == 422
    with app.state.factory() as db:
        task = db.scalar(select(ExceptionTask).where(ExceptionTask.dedup_key == f"position_change:{change['id']}"))
    assert client.post(f'/api/tasks/{task.id}/mail-disposition', json={'revision': task.revision, 'disposition': 'notification', 'reason': ''}).status_code == 422


def test_two_workers_and_two_operator_completions_are_idempotent(setup):
    app, client, _, _ = setup
    if app.state.engine.dialect.name != 'postgresql':
        pytest.fail('Concurrent acceptance requires PostgreSQL')
    change = make_change(setup); receipt(setup)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: run_position_change_checks(app.state.factory, app.state.settings), range(2)))
    change = detail(setup, change)
    assert len(change['documents']) == 1
    payload = {'revision': change['revision'], 'business_type': 'redemption', 'confirmation_date': '2026-10-26', 'create_matter': True, 'transaction': {'document_id': change['documents'][0]['document_id'], 'confirmed_shares':'20', 'confirmed_amount':'25'}}
    # Independent clients model two operators; stale revision loses rather than overwrites.
    from starlette.testclient import TestClient
    from conftest import ORIGIN
    with TestClient(app, headers={'origin': ORIGIN}) as second:
        login(second, 'colleague')
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda c: c.post(f"/api/position-changes/{change['id']}/complete", json=payload).status_code, [client, second]))
    assert sorted(results) == [200, 409]
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 1


def test_explicit_parser_rejects_ambiguous_and_partial_fields():
    book = Workbook(); sheet = book.active
    sheet.append(['产品代码','投资者名称','份额类别','确认日期','业务类型','确认份额'])
    sheet.append(['WATCH','甲','总','2026-10-26','赎回','20.123456'])
    buf = BytesIO(); book.save(buf)
    assert parse_confirmation('确认单.xlsx', buf.getvalue())[0]['units'] == '20.123456'
    sheet.append(['WATCH','甲','总','2026-10-26','赎回','20.123456'])
    buf = BytesIO(); book.save(buf)
    with pytest.raises(ValueError, match='duplicate_confirmation_rows'):
        parse_confirmation('确认单.xlsx', buf.getvalue())
    with pytest.raises(ValueError):
        parse_confirmation('扫描件.pdf', b'not a PDF')
    with pytest.raises(ValueError):
        parse_confirmation('确认单.txt', '投资者名称：甲\n确认份额：20'.encode())


def test_later_same_day_conflict_requires_review_and_does_not_overwrite_balance(setup):
    app, client, _, p = setup
    change = make_change(setup)
    receipt(setup)
    import_rows(setup, [row(p, day='2026-10-26', units=70)], 'conflicting-later-mail')
    run_position_change_checks(app.state.factory, app.state.settings)
    change = detail(setup, change)
    assert change['review_reason'] == 'conflicting_statement'
    assert change['documents'] == []  # A matching slip cannot resolve ambiguous source facts.
    url = f"/api/position-changes/{change['id']}"
    change = client.post(url + '/upload', data={'revision': change['revision']}, files={'file': ('确认依据.txt', b'checked evidence')}).json()
    payload = {'revision': change['revision'], 'business_type': 'redemption', 'confirmation_date': '2026-10-26', 'transaction': {'document_id':change['documents'][0]['document_id'], 'confirmed_shares':'20', 'confirmed_amount':'25'}}
    assert client.post(url + '/complete', json=payload).status_code == 200
    with app.state.factory() as db:
        conflict = db.scalar(select(ExceptionTask).where(ExceptionTask.dedup_key.startswith('investor_position_conflict:')))
        assert conflict.status == 'open'
        assert db.get(InvestorPositionSnapshot, change['after']['id']).units == Decimal(80)


def test_removed_matter_does_not_reappear_and_explicit_relink_is_allowed(setup):
    app, client, ids, p = setup
    change = make_change(setup)
    with app.state.factory.begin() as db:
        matter = BusinessMatter(manager_id=ids['a'], investor_id=change['investor_id'], product_id=p['id'], share_id=change['share_id'], business_type='redemption', confirmation_date='2026-10-26', confirmed_shares=20, created_by=ids['ops'], updated_by=ids['ops'])
        db.add(matter); db.flush(); mid, revision = matter.id, matter.revision
    run_position_change_checks(app.state.factory, app.state.settings)
    change = detail(setup, change)
    assert len(change['matters']) == 1
    url = f"/api/position-changes/{change['id']}"
    response = client.post(url + f'/matters/{mid}/remove', json={'revision': change['revision']})
    assert response.status_code == 200 and response.json()['matters'] == []
    run_position_change_checks(app.state.factory, app.state.settings)
    change = detail(setup, change)
    assert change['matters'] == []
    response = client.post(url + '/matters', json={'revision': change['revision'], 'matter_id': mid, 'matter_revision': revision})
    assert response.status_code == 200 and len(response.json()['matters']) == 1


def test_duplicate_baseline_requires_review_on_next_change(setup):
    app, client, ids, p = setup
    import_rows(setup, [row(p, day='2026-10-23', units=100)] * 2, 'ambiguous-baseline')
    import_rows(setup, [row(p, day='2026-10-26', units=80)], 'single-current-row')
    receipt(setup)
    run_position_change_checks(app.state.factory, app.state.settings)
    change = client.get(f"/api/managers/{ids['a']}/position-changes").json()['items'][0]
    assert change['review_reason'] == 'ambiguous_baseline' and not change['documents']
