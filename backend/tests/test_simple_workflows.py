import io
import zipfile
from datetime import date, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DatabaseError

from app.models import (BusinessMatter, Document, DocumentMaterial, MailItem, OperationWorkItem,
                        OpeningFolderExport, ParseJob, ProductOperationRuleVersion)
from app.operation_rules import refresh_reminder_items
from conftest import login, product
from test_business_matters import setup_business
from test_operation_rules import rule_payload
from test_simple_archive import save


def folder_create(client, ids, owned, **extra):
    response = client.post(f"/api/managers/{ids['a']}/opening-folders", json={"product_id": owned["id"], **extra})
    assert response.status_code == 201, response.text
    return response.json()


def folder_get(client, ids, folder_id):
    return next(item for item in client.get(f"/api/managers/{ids['a']}/opening-folders").json() if item["id"] == folder_id)


def test_opening_folder_uses_unclassified_originals_and_preserves_exports(env):
    app, client, ids = env
    login(client)
    owned = product(client, ids['a'])
    original = save(client, ids['a'], b'archive original').json()
    folder = folder_create(client, ids, owned, document_ids=[original['id']], notes='印鉴待补')
    assert folder['documents'][0]['id'] == original['id']
    upload = client.post(f"/api/opening-folders/{folder['id']}/upload", files={'file': ('../../开户.txt', b'opening original')})
    assert upload.status_code == 201, upload.text
    duplicate = client.post(f"/api/opening-folders/{folder['id']}/upload", files={'file': ('copy.txt', b'opening original')})
    assert duplicate.json()['duplicate'] and duplicate.json()['id'] == upload.json()['id']
    folder = folder_get(client, ids, folder['id'])
    assert len(folder['documents']) == 2
    response = client.post(f"/api/opening-folders/{folder['id']}/exports", json={'revision': folder['revision']})
    assert response.status_code == 201, response.text
    package = response.json()
    frozen = client.get('/api' + package['download_url'])
    assert frozen.status_code == 200
    with zipfile.ZipFile(io.BytesIO(frozen.content)) as archive:
        assert len(archive.namelist()) == 3
        assert all('..' not in name and not name.startswith('/') for name in archive.namelist())
        assert b'archive original' in [archive.read(name) for name in archive.namelist()]
    update = {'revision': folder['revision'], 'title': '补件中', 'notes': '尚缺印鉴', 'document_ids': []}
    assert client.put(f"/api/opening-folders/{folder['id']}", json=update).status_code == 200
    assert client.put(f"/api/opening-folders/{folder['id']}", json=update).status_code == 409
    assert client.get('/api' + package['download_url']).content == frozen.content
    empty = folder_get(client, ids, folder['id'])
    assert client.post(f"/api/opening-folders/{folder['id']}/exports", json={'revision': empty['revision']}).status_code == 422
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(ParseJob)) == 0
        assert db.scalar(select(func.count()).select_from(OpeningFolderExport)) == 1
    with pytest.raises(DatabaseError), app.state.engine.begin() as connection:
        connection.execute(text("UPDATE opening_folder_exports SET filename='changed'"))


def test_opening_folder_permissions_and_frozen_file_recheck(env):
    app, client, ids = env
    login(client)
    owned = product(client, ids['a'])
    doc = save(client, ids['a'], b'protected original').json()
    folder = folder_create(client, ids, owned, document_ids=[doc['id']])
    exported = client.post(f"/api/opening-folders/{folder['id']}/exports", json={'revision': folder['revision']}).json()
    login(client, 'colleague')
    assert client.post(f"/api/opening-folders/{folder['id']}/exports", json={'revision': folder['revision']}).status_code == 403
    assert client.get('/api' + exported['download_url']).status_code == 403
    login(client, 'otherops')
    assert client.post(f"/api/managers/{ids['b']}/opening-folders", json={'product_id': owned['id']}).status_code in (403,422)
    other_product = product(client, ids['b'], 'OTHER')
    assert client.post(f"/api/managers/{ids['b']}/opening-folders", json={'product_id': other_product['id'], 'document_ids': [doc['id']]}).status_code == 403
    assert client.post(f"/api/opening-folders/{folder['id']}/upload", files={'file': ('x', b'x')}).status_code == 403
    login(client)
    with app.state.factory() as db:
        record = db.get(Document, doc['id'])
        path = app.state.settings.storage / record.storage_key
    path.chmod(0o640); path.write_bytes(b'tampered')
    assert client.post(f"/api/opening-folders/{folder['id']}/exports", json={'revision': folder['revision']}).status_code == 503


def test_business_work_status_is_independent_and_simple_upload_is_linked(env):
    app, client, ids = env
    login(client)
    owned, investor = setup_business(client, ids)
    payload = {'product_id': owned['id'], 'investor_id': investor['id'], 'business_type': 'redemption'}
    created = client.post(f"/api/managers/{ids['a']}/business-matters", json=payload).json()
    url = f"/api/business-matters/{created['id']}"
    upload = client.post(url + '/upload', files={'file': ('确认材料.pdf', b'confirmation original')})
    assert upload.status_code == 201, upload.text
    assert client.post(url + '/upload', files={'file': ('确认材料.pdf', b'confirmation original')}).json()['duplicate']
    detail = client.get(url).json()
    assert len(detail['documents']) == 1 and detail['work_status'] == 'pending'
    with app.state.factory() as db:
        assert db.get(DocumentMaterial, upload.json()['id']).sensitivity == 'investor_sensitive'
        assert db.scalar(select(func.count()).select_from(ParseJob)) == 0
    result = client.put(url + '/work-status', json={'revision': detail['revision'], 'work_status': 'completed'})
    assert result.status_code == 200, result.text
    finished = result.json()
    assert finished['status'] == 'draft' and finished['confirmation_date'] is None and finished['work_status'] == 'completed'
    assert client.post(url + '/upload', files={'file': ('blocked.pdf', b'new')}).status_code == 409
    assert client.put(url + '/work-status', json={'revision': detail['revision'], 'work_status': 'pending'}).status_code == 409
    resumed = client.put(url + '/work-status', json={'revision': finished['revision'], 'work_status': 'pending'}).json()
    note = client.put(url, json={**payload, 'revision': resumed['revision'], 'notes': '下周跟进', 'confirmed_amount': '100'})
    assert note.status_code == 200, note.text
    correction = {**payload, 'revision': note.json()['revision'], 'confirmed_amount': '120'}
    assert client.put(url, json=correction).status_code == 422
    correction['reason'] = '托管更正确认金额'
    assert client.put(url, json=correction).status_code == 200
    login(client, 'otherops')
    assert client.put(url + '/work-status', json={'revision': 1, 'work_status': 'cancelled'}).status_code == 403


def test_attachment_source_mail_links_automatically(env):
    app, client, ids = env
    login(client)
    owned, investor = setup_business(client, ids)
    root = save(client, ids['a'], b'mail root').json()
    with app.state.factory.begin() as db:
        mail = MailItem(manager_id=ids['a'], document_id=root['id'], category='ordinary_notice', title='开户及赎回', sender='test@example.invalid', handling_mode='archive', priority='normal', classification_source='manual', confidence=1, status='completed')
        db.add(mail); db.flush(); mail_id = mail.id
        attachment = Document(manager_id=ids['a'], parent_id=root['id'], filename='confirmation.pdf', sha256='a'*64, storage_key='unused', size=1, media_type='application/pdf', source='mail')
        db.add(attachment); db.flush(); document_id = attachment.id
    response = client.post(f"/api/managers/{ids['a']}/business-matters", json={'product_id': owned['id'], 'investor_id': investor['id'], 'business_type': 'redemption', 'source_document_id': document_id})
    assert response.status_code == 200, response.text
    assert response.json()['mails'][0]['mail_item_id'] == mail_id


def test_reminders_save_same_day_preserve_completion_and_waiting(env, monkeypatch):
    import app.operation_rules as rules
    monkeypatch.setattr(rules, 'local_today', lambda: date(2026, 10, 21))
    app, client, ids = env
    login(client)
    owned = product(client, ids['a'])
    url = f"/api/products/{owned['id']}/reminder-settings"
    payload = {'base_version_id': None, 'disclosure_months': [10,11,12], 'disclosure_day': 21, 'term_end': '2026-12-31'}
    first = client.put(url, json=payload)
    assert first.status_code == 200, first.text
    with app.state.factory() as db:
        items = list(db.scalars(select(OperationWorkItem).order_by(OperationWorkItem.business_date)))
        today_item, future_item = items[0], items[1]
        today_id, future_id = today_item.id, future_item.id
    assert client.put(f'/api/operation-work-items/{today_id}', json={'revision': 1, 'status': 'completed'}).status_code == 200
    assert client.put(f'/api/operation-work-items/{future_id}', json={'revision': 1, 'status': 'waiting', 'waiting_on': 'custodian'}).status_code == 200
    payload['base_version_id'] = first.json()['id']
    second = client.put(url, json=payload)
    assert second.status_code == 200, second.text
    assert second.json()['version_no'] == 2
    assert client.put(url, json=payload).status_code == 409
    assert refresh_reminder_items(app.state.factory) == 0
    with app.state.factory() as db:
        records = list(db.scalars(select(OperationWorkItem)))
        assert sum(item.business_date == '2026-10-21' for item in records) == 1
        assert any(item.rule_version_id == second.json()['id'] and item.status == 'waiting' for item in records)
        assert db.get(OperationWorkItem, today_id).status == 'completed'
    disabled = client.put(url, json={'base_version_id': second.json()['id'], 'disclosure_months': [], 'disclosure_day': None})
    assert disabled.status_code == 200, disabled.text
    assert refresh_reminder_items(app.state.factory) == 0
    with app.state.factory() as db:
        assert not db.scalar(select(OperationWorkItem.id).where(OperationWorkItem.status.in_(['open','waiting'])))
    login(client, 'colleague')
    assert client.put(url, json={'base_version_id': disabled.json()['id']}).status_code == 403


def test_reminder_save_retires_future_opening_rules_and_rolls_forward(env, monkeypatch):
    import app.operation_rules as rules
    monkeypatch.setattr(rules, 'local_today', lambda: date(2026, 10, 21))
    app, client, ids = env
    login(client)
    owned = product(client, ids['a'])
    legacy = client.post(f"/api/products/{owned['id']}/operation-rules", json=rule_payload()).json()
    saved = client.put(f"/api/products/{owned['id']}/reminder-settings", json={'base_version_id': legacy['id'], 'disclosure_months': [10,11,12,3], 'disclosure_day': 25})
    assert saved.status_code == 200, saved.text
    client.post(f"/api/products/{owned['id']}/operation-rules/refresh")
    with app.state.factory() as db:
        assert not db.scalar(select(OperationWorkItem.id).where(OperationWorkItem.business_date >= '2026-10-21', OperationWorkItem.kind.in_(['redemption_open','subscription_open','redemption_payment_due']), OperationWorkItem.status.in_(['open','waiting'])))
        active = db.get(ProductOperationRuleVersion, saved.json()['id'])
        assert active.custodian_name == legacy['custodian_name']
    monkeypatch.setattr(rules, 'local_today', lambda: date(2027, 1, 21))
    assert refresh_reminder_items(app.state.factory) > 0
    with app.state.factory() as db:
        assert db.scalar(select(OperationWorkItem.id).where(OperationWorkItem.business_date == '2027-03-25'))


def test_work_completion_still_requires_explanation_for_conflicts(env):
    _, client, ids = env
    login(client)
    owned, investor = setup_business(client, ids)
    payload = {'product_id': owned['id'], 'investor_id': investor['id'], 'business_type': 'redemption', 'requested_amount': '100', 'confirmed_amount': '90'}
    created = client.post(f"/api/managers/{ids['a']}/business-matters", json=payload).json()
    url = f"/api/business-matters/{created['id']}"
    assert client.put(url + '/work-status', json={'revision': created['revision'], 'work_status': 'completed'}).status_code == 422
    updated = client.put(url, json={**payload, 'revision': created['revision'], 'exception_explanation': '差额为费用，以托管单为准'})
    assert updated.status_code == 200, updated.text
    assert client.put(url + '/work-status', json={'revision': updated.json()['revision'], 'work_status': 'completed'}).status_code == 200


def test_opening_download_rechecks_sensitive_files_removed_from_current_folder(env):
    app, client, ids = env
    login(client)
    owned, investor = setup_business(client, ids)
    doc = save(client, ids['a'], b'private original', investor_id=investor['id']).json()
    folder = folder_create(client, ids, owned, document_ids=[doc['id']])
    exported = client.post(f"/api/opening-folders/{folder['id']}/exports", json={'revision': folder['revision']}).json()
    assert client.put(f"/api/opening-folders/{folder['id']}", json={'revision': folder['revision'], 'title': '已移出文件', 'notes': '', 'document_ids': []}).status_code == 200
    # Use a read-only role with archive access but no investor access.
    from app.models import Membership
    with app.state.factory.begin() as db:
        membership = db.scalar(select(Membership).where(Membership.user_id == ids['fund'], Membership.manager_id == ids['a']))
        membership.roles = ["manager_head"]
    login(client, 'fund')
    assert client.get('/api' + exported['download_url']).status_code == 403
    response = client.get(f"/api/managers/{ids['a']}/opening-folders")
    assert response.status_code == 200, response.text
    assert response.json()[0]['exports'] == []
