import pytest
from sqlalchemy import select,func
from app.models import (Product,ShareClass,ProductCodeAlias,ValuationSnapshot,NavRecord,
    EffectiveNav,Investor,InvestorPositionSnapshot,ParseJob,NavSource)
from app.services import archive
from app.nav import add_nav, process_document
from app.product_share_repair import repair_share_product
from app.product_identity import share_alias
from conftest import login
from test_custodian_parsers import workbook


def setup_legacy(env, *, proof=True):
    app,_,ids=env
    with app.state.factory.begin() as db:
        p=Product(manager_id=ids['a'],code='MAIN',name='分级测试基金')
        old=Product(manager_id=ids['a'],code='CLASSB',name=p.name)
        db.add_all([p,old]);db.flush()
        share=ShareClass(manager_id=ids['a'],product_id=p.id,name='B类')
        oldshare=ShareClass(manager_id=ids['a'],product_id=old.id,name='B类')
        db.add_all([share,oldshare]);db.flush()
        doc=archive(db,app.state.settings,ids['a'],'old.csv',b'test original','upload')
        if proof:
            db.add(ValuationSnapshot(manager_id=ids['a'],product_id=p.id,valuation_date='2026-11-23',
                fingerprint='test-proof',document_id=doc.id,parser_version='test',valid=True,
                payload={'classes':[{'code':'CLASSB','name':'B类'}]}))
        nav=add_nav(db,ids['a'],old,oldshare,{'valuation_date':'2026-11-23','unit_nav':'1.1'},document=doc,row_key='sheet:1')
        investor=Investor(manager_id=ids['a'],display_name='测试投资者',investor_type='individual',created_by=ids['ops'])
        db.add(investor);db.flush()
        position=InvestorPositionSnapshot(manager_id=ids['a'],investor_id=investor.id,product_id=old.id,
            share_id=oldshare.id,as_of_date='2026-11-23',units=123,source_document_id=doc.id,created_by=ids['ops'])
        db.add(position);db.flush()
        return old.id,p.id,oldshare.id,share.id,nav.id,position.id


def test_repair_preserves_originals_moves_class_and_is_idempotent(env):
    app,client,ids=env;login(client)
    old,p,oldshare,share,nav,position=setup_legacy(env)
    with app.state.factory.begin() as db:
        before=db.get(NavRecord,nav).product_id
        plan=repair_share_product(db,old,p,'纠正误建档')
        assert plan['counts']['investor_position_snapshots']==1
        assert db.get(ProductCodeAlias,(ids['a'],'CLASSB')) is None
        result=repair_share_product(db,old,p,'纠正误建档',apply=True)
        assert result['status']=='repaired'
    with app.state.factory.begin() as db:
        assert db.get(NavRecord,nav).product_id==before
        assert db.get(InvestorPositionSnapshot,position).product_id==p
        assert db.get(InvestorPositionSnapshot,position).units==123
        assert db.get(InvestorPositionSnapshot,position).share_id==share
        assert db.get(EffectiveNav,(oldshare,'2026-11-23')) is None
        assert db.get(EffectiveNav,(share,'2026-11-23'))
        assert repair_share_product(db,old,p,'再次执行',apply=True)['status']=='already_repaired'
        assert share_alias(db,ids['a'],'CLASSB','分级测试基金','B类')[0].id==p
        with pytest.raises(ValueError):share_alias(db,ids['a'],'CLASSB','分级测试基金','A类')
    response=client.post(f"/api/managers/{ids['a']}/products",json={'code':'CLASSB','name':'分级测试基金','shares':['B类']})
    assert response.status_code==409
    # A future class-coded NAV resolves to the main product, even though the
    # original mistaken product still exists as an archived audit record.
    rows=[['日期','资产代码','资产名称','资产份额净值(元)','资产份额累计净值(元)','资产净值(元)','实收资本(元)'],
          ['2026-11-24','CLASSB(B级)','分级测试基金','1.1','1.2','1100','1000']]
    with app.state.factory.begin() as db:
        doc=archive(db,app.state.settings,ids['a'],'next.xlsx',workbook(rows,'日间净值列表'),'email',
            metadata={'from':'custody@citics.com','subject':'净值表'})
        job=process_document(db,app.state.settings,doc)
        assert job.status=='completed',job.result
        assert all(db.get(NavRecord,i).product_id==p for i in job.result['record_ids'])


def test_repair_requires_established_class_evidence(env):
    old,p,*_=setup_legacy(env,proof=False)
    with env[0].state.factory.begin() as db:
        with pytest.raises(ValueError,match='份额代码及类别证据'):
            repair_share_product(db,old,p,'核对')


def test_creation_blocks_same_name_class_even_with_new_code(env):
    _,client,ids=env;login(client);setup_legacy(env)
    response=client.post(f"/api/managers/{ids['a']}/products",json={'code':'ANOTHER','name':'分级测试基金','shares':['B类']})
    assert response.status_code==409


@pytest.mark.parametrize('suffix,expected',[('B类','succeeded'),('A类','needs_review')])
def test_future_position_statement_respects_verified_share_code(env,suffix,expected):
    from test_position_import_jobs import source,job_for
    from app.position_imports import run_position_imports
    app,_,ids=env;old,p,_,share,*_=setup_legacy(env)
    with app.state.factory.begin() as db:
        repair_share_product(db,old,p,'核对误建',apply=True)
    doc=source(app,ids,[['CLASSB','分级测试基金'+suffix,'测试投资者','2026-11-24',125]])
    run_position_imports(app.state.factory,app.state.settings)
    assert job_for(app,doc).status==expected
    with app.state.factory() as db:
        rows=list(db.scalars(select(InvestorPositionSnapshot).where(InvestorPositionSnapshot.source_document_id==doc)))
        assert len(rows)==(1 if suffix=='B类' else 0)
        if rows:assert (rows[0].product_id,rows[0].share_id)==(p,share)
