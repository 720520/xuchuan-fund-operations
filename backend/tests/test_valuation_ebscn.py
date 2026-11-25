import io

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select

from app.models import ArchiveExtractionJob, Document, MailItem, NavRecord, ParseJob, Product, ValuationImport, ValuationSnapshot
from app.valuation_parser import parse_valuation
from app.worker import run_once
from conftest import login
from test_archive_extraction import package, zipped


def statement(day='2026-11-24'):
    name='光大测试产品';code='STEST1'
    book=Workbook();s=book.active
    s.append(['证券投资基金估值表'])
    s.append([f'测试管理人___{name}___专用表'])
    s.append(['净值是否确认：已确认','','单位净值：1.0900','','','','','估值日期：'+day,'','','单位：元'])
    s.append(['科目代码','科目名称','数量','单位成本','成本','成本占净值%','市价','市值','市值占净值%','估值增值','停牌信息'])
    def account(code,name,amount,quantity=None):
        s.append([code,name,quantity,9,amount,10,10,amount,10,0,''])
    for a in ['1002','100201','10020101']:account(a,'银行存款',1000)
    for a in ['1102','110201','11020101','11020101600000']:account(a,'测试股票',100,10 if len(a)==14 else None)
    for a in ['2206','220601']:account(a,'应付管理费',10)
    account('资产类合计:','',1100);account('负债类合计:','',10);account('基金资产净值:','',1090)
    account('实收资本','',1000,1000)
    s.append(['基金单位净值：','1.0900']);s.append(['累计单位净值:','1.1900'])
    s.append(['净值日增长率(%)','-0.25'])
    for letter,shares,net in [('A',600,654),('B',400,436)]:
        suffix=f'TEST1{letter}{letter}类份额'
        account('实收资本:'+suffix,'',shares,shares)
        account('基金资产净值:'+suffix,'',net)
        s.append(['基金单位净值：'+suffix,'1.0900']);s.append(['累计单位净值:'+suffix,'1.1900'])
    out=io.BytesIO();book.save(out)
    return f'{code}_{name}_{day.replace("-","")}_估值表.xlsx',out.getvalue()


def test_ebscn_values_hierarchy_percent_classes_and_original_rows():
    filename,raw=statement();p=parse_valuation(filename,raw)
    assert p['parser_version']=='ebscn-ledger:1'
    assert p['summary']['daily_return']=='-0.0025'
    assert p['summary']['net_assets']=='1090'
    assert p['accounts'][0]['row']==5  # Single header: the first account must not be skipped.
    assert p['accounts'][0]['code']=='1002'
    assert p['holdings'][0]['code']=='1102.01.01.600000'
    assert p['holdings'][0]['source_code']=='11020101600000'
    assert p['holdings'][0]['row']==11
    assert p['holdings'][0]['weight']=='0.1'
    assert [(c['name'],c['total_shares']) for c in p['classes']]==[('A类','600'),('B类','400')]
    assert all(c['status']=='passed' for c in p['checks'])


@pytest.mark.parametrize('problem',['name','code','date','confirmation','unit','header_nav','missing_class','duplicate','account_length','derivative'])
def test_ebscn_does_not_guess_changed_identity_or_fields(problem):
    filename,raw=statement();book=load_workbook(io.BytesIO(raw));s=book.active
    if problem=='name':filename=filename.replace('光大测试产品','错误产品')
    if problem=='code':filename=filename.replace('STEST1','SWRONG')
    if problem=='date':filename=filename.replace('20261124','20261123')
    if problem=='confirmation':s.cell(3,1,'净值是否确认：未确认')
    if problem=='unit':s.cell(3,11,'单位：美元')
    if problem=='header_nav':s.cell(3,3,'单位净值：1.1000')
    if problem=='missing_class':s.delete_rows(s.max_row)
    if problem=='duplicate':s.append(['基金单位净值：','1.0900'])
    if problem=='account_length':s.cell(5,1,'1002000000000000')
    if problem=='derivative':s.cell(5,1,'3102')
    out=io.BytesIO();book.save(out)
    with pytest.raises(ValueError):parse_valuation(filename,out.getvalue())


def test_ebscn_accounting_differences_remain_reviewable():
    filename,raw=statement();book=load_workbook(io.BytesIO(raw));book.active.cell(6,8,999)
    out=io.BytesIO();book.save(out);p=parse_valuation(filename,out.getvalue())
    assert next(c for c in p['checks'] if c['key']=='hierarchy')['status']=='failed'


@pytest.mark.parametrize('known',[True,False])
def test_mail_archive_valuation_pipeline_and_registration(env,known):
    app,client,ids=env;login(client)
    if known:
        response=client.post(f"/api/managers/{ids['a']}/products",json={'code':'STEST1','name':'光大测试产品','shares':['总','A类','B类']})
        assert response.status_code==201,response.text
    filename,raw=statement()
    packed=zipped([('子目录/'+filename,raw),('说明.txt',b'Only a test'),
                   ('内部.zip',zipped([('重复/'+filename,raw)]))])
    job_id,package_id,mail_id=package(env,packed,filename='托管每日材料.zip')
    run_once(app.state.factory,app.state.settings,mail=False)
    with app.state.factory() as db:
        job=db.get(ArchiveExtractionJob,job_id)
        assert job.status=='succeeded'
        children={r['document_id'] for r in job.results.values() if r['status']=='succeeded'}
        assert len(children)==2
        doc=next(db.get(Document,id) for id in children if db.get(Document,id).filename.endswith('.xlsx'))
        document_id=doc.id
        assert doc.metadata_json['archive_document_id']==package_id
        assert doc.metadata_json['archive_member_path']=='子目录/'+filename
        assert db.get(ValuationImport,doc.id).status==('succeeded' if known else 'needs_review')
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot))==(1 if known else 0)
    mail=client.get('/api/mail-items/'+mail_id).json()
    assert any(d['id']==document_id for d in mail['attachments'])
    if not known:
        groups=client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items']
        assert len(groups)==1 and groups[0]['candidate']['product_code']=='STEST1'
        tasks=client.get(f"/api/managers/{ids['a']}/tasks").json()
        assert any(t['payload'].get('next_action')=='register_product' for t in tasks)
        response=client.post(f'/api/documents/{document_id}/confirm-product',json={'code':'STEST1','name':'光大测试产品','shares':['总','A类','B类']})
        assert response.status_code==201,response.text
    run_once(app.state.factory,app.state.settings,mail=False)
    package(env,packed,filename='同包补发.rar')  # ZIP signature under a .rar name is also common.
    run_once(app.state.factory,app.state.settings,mail=False)
    with app.state.factory() as db:
        assert db.get(ValuationImport,document_id).status=='succeeded'
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot))==1
        assert db.scalar(select(func.count()).select_from(NavRecord))==1
        assert db.scalar(select(ParseJob).where(ParseJob.document_id==document_id)).status=='completed'
        assert db.scalar(select(func.count()).select_from(Product))==1
    assert client.get(f'/api/documents/{package_id}/download').content==packed


def test_archive_success_is_distinct_from_valuation_failure(env):
    app,client,ids=env;login(client)
    filename,raw=statement();book=load_workbook(io.BytesIO(raw))
    book.active.cell(3,1,'净值是否确认：未确认')
    out=io.BytesIO();book.save(out)
    job_id,_,_=package(env,zipped([(filename,out.getvalue())]))
    run_once(app.state.factory,app.state.settings,mail=False)
    with app.state.factory() as db:
        job=db.get(ArchiveExtractionJob,job_id)
        assert job.status=='succeeded'
        doc_id=next(iter(job.results.values()))['document_id']
        imported=db.get(ValuationImport,doc_id)
        assert imported.status=='needs_review' and '尚未确认' in imported.error
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot))==0


def test_archive_does_not_bypass_manual_mail_stop(env):
    app,_,_=env;filename,raw=statement()
    job_id,_,mail_id=package(env,zipped([(filename,raw)]))
    with app.state.factory.begin() as db:
        mail=db.get(MailItem,mail_id)
        mail.classification_source='manual';mail.handling_mode='archive';mail.category='other'
    run_once(app.state.factory,app.state.settings,mail=False)
    with app.state.factory() as db:
        job=db.get(ArchiveExtractionJob,job_id)
        assert job.status=='succeeded'
        doc_id=next(iter(job.results.values()))['document_id']
        assert db.get(ValuationImport,doc_id) is None
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot))==0
