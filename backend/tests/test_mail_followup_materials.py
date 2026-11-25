from sqlalchemy import select

from app.models import DocumentMaterial, MailItem
from app.services import archive
from conftest import login


def test_followup_lists_shared_zip_members_without_unrelated_or_sensitive_leaks(env):
    app, client, ids = env
    login(client)
    with app.state.factory.begin() as db:
        mails, containers = [], []
        for number in range(2):
            original = archive(db, app.state.settings, ids['a'], f'mail-{number}.eml',
                               f'Subject: documents {number}\n\nbody'.encode(), 'email')
            mail = MailItem(manager_id=ids['a'], document_id=original.id, category='contract_seal',
                            title='合同回执', handling_mode='task', priority='normal', classification_source='rule')
            db.add(mail)
            container = archive(db, app.state.settings, ids['a'], 'contracts.zip', b'shared-zip',
                                'email', parent_id=original.id)
            mails.append(mail)
            containers.append(container)
        db.flush()
        member = archive(db, app.state.settings, ids['a'], '个人补充协议.pdf', b'private-pdf',
                         'mail_attachment', parent_id=mails[0].document_id,
                         metadata={'zip_sha256': containers[0].sha256})
        db.add(DocumentMaterial(document_id=member.id, manager_id=ids['a'], category='contract',
                                sensitivity='investor_sensitive', status='organized'))
        unrelated = archive(db, app.state.settings, ids['a'], 'unrelated.pdf', b'unrelated', 'upload')
        foreign = archive(db, app.state.settings, ids['b'], 'other.eml', b'Subject: other\n\nbody', 'email')
        foreign_mail = MailItem(manager_id=ids['b'], document_id=foreign.id, category='contract_seal',
                               title='另一牌照', handling_mode='task', priority='normal', classification_source='rule')
        db.add(foreign_mail)
        db.flush()
        mail_id, first_mail_id, foreign_mail_id = mails[1].id, mails[0].id, foreign_mail.id
        member_id, container_id, unrelated_id = member.id, containers[1].id, unrelated.id

    path = f"/api/managers/{ids['a']}/documents"
    for target in (mail_id, first_mail_id):
        response = client.get(path, params={'paginated': 'true', 'mail_item_id': target, 'limit': 1})
        assert response.status_code == 200, response.text
        assert response.json()['total'] == 2
        pages = [client.get(path, params={'paginated': 'true', 'mail_item_id': target, 'limit': 1, 'offset': offset}).json()
                 for offset in range(2)]
        document_ids = {doc['id'] for page in pages for doc in page['items']}
        assert member_id in document_ids
        assert unrelated_id not in document_ids
    assert client.get(path, params={'paginated': 'true', 'mail_item_id': foreign_mail_id}).status_code == 404
    assert client.get(path, params={'paginated': 'true', 'mail_item_id': 'missing'}).status_code == 404

    # Raw containers and private members both require investor access.
    from app.models import Membership
    with app.state.factory.begin() as db:
        member = db.scalar(select(Membership).where(Membership.user_id == ids['fund'], Membership.manager_id == ids['a']))
        member.roles = ['manager_head']
    login(client, 'fund')
    response = client.get(path, params={'paginated': 'true', 'mail_item_id': mail_id})
    assert response.status_code == 200, response.text
    assert response.json()['total'] == 0
    assert response.json()['items'] == []
