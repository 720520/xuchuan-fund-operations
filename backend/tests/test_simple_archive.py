from sqlalchemy import select, func

from app.models import Document, DocumentMaterial, ParseJob, ExceptionTask, AuditEvent
from conftest import login, product


def save(client, manager, content=b'original file', **data):
    return client.post(f'/api/managers/{manager}/documents',
        data={'save_only': 'true', **data},
        files={'file': ('净值.csv', content, 'text/csv')})


def test_save_only_has_no_parse_or_classification_work(env):
    app, client, ids = env
    login(client)
    result = save(client, ids['a'], b'product_code,valuation_date,unit_nav\nF001,2026-10-14,1.0500')
    assert result.status_code == 201, result.text
    item = result.json()
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(ParseJob)) == 0
        assert db.scalar(select(func.count()).select_from(ExceptionTask)) == 0
        material = db.get(DocumentMaterial, item['id'])
        assert material.status == 'organized'
        assert db.get(Document, item['id']).uploader_id == ids['ops']
    listing = client.get(f"/api/managers/{ids['a']}/documents", params={'paginated': 'true'}).json()
    assert listing['total'] == 1
    assert listing['items'][0]['uploader_name']
    pending = client.get(f"/api/managers/{ids['a']}/documents", params={'paginated': 'true', 'status': 'work'}).json()
    assert pending['total'] == 0
    assert client.get(f"/api/documents/{item['id']}/download").status_code == 200


def test_repeated_upload_reuses_original_in_same_scope(env):
    app, client, ids = env
    login(client)
    first = save(client, ids['a']).json()
    second = save(client, ids['a']).json()
    assert not first['duplicate'] and second['duplicate']
    assert first['id'] == second['id']
    p = product(client, ids['a'])
    scoped = save(client, ids['a'], product_id=p['id'])
    assert scoped.status_code == 201, scoped.text
    assert scoped.json()['id'] != first['id']
    listed = client.get(f"/api/managers/{ids['a']}/documents", params={'paginated': 'true', 'product_id': p['id']}).json()
    assert listed['total'] == 1
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Document)) == 2
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == 'document.upload_reused')) == 1


def test_save_only_permissions_and_invalid_file(env):
    app, client, ids = env
    login(client)
    assert save(client, ids['a'], b'').status_code == 422
    assert save(client, ids['a'], product_id='missing').status_code in (403, 404)
    login(client, 'fund')
    assert save(client, ids['a']).status_code == 403
    login(client, 'outsider')
    assert save(client, ids['a']).status_code == 403
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Document)) == 0


def test_investor_upload_stays_sensitive_and_not_reused_as_general(env):
    _, client, ids = env
    login(client)
    investor = client.post(f"/api/managers/{ids['a']}/investors", json={
        'revision': 0, 'investor_type': 'individual', 'display_name': '测试投资者',
        'status': 'confirmed', 'source': 'manual', 'product_ids': [], 'notes': '',
    })
    assert investor.status_code == 201, investor.text
    private = save(client, ids['a'], investor_id=investor.json()['id']).json()
    general = save(client, ids['a']).json()
    assert general['id'] != private['id']
    assert save(client, ids['a'], investor_id=investor.json()['id']).json()['id'] == private['id']
