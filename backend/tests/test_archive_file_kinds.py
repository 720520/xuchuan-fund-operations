from sqlalchemy import select

from app.models import DocumentMaterial, DocumentMaterialProduct, Membership
from app.services import archive
from conftest import login, product


def test_archive_partition_has_correct_pages_filters_and_preserves_members(env):
    app, client, ids = env
    login(client)
    first = product(client, ids['a'], 'PKG1')
    second = product(client, ids['a'], 'PKG2')
    file_ids, archive_ids = set(), set()
    with app.state.factory.begin() as db:
        for name, target, category, source, sensitivity in [
            ('组合净值.ZIP', first['id'], 'nav_valuation', 'system_parse', 'standard'),
            ('合同.7z', first['id'], 'contract', 'manual', 'investor_sensitive'),
            ('历史.tar.gz', first['id'], 'other', 'manual', 'standard'),
            ('已解压合同.pdf', first['id'], 'contract', 'manual', 'standard'),
            ('产品说明.docx', second['id'], 'other', 'manual', 'standard'),
        ]:
            doc = archive(db, app.state.settings, ids['a'], name, name.encode(), 'upload')
            db.add(DocumentMaterial(document_id=doc.id, manager_id=ids['a'], category=category,
                                    organization_source=source, sensitivity=sensitivity, status='organized'))
            db.flush()
            db.add(DocumentMaterialProduct(document_id=doc.id, manager_id=ids['a'], product_id=target))
            (file_ids if name.endswith(('.pdf', '.docx')) else archive_ids).add(doc.id)

    path = f"/api/managers/{ids['a']}/documents"
    files = client.get(path, params={'paginated': 'true', 'file_kind': 'files'}).json()
    assert files['total'] == files['counts']['all'] == 2
    assert {doc['id'] for doc in files['items']} == file_ids
    assert {doc['filename'] for doc in files['items']} == {'已解压合同.pdf', '产品说明.docx'}
    pages = [client.get(path, params={'paginated': 'true', 'file_kind': 'archives', 'limit': 1, 'offset': offset}).json()
             for offset in range(3)]
    assert all(page['total'] == page['counts']['all'] == 3 for page in pages)
    assert {doc['id'] for page in pages for doc in page['items']} == archive_ids
    assert all(doc['product_ids'] == [first['id']] for page in pages for doc in page['items'])
    found = client.get(path, params={'paginated': 'true', 'file_kind': 'archives', 'q': '组合净值', 'product_id': first['id']}).json()
    assert found['total'] == 1 and found['items'][0]['filename'] == '组合净值.ZIP'
    assert client.get(path, params={'paginated': 'true', 'file_kind': 'archives', 'product_id': second['id']}).json()['total'] == 0
    assert client.get(path, params={'paginated': 'true', 'file_kind': 'files', 'product_id': first['id']}).json()['total'] == 1
    assert client.get(path, params={'paginated': 'true', 'file_kind': 'invalid'}).status_code == 422
    # Legacy callers, including the mail follow-up panel, keep the all-files view.
    assert client.get(path, params={'paginated': 'true'}).json()['total'] == 4

    with app.state.factory.begin() as db:
        member = db.scalar(select(Membership).where(Membership.user_id == ids['fund'], Membership.manager_id == ids['a']))
        member.roles = ['manager_head']
    login(client, 'fund')
    visible = client.get(path, params={'paginated': 'true', 'file_kind': 'archives'}).json()
    # Raw packages can contain mixed investors even when their filename says NAV.
    assert visible['total'] == visible['counts']['all'] == 0
    assert visible['items'] == []
    assert client.get(f"/api/managers/{ids['b']}/documents", params={'paginated': 'true', 'file_kind': 'archives'}).status_code == 403
