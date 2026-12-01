import io
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError

from app.models import (AuditEvent, Document, EffectiveNav, NavRecord, ParseJob, ProductGrant,
                        ValuationImport, ValuationSelection, ValuationSnapshot)
from app.nav import process_document
from app.services import archive
from app.valuation_parser import parse_valuation
from app.valuations import run_valuation_imports
from conftest import login, product


def workbook(p, day='2026-11-05', futures=1030, stock_qty=10, bad_balance=False, shift=False, blank_zero=False):
    book=Workbook();sheet=book.active;sheet.title='Sheet1'
    sheet.append([f"{p['code']}_{p['name']}_资产估值表_{day.replace('-','')}"])
    sheet.append([]);sheet.append([p['name']]);sheet.append(['日期：'+day,'单位净值:1.0000'])
    sheet.append(['科目代码','科目名称','币种','汇率','数量','单位成本','成本','成本','成本占比','行情','市值','市值','市值占比','估值增值','估值增值','停牌信息','权益信息'])
    sheet.append(['','','','','','','原币','本币','','','原币','本币','','原币','本币'])
    sheet.append([])
    if shift: sheet.append([])
    def row(code,name,market,quantity=None,cost=None):
        sheet.append([code,name,'CNY',1,quantity,None,cost,cost,None,100,None,market,None,None,None,'正常交易'])
    row('1002','银行存款',1000);row('1002.01','本金',1000);row('1002.01.01','银行存款本金',1000)
    row('1031','存出保证金',200)
    row('1102','交易性股票投资',100);row('1102.01','上交所_已上市_股票',100);row('1102.01.01','股票_成本',100)
    row('1102.01.01.600000 SH','测试股票',100,stock_qty,90)
    row('2206','应付管理人报酬',10)
    row('3003','清算资金往来',1000-futures)
    row('3102','衍生工具',futures-1000)
    row('3102.21','上期所_投机_买方_商品期货',None if blank_zero else futures-1000)
    row('3102.21.01','商品期货_成本',futures,cost=1000)
    row('3102.21.01.AU2612 SQ','AU2612',futures,1,1000)
    row('3102.21.02','商品期货_冲抵成本',-1000,cost=-1000)
    row('3102.21.02.AU2612 SQ','AU2612',-1000,cost=-1000)
    row('资产合计','',1300);row('负债合计','',10);row('资产净值','',1291 if bad_balance else 1290)
    row('实收资本','',1290,1290)
    sheet.append(['今日单位净值','1.0000']);sheet.append(['累计单位净值','1.0000'])
    out=io.BytesIO();book.save(out)
    return out.getvalue()


def put_file(env,p,content=None,day='2026-11-05'):
    app,_,ids=env
    with app.state.factory.begin() as db:
        document=archive(db,app.state.settings,ids['a'],f"{p['code']}_{p['name']}_资产估值表_{day.replace('-','')}_四级.xlsx",content or workbook(p,day),'email')
        return document.id


def run(env):
    return run_valuation_imports(env[0].state.factory,env[0].state.settings)


def test_parser_ledger_offsets_blank_zero_and_missing_fields():
    p={'code':'F001','name':'测试产品F001'}
    result=parse_valuation('资产估值表.xlsx',workbook(p))
    assert result['summary']['net_assets']=='1290'
    assert len(result['holdings'])==2
    assert next(h for h in result['holdings'] if h['category']=='期货')['market_value']=='1030'
    assert all(c['status']=='passed' for c in result['checks'])
    assert result['summary']['daily_return'] is None
    zero=parse_valuation('资产估值表.xlsx',workbook(p,futures=1000,blank_zero=True))
    check=next(c for c in zero['checks'] if c['key']=='hierarchy')
    assert check['status']=='passed' and check['derived_zero_rows']
    missing=parse_valuation('资产估值表.xlsx',workbook(p,blank_zero=True))
    assert any(c['status']=='failed' for c in missing['checks'])
    with pytest.raises(ValueError,match='日期不一致|附件名称'):
        parse_valuation('F001_测试产品F001_资产估值表_20261104.xlsx',workbook(p))
    with pytest.raises(ValueError):
        parse_valuation('资产估值表.xlsx',b'broken')


def test_import_deduplicates_business_contents_preserves_sources_and_nav(env):
    app,client,ids=env;login(client);p=product(client,ids['a'],shares=['总'])
    first=put_file(env,p);second=put_file(env,p,workbook(p,shift=True))
    assert run(env)==2
    assert run(env)==0
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot))==1
        assert db.scalar(select(func.count()).select_from(ValuationImport))==2
        assert db.scalar(select(func.count()).select_from(NavRecord))==1
        assert db.scalar(select(func.count()).select_from(EffectiveNav))==1
        snapshot=db.scalar(select(ValuationSnapshot));snapshot_id=snapshot.id
    r=client.get(f"/api/products/{p['id']}/valuations/2026-11-05")
    assert r.status_code==200,r.text
    body=r.json();assert body['status']=='ready' and len(body['sources'])==2
    assert body['nav_check']['status']=='incomplete'
    assert body['primary_document_id'] in [first,second]
    # Immutable facts cannot be silently rewritten.
    with pytest.raises(DBAPIError):
        with app.state.factory.begin() as db:
            db.execute(update(ValuationSnapshot).where(ValuationSnapshot.id==snapshot_id).values(valid=False))


def test_different_holdings_conflict_even_when_nav_same_and_choose_is_versioned(env):
    app,client,ids=env;login(client);p=product(client,ids['a'],shares=['总'])
    put_file(env,p);run(env)
    original=client.get(f"/api/products/{p['id']}/valuations/2026-11-05").json()
    put_file(env,p,workbook(p,futures=1040));run(env)
    path=f"/api/products/{p['id']}/valuations/2026-11-05"
    conflict=client.get(path).json()
    assert conflict['status']=='conflict' and conflict['snapshot_id']==original['snapshot_id']
    assert len(conflict['versions'])==2
    other=next(v['id'] for v in conflict['versions'] if v['id']!=original['snapshot_id'])
    candidate=client.get(path,params={'snapshot_id':other}).json()
    assert candidate['payload']['summary']==original['payload']['summary']
    assert next(h for h in candidate['payload']['holdings'] if h['category']=='期货')['market_value']=='1040'
    args={'snapshot_id':other,'revision':original['revision'],'reason':'核对补发明细'}
    assert client.post(path+'/select',json=args).status_code==409
    args['revision']=conflict['revision']
    assert client.post(path+'/select',json=args).status_code==200
    assert client.post(path+'/select',json=args).status_code==409
    assert client.get(path).json()['snapshot_id']==other
    # Another identical delivery doesn't reopen a resolved content conflict.
    put_file(env,p,workbook(p));run(env)
    assert client.get(path).json()['status']=='ready'


def test_invalid_balance_cannot_be_selected_and_does_not_replace_good_version(env):
    app,client,ids=env;login(client);p=product(client,ids['a'],shares=['总'])
    put_file(env,p);run(env);put_file(env,p,workbook(p,bad_balance=True));run(env)
    path=f"/api/products/{p['id']}/valuations/2026-11-05"
    detail=client.get(path).json()
    assert detail['status']=='needs_review' and detail['valid']
    invalid=next(v['id'] for v in detail['versions'] if not v['valid'])
    assert client.post(path+'/select',json={'snapshot_id':invalid,'revision':detail['revision'],'reason':'test'}).status_code==422


def test_date_comparison_and_cross_product_permissions(env):
    app,client,ids=env;login(client);p=product(client,ids['a'],shares=['总']);other=product(client,ids['a'],'F002',shares=['总'])
    put_file(env,p,day='2026-11-04');run(env)
    put_file(env,p,workbook(p,stock_qty=12));run(env)
    path=f"/api/products/{p['id']}/valuations"
    dates=client.get(path,params={'limit':1}).json();assert dates['next_before']=='2026-11-05'
    assert client.get(path,params={'before':dates['next_before']}).json()['items'][0]['date']=='2026-11-04'
    detail=client.get(path+'/2026-11-05').json()
    assert detail['comparison']['holdings'][0]['before']=='10'
    assert detail['comparison']['holdings'][0]['after']=='12'
    login(client,'outsider');assert client.get(path).status_code==403
    login(client,'fund');assert client.get(path).status_code==403
    with app.state.factory.begin() as db:
        db.add(ProductGrant(user_id=ids['fund'],product_id=p['id']))
    assert client.get(path).status_code==200
    assert client.get(f"/api/products/{other['id']}/valuations").status_code==403
    detail=client.get(path+'/2026-11-05').json()
    assert all(not s['can_download'] and not s['mail_ids'] for s in detail['sources'])
    assert client.post(path+'/2026-11-05/select',json={'snapshot_id':detail['snapshot_id'],'revision':detail['revision'],'reason':'test'}).status_code==403
    login(client)
    assert client.get(f"/api/products/{other['id']}/valuations/2026-11-05",params={'snapshot_id':detail['snapshot_id']}).status_code==404


def test_direct_parse_publishes_selected_valuation_unit_nav(env):
    app,client,ids=env;login(client);p=product(client,ids['a'],shares=['总']);doc_id=put_file(env,p)
    with app.state.factory.begin() as db:
        process_document(db,app.state.settings,db.get(Document,doc_id))
    with app.state.factory() as db:
        assert db.scalar(select(ParseJob).where(ParseJob.document_id==doc_id)).status=='completed'
        assert db.scalar(select(func.count()).select_from(NavRecord))==1


def test_unknown_product_can_be_retried_after_registration(env):
    app,client,ids=env;login(client);p={'code':'LATE','name':'测试产品LATE'}
    doc_id=put_file(env,p);run(env)
    with app.state.factory() as db: assert db.get(ValuationImport,doc_id).status=='needs_review'
    product(client,ids['a'],'LATE',shares=['总'])
    with app.state.factory.begin() as db: process_document(db,app.state.settings,db.get(Document,doc_id))
    with app.state.factory() as db: assert db.get(ValuationImport,doc_id).status=='succeeded'


def test_postgres_parallel_same_content_import_is_idempotent(env):
    app,client,ids=env
    if app.state.engine.dialect.name!='postgresql': pytest.skip('需要独立PostgreSQL测试库')
    login(client);p=product(client,ids['a'],shares=['总']);a=put_file(env,p);b=put_file(env,p,workbook(p,shift=True));barrier=Barrier(2)
    def work(document_id):
        with app.state.factory.begin() as db:
            doc=db.get(Document,document_id);barrier.wait(timeout=10)
            process_document(db,app.state.settings,doc)
    with ThreadPoolExecutor(max_workers=2) as pool: list(pool.map(work,[a,b]))
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot))==1
        assert db.scalar(select(func.count()).select_from(ValuationImport))==2


def test_cross_check_reads_effective_nav_without_changing_it(env):
    from app.models import Product, ShareClass
    from app.nav import add_nav
    app,client,ids=env;login(client);p=product(client,ids['a'],shares=['总'])
    put_file(env,p);run(env)
    with app.state.factory.begin() as db:
        record=add_nav(db,ids['a'],db.get(Product,p['id']),db.get(ShareClass,p['shares'][0]['id']),
            {'valuation_date':'2026-11-05','unit_nav':'1','accumulated_nav':'1','net_assets':'1290','total_shares':'1290'})
        record_id=record.id
        effective=db.get(EffectiveNav,(record.share_id,record.valuation_date))
        assert effective.record_id == record_id
        from app.models import ExceptionTask
        assert db.scalar(select(ExceptionTask).where(ExceptionTask.kind=='conflict')) is None
    path=f"/api/products/{p['id']}/valuations/2026-11-05"
    check=client.get(path).json()['nav_check']
    assert check['status']=='matched' and check['record_id']==record_id
    # A changed, internally consistent statement must be compared with the
    # current NAV, never silently overwrite it.
    from openpyxl import load_workbook
    book=load_workbook(io.BytesIO(workbook(p)));sheet=book.active
    for row in sheet:
        if row[0].value in ['1002','1002.01','1002.01.01','资产合计','资产净值']:
            row[11].value+=1290
        if row[0].value in ['今日单位净值','累计单位净值']: row[1].value='2'
    out=io.BytesIO();book.save(out)
    put_file(env,p,out.getvalue());run(env)
    detail=client.get(path).json();other=next(v['id'] for v in detail['versions'] if v['id']!=detail['snapshot_id'])
    check=client.get(path,params={'snapshot_id':other}).json()['nav_check']
    assert check['status']=='different' and check['record_id']==record_id
    assert next(f['difference'] for f in check['fields'] if f['field']=='net_assets')=='1290'
    with app.state.factory() as db:
        assert db.get(EffectiveNav,(p['shares'][0]['id'],'2026-11-05')).record_id==record_id
        assert db.scalar(select(func.count()).select_from(NavRecord))==2


def test_zip_resend_links_both_mail_sources_without_duplicate_snapshot(env):
    from test_archive_extraction import package, zipped
    from app.archive_extraction import run_extractions
    app,client,ids=env;login(client);p=product(client,ids['a'],shares=['总'])
    raw=zipped([(f"{p['code']}_{p['name']}_资产估值表_20261105.xlsx",workbook(p))])
    _,_,mail_a=package(env,raw);run_extractions(app.state.factory,app.state.settings);run(env)
    _,_,mail_b=package(env,raw);run_extractions(app.state.factory,app.state.settings);run(env)
    body=client.get(f"/api/products/{p['id']}/valuations/2026-11-05").json()
    assert body['status']=='ready' and len(body['versions'])==1
    assert {mail_a,mail_b} <= {mail for s in body['sources'] for mail in s['mail_ids']}


def test_database_blocks_cross_manager_snapshot_link(env):
    app,client,ids=env;login(client);p=product(client,ids['a'],shares=['总'])
    put_file(env,p);run(env)
    with app.state.factory() as db: snapshot_id=db.scalar(select(ValuationSnapshot.id))
    with app.state.factory.begin() as db:
        document=archive(db,app.state.settings,ids['b'],'other.xlsx',b'isolated','upload');document_id=document.id
    with pytest.raises(DBAPIError):
        with app.state.factory.begin() as db:
            db.add(ValuationImport(document_id=document_id,manager_id=ids['b'],snapshot_id=snapshot_id,status='succeeded'))


def test_manual_stop_is_respected_and_reclassification_can_resume(env):
    from app.models import MailItem,DocumentMaterial
    app,client,ids=env;login(client);p=product(client,ids['a'],shares=['总'])
    with app.state.factory.begin() as db:
        parent=archive(db,app.state.settings,ids['a'],'source.eml',b'manual source','email')
        mail=MailItem(manager_id=ids['a'],document_id=parent.id,category='nav_valuation',
                      title='估值表',handling_mode='archive',classification_source='manual_void')
        db.add(mail);db.flush();mail_id=mail.id
        document=archive(db,app.state.settings,ids['a'],'资产估值表.xlsx',workbook(p),'email',parent_id=parent.id)
        doc_id=document.id
        db.add(ValuationImport(document_id=doc_id,manager_id=ids['a']))
    assert run(env)==0
    with app.state.factory.begin() as db:
        if not db.scalar(select(ParseJob).where(ParseJob.document_id==doc_id)):
            db.add(ParseJob(manager_id=ids['a'],document_id=doc_id,status='queued'));db.flush()
        process_document(db,app.state.settings,db.get(Document,doc_id))
        assert db.scalar(select(ParseJob).where(ParseJob.document_id==doc_id)).status=='skipped'
    with app.state.factory.begin() as db:
        mail=db.get(MailItem,mail_id);mail.handling_mode='receipt';mail.classification_source='manual'
        db.add(DocumentMaterial(document_id=doc_id,manager_id=ids['a'],category='other',organization_source='manual'))
    assert run(env)==0
    with app.state.factory.begin() as db: db.get(DocumentMaterial,doc_id).category='nav_valuation'
    assert run(env)==1
    with app.state.factory() as db: assert db.get(ValuationImport,doc_id).status=='succeeded'
