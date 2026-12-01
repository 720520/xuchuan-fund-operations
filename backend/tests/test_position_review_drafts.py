"""Review drafts never alter holdings, and remain revision/permission protected."""
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from app.models import AuditEvent, ExceptionTask, InvestorPositionSnapshot, InvestorShareEvent
from conftest import login, ORIGIN
from test_position_changes import setup, make_change, receipt, detail
from test_missing_positions import missing, check


def test_draft_persists_without_evidence_and_stale_writes_conflict(setup):
    app, client, _, _ = setup
    change = make_change(setup)
    url = f"/api/position-changes/{change['id']}"
    data = {'revision': change['revision'], 'notes': '已联系托管，待回函', 'business_type': 'redemption'}
    with app.state.factory() as db:
        count = db.scalar(select(func.count()).select_from(InvestorPositionSnapshot))
    saved = client.post(url + '/draft', json=data)
    assert saved.status_code == 200, saved.text
    assert saved.json()['status'] == change['status']
    assert saved.json()['confirmation_date'] is None
    assert client.get(url).json()['notes'] == data['notes']
    assert client.post(url + '/draft', json=data).status_code == 409
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(InvestorPositionSnapshot)) == count
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0
        assert db.scalar(select(AuditEvent.id).where(AuditEvent.action == 'position_change.draft_saved'))
        assert db.scalar(select(ExceptionTask).where(ExceptionTask.dedup_key == f"position_change:{change['id']}")).status != 'resolved'


def test_manual_receipt_is_recognized_on_link_and_upload(setup):
    _, client, _, p = setup
    change = make_change(setup)
    doc = receipt(setup)
    url = f"/api/position-changes/{change['id']}"
    linked = client.post(url + '/documents', json={'revision': change['revision'], 'document_id': doc})
    assert linked.status_code == 200, linked.text
    assert linked.json()['documents'][0]['recognized'][0]['business_type'] == 'redemption'
    body = f"产品代码：{p['code']}\n投资者名称：持仓投资者\n份额类别：总\n确认日期：2026-10-26\n业务类型：赎回\n确认份额：20\n业务编号：QA-2\n".encode()
    uploaded = client.post(url + '/upload', data={'revision': linked.json()['revision']}, files={'file': ('新确认单.txt', body)})
    assert uploaded.status_code == 200, uploaded.text
    assert len(uploaded.json()['documents']) == 2
    assert all(d['recognized'][0]['confirmation_date'] == '2026-10-26' for d in uploaded.json()['documents'])


def test_missing_non_transaction_needs_reason_evidence_but_notes_optional(setup):
    app, client, ids, _ = setup
    missing(setup); change = check(setup)[0]
    url = f"/api/position-changes/{change['id']}"
    payload = {'revision': change['revision'], 'missing_reason': 'omitted', 'notes': '托管已确认表格漏列，详见回函。'}
    draft = client.post(url + '/draft', json=payload)
    assert draft.status_code == 200, draft.text
    payload['revision'] = draft.json()['revision']
    assert client.post(url + '/complete', json=payload).status_code == 422  # Evidence still required.
    upload = client.post(url + '/upload', data={'revision':payload['revision']}, files={'file':('托管说明.txt', b'synthetic written clarification')})
    assert upload.status_code == 200, upload.text
    payload['revision'] = upload.json()['revision']
    assert client.post(url + '/complete', json=payload | {'missing_reason':None}).status_code == 422
    assert client.post(url + '/complete', json=payload | {'confirmation_date':'2026-10-26'}).status_code == 422
    assert client.post(url + '/complete', json=payload | {'create_matter':True}).status_code == 422
    saved = client.post(url + '/complete', json=payload | {'notes':''})
    assert saved.status_code == 200, saved.text
    assert saved.json()['business_type'] is None and saved.json()['confirmation_date'] is None
    assert saved.json()['missing_reason'] == 'omitted' and saved.json()['notes'] == ''
    assert client.get(f"/api/managers/{ids['a']}/position-changes?status=pending").json()['total'] == 0
    assert client.post(url + '/draft', json=payload | {'revision': saved.json()['revision']}).status_code == 409
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(InvestorPositionSnapshot)) == 4
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0


def test_draft_permissions_and_invalid_reason(setup):
    _, client, _, _ = setup
    change = make_change(setup); url = f"/api/position-changes/{change['id']}/draft"
    data = {'revision':change['revision'], 'notes':'跟进中'}
    assert client.post(url, json=data | {'missing_reason':'omitted'}).status_code == 422
    assert client.post(url, json=data | {'business_type':'invented'}).status_code == 422
    for account in ('fund', 'otherops', 'outsider'):
        login(client, account)
        assert client.post(url, json=data).status_code == 403


def test_two_operators_cannot_save_same_version(setup):
    app, client, _, _ = setup
    assert app.state.engine.dialect.name == 'postgresql'
    change = make_change(setup); url = f"/api/position-changes/{change['id']}/draft"
    with TestClient(app, headers={'origin':ORIGIN}) as colleague:
        login(colleague, 'colleague')
        with ThreadPoolExecutor(2) as pool:
            codes = list(pool.map(lambda c: c.post(url, json={'revision':change['revision'], 'notes':'核对中'}).status_code, [client,colleague]))
    assert sorted(codes) == [200, 409]


def test_missing_default_date_and_linked_matter_use_exact_confirmation_document(setup):
    from app.models import BusinessMatter, BusinessMatterDocument
    app,client,ids,p=setup
    missing(setup);change=check(setup)[0]
    url=f"/api/position-changes/{change['id']}"
    confirmation=receipt(setup,units='100',day=change['before']['date'],tag='exact-confirmation')
    application=receipt(setup,units='100',tag='application-only')
    unlinked=receipt(setup,units='100',tag='same-investor-unlinked')
    with app.state.factory.begin() as db:
        matter=BusinessMatter(manager_id=ids['a'],investor_id=change['investor_id'],product_id=p['id'],
            share_id=change['share_id'],business_type='redemption',confirmation_date=change['before']['date'],
            confirmed_shares=100,created_by=ids['ops'],updated_by=ids['ops'])
        db.add(matter);db.flush();mid= matter.id;revision=matter.revision
        for doc,role in [(confirmation,'confirmation'),(application,'application')]:
            db.add(BusinessMatterDocument(manager_id=ids['a'],business_matter_id=mid,document_id=doc,evidence_role=role,created_by=ids['ops']))
    linked=client.post(url+'/matters',json={'revision':change['revision'],'matter_id':mid,'matter_revision':revision})
    assert linked.status_code==200,linked.text
    body=linked.json()
    assert [d['document_id'] for d in body['documents']]==[confirmation]
    assert body['documents'][0]['method']=='business_matter'
    assert application not in [d['document_id'] for d in body['documents']]
    assert unlinked not in [d['document_id'] for d in body['documents']]
    payload={'revision':body['revision'],'business_type':'redemption','missing_reason':'redeemed',
             'confirmation_date':change['before']['date'],'matter_revisions':{m['id']:m['revision'] for m in body['matters']}}
    for bad_day in ['2026-10-22','2026-10-27']:
        assert client.post(url+'/complete',json=payload|{'confirmation_date':bad_day}).status_code==422
    payload['transaction']={'document_id':confirmation,'confirmed_shares':'100','confirmed_amount':'125'}
    completed=client.post(url+'/complete',json=payload)
    assert completed.status_code==200,completed.text
    assert completed.json()['notes']=='' and completed.json()['confirmation_date']==change['before']['date']
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent))==0
        assert db.scalar(select(func.count()).select_from(InvestorPositionSnapshot))==4
        assert db.get(BusinessMatter,mid).work_status=='pending'


def test_balance_change_still_rejects_baseline_date(setup):
    _,client,_,_=setup
    change=make_change(setup);doc=receipt(setup);url=f"/api/position-changes/{change['id']}"
    change=client.post(url+'/documents',json={'revision':change['revision'],'document_id':doc}).json()
    response=client.post(url+'/complete',json={'revision':change['revision'],'business_type':'redemption','confirmation_date':change['before']['date']})
    assert response.status_code==422
