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


def incoming_class_nav(env, code, share, name='同名分级基金', suffix='class', parser_version=None):
    from test_custodian_parsers import workbook as nav_workbook
    from app.services import process_document
    app, _, ids = env
    rows = [
        ['日期', '资产代码', '资产名称', '资产份额净值(元)', '资产份额累计净值(元)', '资产净值(元)', '实收资本(元)'],
        ['2026-08-28', f'{code}({share})', name, '1.0123', '1.1200', '10123', '10000'],
    ]
    with app.state.factory.begin() as db:
        parent = archive(db, app.state.settings, ids['a'], suffix+'.eml',
            f'From: custody@citics.com\nSubject: {suffix}\n\n基金净值'.encode(), 'email')
        mail = MailItem(manager_id=ids['a'], document_id=parent.id, title=suffix,
                        category='nav_valuation', sender='custody@citics.com', handling_mode='receipt')
        db.add(mail); db.flush()
        doc = archive(db, app.state.settings, ids['a'], f'{code}_{suffix}.xlsx',
                      nav_workbook(rows, '日间净值列表'), 'email_attachment', parent_id=parent.id)
        job = process_document(db, app.state.settings, doc)
        assert job.status == 'review'
        if parser_version:
            job.result = {**job.result, 'parser_version': parser_version}
        return mail.id, doc.id


def test_share_codes_group_with_total_and_confirm_requeues_all_classes(env):
    from app.services import process_document
    from app.models import NavRecord, ShareClass
    app, client, ids = env; login(client)
    _, total = incoming_class_nav(env, 'SVH342', '总', suffix='total')
    _, a = incoming_class_nav(env, 'SVH342', 'A级', suffix='a')
    mail, b = incoming_class_nav(env, 'T06761', 'B级', suffix='b')
    groups = client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items']
    assert len(groups) == 1
    group = groups[0]
    assert group['candidate']['product_code'] == 'SVH342'
    assert group['candidate']['share_class'] == 'A类,B类,总'
    assert group['source_count'] == 3
    assert group['code_variants'] == [{'code': 'SVH342', 'shares': ['A类', '总']}, {'code': 'T06761', 'shares': ['B类']}]
    local = client.get(f'/api/mail-items/{mail}/product-candidates').json()['items']
    assert len(local) == 1 and local[0]['candidate']['product_code'] == 'SVH342'
    # A class-only mail must still point to accessible master-code evidence.
    result = client.post(f"/api/documents/{local[0]['document']['id']}/confirm-product", json={
        'code': 'SVH342', 'name': '同名分级基金', 'shares': ['总', 'A类', 'B类']})
    assert result.status_code == 201, result.text
    assert result.json()['requeued_documents'] == 3
    with app.state.factory.begin() as db:
        for doc_id in (total, a, b):
            assert process_document(db, app.state.settings, db.get(Document, doc_id)).status == 'completed'
        records = db.execute(select(NavRecord.product_id, ShareClass.name).join(ShareClass, ShareClass.id == NavRecord.share_id)).all()
        assert {p for p, _ in records} == {result.json()['id']}
        assert {s for _, s in records} == {'总', 'A类', 'B类'}
    assert client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items'] == []


@pytest.mark.parametrize('kind', ['two_totals', 'generic_parser', 'different_name', 'code_owned', 'ambiguous_name'])
def test_class_code_grouping_requires_unambiguous_custodian_evidence(env, kind):
    app, client, ids = env; login(client)
    incoming_class_nav(env, 'MASTER', '总', suffix='total')
    incoming_class_nav(env, 'CLASSB', '总' if kind == 'two_totals' else 'B级', suffix='b',
        name='另一只基金' if kind == 'different_name' else '同名分级基金',
        parser_version='explicit-header-v2' if kind == 'generic_parser' else None)
    if kind in {'code_owned', 'ambiguous_name'}:
        from app.product_routes import build_product
        from app.schemas import ProductCreate
        with app.state.factory.begin() as db:
            for code in (['CLASSB'] if kind == 'code_owned' else ['KNOWN1', 'KNOWN2']):
                build_product(db, ids['a'], ProductCreate(code=code,
                    name='别的产品' if kind == 'code_owned' else '同名分级基金', shares=['总']))
    groups = client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items']
    assert len(groups) == 2


def test_existing_class_code_links_and_cannot_create_duplicate(env):
    app, client, ids = env; login(client)
    _, b = incoming_class_nav(env, 'T06761', 'B级', suffix='b')
    from app.product_routes import build_product
    from app.schemas import ProductCreate
    with app.state.factory.begin() as db:
        p = build_product(db, ids['a'], ProductCreate(code='SVH342', name='同名分级基金', shares=['总', 'B类']))
        product_id = p.id
    groups = client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items']
    assert groups[0]['share_code_product_id'] == product_id
    summary = client.get(f"/api/managers/{ids['a']}/mail-intake").json()
    assert summary['discovered_products'] == 1
    response = client.post(f'/api/documents/{b}/confirm-product', json={
        'code': 'T06761', 'name': '同名分级基金', 'shares': ['B类']})
    assert response.status_code == 409
    response = client.post(f'/api/documents/{b}/link-product', json={'product_id': product_id})
    assert response.status_code == 200, response.text
    assert response.json()['requeued_documents'] == 1
