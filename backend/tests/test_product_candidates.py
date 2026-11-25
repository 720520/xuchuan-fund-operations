import pytest
from sqlalchemy import select, func

from app.models import (Document, DocumentMaterial, DocumentMaterialProduct, MailItem, MailItemProduct,
                        ParseJob, Product, ValuationImport, ValuationSnapshot, EffectiveNav)
from app.services import archive
from app.valuations import run_valuation_imports
from conftest import login, product
from test_valuations import workbook


def incoming(env, code='NEW01', name='待建档测试产品', day='2026-11-05', suffix='one', manager=None):
    app, _, ids = env
    manager = manager or ids['a']
    with app.state.factory.begin() as db:
        parent = archive(db, app.state.settings, manager, suffix+'.eml',
            f'From: custody@example.invalid\nSubject: {code} {suffix}\n\nvaluation'.encode(), 'email')
        mail = MailItem(manager_id=manager, document_id=parent.id, title=f'{code} 估值表',
                        category='nav_valuation', sender='custody@example.invalid', handling_mode='receipt')
        db.add(mail); db.flush()
        doc = archive(db, app.state.settings, manager, f'{code}_{name}_资产估值表_{day.replace("-", "")}.xlsx',
                      workbook({'code': code, 'name': name}, day), 'email_attachment', parent_id=parent.id)
        return mail.id, doc.id


def run(env):
    run_valuation_imports(env[0].state.factory, env[0].state.settings)


def test_mail_candidates_group_sources_and_confirm_requeues_history(env):
    app, client, ids = env; login(client)
    mail, doc = incoming(env)
    other_mail, other_doc = incoming(env, day='2026-11-04', suffix='two')
    incoming(env, code='OTHER', name='其他产品', suffix='other')
    run(env)
    groups = client.get(f'/api/mail-items/{mail}/product-candidates').json()
    assert groups['manager_id'] == ids['a']
    assert len(groups['items']) == 1
    group = groups['items'][0]
    assert group['candidate']['product_code'] == 'NEW01'
    assert group['candidate']['share_class'] == '总'
    assert group['document']['id'] == doc and group['source_count'] == 2
    assert len(client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items']) == 2
    with app.state.factory() as db:
        original = [(d.id,d.sha256,d.product_id,d.metadata_json) for d in db.scalars(select(Document))]
    result = client.post(f'/api/documents/{doc}/confirm-product', json={
        'code':'NEW01','name':'待建档测试产品','shares':['总'], 'frequency':'weekly', 'weekday':2, 'cutoff':'16:30'})
    assert result.status_code == 201, result.text
    assert result.json()['requeued_documents'] == 2
    pid = result.json()['id']
    with app.state.factory() as db:
        assert [(d.id,d.sha256,d.product_id,d.metadata_json) for d in db.scalars(select(Document))] == original
        p = db.get(Product,pid)
        assert (p.frequency,p.weekday,p.cutoff)==('weekly',2,'16:30')
        assert {db.get(ValuationImport,i).status for i in [doc,other_doc]} == {'queued'}
        assert db.scalar(select(func.count()).select_from(DocumentMaterialProduct)) == 2
        assert db.scalar(select(func.count()).select_from(MailItemProduct)) == 2
        assert db.scalar(select(func.count()).select_from(EffectiveNav)) == 0
    assert client.post(f'/api/documents/{doc}/confirm-product', json={'code':'NEW01','name':'待建档测试产品','shares':['总']}).status_code == 409
    run(env)
    with app.state.factory() as db:
        assert db.get(ValuationImport,doc).status == 'succeeded'
        assert db.get(ValuationImport,other_doc).status == 'succeeded'
    assert client.get(f'/api/mail-items/{other_mail}/product-candidates').json()['items'] == []


def test_existing_product_links_without_duplicate_or_changing_product(env):
    app, client, ids = env; login(client)
    mail, doc = incoming(env,code='F001',name='测试产品F001');run(env)
    # Existing inventory from a legacy/import path still supports explicit linking.
    from app.product_routes import build_product
    from app.schemas import ProductCreate
    with app.state.factory.begin() as db:
        existing=build_product(db,ids['a'],ProductCreate(code='F001',name='测试产品F001',shares=['总']))
        p={'id':existing.id,'code':existing.code,'name':existing.name}
    group=client.get(f'/api/mail-items/{mail}/product-candidates').json()['items'][0]
    assert group['matching_products'][0]['id']==p['id']
    assert client.post(f'/api/documents/{doc}/confirm-product',json={'code':p['code'],'name':p['name'],'shares':['总']}).status_code==409
    result=client.post(f'/api/documents/{doc}/link-product',json={'product_id':p['id']})
    assert result.status_code==200,result.text
    assert result.json()['requeued_documents']==1
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Product))==1
    run(env)
    with app.state.factory() as db: assert db.get(ValuationImport,doc).status=='succeeded'


def test_conflicting_names_are_visible_and_never_silently_requeued(env):
    app,client,ids=env;login(client)
    mail,doc=incoming(env)
    _,conflict=incoming(env,name='名称不同的产品',suffix='conflict')
    run(env)
    group=client.get(f'/api/mail-items/{mail}/product-candidates').json()['items'][0]
    assert len(group['name_variants'])==2
    result=client.post(f'/api/documents/{doc}/confirm-product',json={'code':'NEW01','name':'待建档测试产品','shares':['总']})
    assert result.status_code==201,result.text
    assert result.json()['requeued_documents']==1
    with app.state.factory() as db: assert db.get(ValuationImport,conflict).status=='needs_review'
    assert client.post(f'/api/documents/{conflict}/link-product',json={'product_id':result.json()['id']}).status_code==409


def test_no_permissions_and_cross_manager_requests_cannot_create_or_link(env):
    _,client,ids=env;login(client)
    mail,doc=incoming(env);run(env)
    login(client,'otherops'); p=product(client,ids['b']); login(client)
    assert client.post(f'/api/documents/{doc}/link-product',json={'product_id':p['id']}).status_code==422
    for account in ['fund','outsider']:
        login(client,account)
        assert client.get(f'/api/mail-items/{mail}/product-candidates').status_code==403
        assert client.get(f"/api/managers/{ids['a']}/product-candidates").status_code==403
        assert client.post(f'/api/documents/{doc}/confirm-product',json={'code':'NEW01','name':'待建档测试产品','shares':['总']}).status_code==403


def test_manually_stopped_material_is_not_offered_or_requeued(env):
    app,client,ids=env;login(client)
    mail,doc=incoming(env);run(env)
    with app.state.factory.begin() as db:
        db.add(DocumentMaterial(document_id=doc,manager_id=ids['a'],category='other',organization_source='manual'))
    assert client.get(f'/api/mail-items/{mail}/product-candidates').json()['items']==[]
    assert client.post(f'/api/documents/{doc}/confirm-product',json={'code':'NEW01','name':'待建档测试产品','shares':['总']}).status_code==409
    with app.state.factory() as db: assert db.scalar(select(func.count()).select_from(Product))==0


def test_legacy_valuation_identity_failures_gain_candidates_without_creating_products(env):
    app,client,ids=env;login(client)
    mail,doc=incoming(env);run(env)
    with app.state.factory.begin() as db:
        job=db.get(ValuationImport,doc)
        job.error='表内产品代码与名称须同时匹配已建档产品，请先核对产品资料'
        parsed=db.scalar(select(ParseJob).where(ParseJob.document_id==doc))
        parsed.result={'errors':[{'reason':job.error}]}
    run(env)
    assert len(client.get(f'/api/mail-items/{mail}/product-candidates').json()['items'])==1
    with app.state.factory() as db:
        updated=db.get(ValuationImport,doc).updated_at
        assert db.scalar(select(func.count()).select_from(Product))==0
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot))==0
    run(env)
    with app.state.factory() as db: assert db.get(ValuationImport,doc).updated_at==updated


def test_same_code_wrong_name_is_a_conflict_candidate_not_a_new_product(env):
    _,client,ids=env;login(client)
    product(client,ids['a'],code='F001',shares=['总'])
    mail,doc=incoming(env,code='F001',name='附件中的另一名称');run(env)
    group=client.get(f'/api/mail-items/{mail}/product-candidates').json()['items'][0]
    assert group['matching_products'][0]['name']=='测试产品F001'
    response=client.post(f'/api/documents/{doc}/confirm-product',json={'code':'F001','name':'附件中的另一名称','shares':['总']})
    assert response.status_code==409


def test_unauthorized_sensitive_sources_do_not_leak_through_candidate_counts(env):
    app,client,ids=env;login(client)
    mail,doc=incoming(env)
    _,secret=incoming(env,suffix='sensitive',day='2026-11-04');run(env)
    with app.state.factory.begin() as db:
        db.add(DocumentMaterial(document_id=secret,manager_id=ids['a'],category='nav_valuation',
                                sensitivity='investor_sensitive',organization_source='system_parse'))
        from app.models import Membership
        member=db.scalar(select(Membership).where(Membership.user_id==ids['fund'],Membership.manager_id==ids['a']))
        member.roles=['manager_head']
    login(client,'fund')
    response=client.get(f'/api/mail-items/{mail}/product-candidates')
    assert response.status_code==200,response.text
    assert response.json()['items'][0]['source_count']==1
    assert client.post(f'/api/documents/{doc}/confirm-product',json={'code':'NEW01','name':'待建档测试产品','shares':['总']}).status_code==403
