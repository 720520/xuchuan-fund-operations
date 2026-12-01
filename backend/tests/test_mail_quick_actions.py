from sqlalchemy import select

from app.mail_sync import ingest_message
from app.models import AuditEvent, MailAction, MailItem, ParseJob
from conftest import login
from test_mail_routing import mailbox, routed_message


def seed(env):
    app, client, ids = env
    login(client)
    with app.state.factory.begin() as db:
        box = mailbox(db, ids['a'])
        for uid, subject, name in [('1', '基金净值', '净值.csv'), ('2', '请核对业务资料', '通知.pdf')]:
            ingest_message(db, app.state.settings, box, '1', uid,
                           routed_message(subject=subject, first=name, second=None).as_bytes())
    base = f"/api/managers/{ids['a']}/mail-items"
    return base, client.get(base).json()


def test_archive_is_atomic_and_does_not_stop_parsing(env):
    app, client, ids = env
    base, mails = seed(env)
    requests = [{'item_id': m['id'], 'revision': m['revision']} for m in mails]
    with app.state.factory() as db:
        before = [(j.id, j.status, j.result) for j in db.scalars(select(ParseJob).order_by(ParseJob.id))]
    stale = [dict(item) for item in requests]
    stale[-1]['revision'] += 1
    assert client.post(base + '/archive', json={'items': stale}).status_code == 409
    assert all(m['status'] != 'completed' for m in client.get(base).json())
    login(client, 'fund')
    assert client.post(base + '/archive', json={'items': requests}).status_code == 403
    login(client)
    result = client.post(base + '/archive', json={'items': requests})
    assert result.status_code == 200, result.text
    assert len(client.get(base, params={'view': 'archived'}).json()) == 2
    assert client.get(base, params={'view': 'attention'}).json() == []
    with app.state.factory() as db:
        assert before == [(j.id, j.status, j.result) for j in db.scalars(select(ParseJob).order_by(ParseJob.id))]
        assert all(m.handling_mode != 'archive' for m in db.scalars(select(MailItem)))
        assert not list(db.scalars(select(MailAction).where(MailAction.status == 'open')))
        events = list(db.scalars(select(AuditEvent).where(AuditEvent.action == 'mail_item.archived')))
        assert len(events) == 2 and all(e.actor_id == ids['ops'] for e in events)
    # A filing action does not conceal an unresolved parsing failure.
    with app.state.factory.begin() as db:
        db.scalar(select(ParseJob).limit(1)).status = 'review'
    assert len(client.get(base, params={'view': 'attention'}).json()) == 1
    # Classification changes on filed mail must not silently unarchive it.
    mail = client.get(base, params={'view': 'archived'}).json()[0]
    response = client.put(f"/api/mail-items/{mail['id']}/classification", json={
        'revision': mail['revision'], 'category': 'other', 'handling_mode': 'receipt',
    })
    assert response.status_code == 200
    assert len(client.get(base, params={'view': 'archived'}).json()) == 2


def test_attachment_filing_and_category_need_no_written_reason(env):
    _, client, ids = env
    seed(env)
    url = f"/api/managers/{ids['a']}/mail-attachment-routes"
    route = client.get(url).json()['items'][0]
    changed = client.put(f"/api/mail-attachment-routes/{route['id']}/classification", json={
        'revision': route['revision'], 'category': 'ordinary_notice',
    })
    assert changed.status_code == 200, changed.text
    route = changed.json()
    result = client.post('/api/mail-attachment-routes/dismiss-batch', json={
        'items': [{'route_id': route['id'], 'route_revision': route['revision']}],
    })
    assert result.status_code == 200, result.text
    route = result.json()['items'][0]
    assert route['decisions'][-1]['reason'] == ''
    assert route['decisions'][-1]['actor_id'] == ids['ops']
    result = client.post(f"/api/mail-attachment-routes/{route['id']}/reopen", json={'revision': route['revision']})
    assert result.status_code == 200, result.text


def test_workbench_lists_followups_instead_of_every_attachment(env):
    _, client, ids = env
    base, mails = seed(env)
    workbench = f"/api/managers/{ids['a']}/operations-workbench"
    mail = mails[0]
    response = client.put(f"/api/mail-items/{mail['id']}/classification", json={
        'revision': mail['revision'], 'category': 'other',
        'handling_mode': 'task', 'suggested_action': '等待托管补发材料',
    })
    assert response.status_code == 200, response.text
    items = client.get(workbench).json()['groups']['pending_mail']
    assert any(item['title'] == '等待托管补发材料' and item['target_id'] == mail['id'] for item in items)
    current = client.get(base).json()
    result = client.post(base + '/archive', json={
        'items': [{'item_id': item['id'], 'revision': item['revision']} for item in current],
    })
    assert result.status_code == 200, result.text
    data = client.get(workbench).json()
    assert data['counts']['pending_mail'] == 0
    assert data['groups']['pending_mail'] == []
