from decimal import Decimal
from sqlalchemy import select, func
from app.models import (BusinessMatter, BusinessMatterDocument, InvestorShareEvent,
    InvestorPositionSnapshot, MailAttachmentRoute, PositionChange)
from app.position_changes import parse_confirmation
from test_position_changes import setup, make_change, receipt, detail
from test_missing_positions import missing, check


def link(setup, change, **kwargs):
    doc = receipt(setup, **kwargs)
    response = setup[1].post(f"/api/position-changes/{change['id']}/documents",
                            json={'revision':change['revision'], 'document_id':doc})
    assert response.status_code == 200, response.text
    return response.json(), doc


def payload(change, doc, **facts):
    return {'revision':change['revision'], 'business_type':'redemption',
        'confirmation_date':'2026-10-24', 'missing_reason':'redeemed' if change['change_kind']=='missing' else None,
        'transaction':{'document_id':doc, 'confirmed_shares':'20', 'confirmed_amount':'123.456789', **facts},
        'matter_revisions':{m['id']:m['revision'] for m in change['matters']}}


def test_register_confirmation_date_and_values_and_sync_mail_without_balance_write(setup):
    app, client, ids, p = setup
    change = make_change(setup)
    body=f"产品代码：{p['code']}\n投资者名称：持仓投资者\n份额类别：总\n确认日期：2026-10-24\n业务类型：赎回\n确认份额：20\n确认金额：123.456789\n业务编号：REDEEM-001\n".encode()
    change, doc = link(setup, change, content=body)
    assert change['documents'][0]['recognized'][0]['amount']=='123.456789'
    data=payload(change, doc, business_ref='REDEEM-001')
    with app.state.factory() as db:
        balances=[(r.id,r.units) for r in db.scalars(select(InvestorPositionSnapshot))]
    response=client.post(f"/api/position-changes/{change['id']}/complete",json=data)
    assert response.status_code==200,response.text
    saved=response.json();assert saved['status']=='completed' and len(saved['matters'])==1
    with app.state.factory() as db:
        matter=db.scalar(select(BusinessMatter))
        assert matter.confirmation_date=='2026-10-24'
        assert matter.confirmed_shares==Decimal('20') and matter.confirmed_amount==Decimal('123.456789')
        assert matter.external_business_ref=='REDEEM-001'
        assert db.scalar(select(BusinessMatterDocument)).document_id==doc
        route=db.scalar(select(MailAttachmentRoute).where(MailAttachmentRoute.document_id==doc))
        assert route.status=='confirmed' and route.confirmed_business_matter_id==matter.id
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent))==0
        assert [(r.id,r.units) for r in db.scalars(select(InvestorPositionSnapshot))]==balances
    assert client.post(f"/api/position-changes/{change['id']}/complete",json=data).status_code==409


def test_draft_preserves_values_but_does_not_create_trade_and_requires_complete_facts(setup):
    app,client,_,_=setup;change=make_change(setup);change,doc=link(setup,change,day='2026-10-24')
    data=payload(change,doc);url=f"/api/position-changes/{change['id']}"
    draft=client.post(url+'/draft',json=data)
    assert draft.status_code==200,draft.text
    change=draft.json();assert change['transaction_details']['confirmed_amount']=='123.456789'
    with app.state.factory() as db:assert db.scalar(select(func.count()).select_from(BusinessMatter))==0
    data['revision']=change['revision']
    for trade in [None,{'document_id':doc,'confirmed_shares':'20'}, {'document_id':doc,'confirmed_shares':'0','confirmed_amount':'1'}, {'document_id':doc,'confirmed_shares':'20','confirmed_amount':'-1'}]:
        assert client.post(url+'/complete',json=data|{'transaction':trade}).status_code==422
    assert client.post(url+'/complete',json=data|{'transaction':data['transaction']|{'confirmed_amount':'0'}}).status_code==200


def test_known_confirmation_values_and_identity_cannot_be_overridden(setup):
    _,client,_,_=setup;change=make_change(setup);change,doc=link(setup,change,day='2026-10-24')
    url=f"/api/position-changes/{change['id']}/complete";data=payload(change,doc)
    assert client.post(url,json=data|{'transaction':data['transaction']|{'confirmed_shares':'21'}}).status_code==422
    assert client.post(url,json=data|{'confirmation_date':'2026-10-25'}).status_code==422
    assert client.post(url,json=data|{'transaction':data['transaction']|{'document_id':change['after']['document_id']}}).status_code==422


def test_missing_investor_trade_uses_confirmation_shares_not_last_balance(setup):
    app,client,_,_=setup;missing(setup);change=check(setup)[0]
    change,doc=link(setup,change,units='73.123456',day='2026-10-24')
    response=client.post(f"/api/position-changes/{change['id']}/complete",json=payload(change,doc,confirmed_shares='73.123456'))
    assert response.status_code==200,response.text
    with app.state.factory() as db:
        assert db.scalar(select(BusinessMatter)).confirmed_shares==Decimal('73.123456')
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent))==0
        assert db.get(InvestorPositionSnapshot,change['before']['id']).units==100
        assert db.get(PositionChange,change['id']).after_snapshot_id is None


def test_same_confirmation_reuses_existing_completed_case_and_preserves_other_work(setup):
    app,client,ids,p=setup;change=make_change(setup);change,doc=link(setup,change,day='2026-10-24')
    with app.state.factory.begin() as db:
        matter=BusinessMatter(manager_id=ids['a'],product_id=p['id'],investor_id=change['investor_id'],share_id=change['share_id'],
            business_type='redemption',status='confirmed',work_status='pending',confirmed_shares=20,
            confirmation_date='2026-10-24',created_by=ids['ops'],updated_by=ids['ops'])
        db.add(matter);db.flush();mid=matter.id
        db.add(BusinessMatterDocument(manager_id=ids['a'],business_matter_id=mid,document_id=doc,evidence_role='confirmation',created_by=ids['ops']))
    response=client.post(f"/api/position-changes/{change['id']}/complete",json=payload(change,doc))
    assert response.status_code==200,response.text
    assert response.json()['matters'][0]['id']==mid
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter))==1
        assert db.get(BusinessMatter,mid).work_status=='pending'
        assert db.get(BusinessMatter,mid).confirmed_amount==Decimal('123.456789')


def test_parser_preserves_zero_confirmation_amount():
    raw='产品代码,投资者名称,份额类别,确认日期,业务类型,确认份额,确认金额\nP,甲,总,2026-10-24,赎回,12.123456,0\n'.encode()
    record=parse_confirmation('确认单.csv',raw)[0]
    assert record['amount']=='0' and record['units']=='12.123456'


def test_mail_relation_conflict_rolls_back_review_and_new_trade(setup):
    from app.mail_routing import ensure_attachment_routes
    from app.models import Document, MailItem
    app,client,ids,p=setup; change=make_change(setup); change,doc=link(setup,change,day='2026-10-24')
    with app.state.factory.begin() as db:
        other=BusinessMatter(manager_id=ids['a'],product_id=p['id'],investor_id=change['investor_id'],share_id=change['share_id'],
            business_type='purchase',created_by=ids['ops'],updated_by=ids['ops'])
        db.add(other);db.flush();other_id=other.id
        mail=db.scalar(select(MailItem).where(MailItem.document_id==db.get(Document,doc).parent_id))
        ensure_attachment_routes(db,mail)
        route=db.scalar(select(MailAttachmentRoute).where(MailAttachmentRoute.document_id==doc))
        route.status='confirmed';route.confirmed_business_matter_id=other_id
    response=client.post(f"/api/position-changes/{change['id']}/complete",json=payload(change,doc))
    assert response.status_code==409,response.text
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter))==1
        assert db.get(PositionChange,change['id']).status!='completed'
        route=db.scalar(select(MailAttachmentRoute).where(MailAttachmentRoute.document_id==doc))
        assert route.confirmed_business_matter_id==other_id
