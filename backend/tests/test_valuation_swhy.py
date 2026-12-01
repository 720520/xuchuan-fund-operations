import io
from copy import deepcopy
import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import select
from app.valuation_swhy import HEADER
from app.valuation_parser import parse_valuation
from app.models import Document, Product, ShareClass, ValuationSnapshot, ValuationImport, ParseJob, NavRecord
from app.services import archive
from app.valuations import process_valuation_document


def statement():
    book=Workbook();s=book.active
    s.append(['估值表']);s.append(['申万宏源证券有限公司___申万测试基金___专用表'])
    s.append(['估值日期：2026-11-23',None,None,None,None,None,None,None,None,None,'单位净值：1.1000',None,'单位:元'])
    s.append(HEADER)
    def account(code,name,q,cost,mv,gain=0):
        s.append([code,name,q,10,cost,100,11,mv,100,gain,'',cost,mv,gain])
    for code in ['1002','100201','10020101']:account(code,'银行存款',0,1000,1000)
    account('3102','衍生工具',10,0,100,100)
    account('310203','商品期货多头',10,0,100,100)
    for code in ['31020301','31020301XX2701']:account(code,'商品期货初始合约价值',10,100,200,100)
    for code in ['31020302','31020302XX2701']:account(code,'冲销初始合约价值',0,-100,-100)
    for code in ['31020399','31020399XX2701']:account(code,'合约估值增值',0,100,100)
    account('资产类合计:','',0,1100,1100);account('负债类合计:','',0,0,0)
    account('基金资产净值:','',0,1100,1100);account('实收资本','',1000,1000,1000)
    s.append(['基金单位净值：','1.1000']);s.append(['累计单位净值:','1.1000'])
    s.append(['净值日增长率(%):','1.25'])
    out=io.BytesIO();book.save(out)
    return '申万测试基金2026-11-23资产估值表.xlsx',out.getvalue()


def test_swhy_single_header_percent_and_auxiliary_rows():
    name,raw=statement();r=parse_valuation(name,raw)
    assert r['product_code'] is None
    assert r['accounts'][0]['row']==5
    assert len(r['holdings'])==1
    assert r['holdings'][0]['source_code']=='31020301XX2701'
    assert r['holdings'][0]['direction']=='买方'
    assert r['summary']['daily_return']=='0.0125'
    assert r['holdings'][0]['weight']=='1'
    assert all(c['status']=='passed' for c in r['checks'])


@pytest.mark.parametrize('problem',['header','filename','date','nav','currency','aux','offset','missing_contract','direction','class'])
def test_swhy_rejects_ambiguous_or_incomplete_evidence(problem):
    name,raw=statement();book=load_workbook(io.BytesIO(raw));s=book.active
    if problem=='header':s.cell(4,8,'错误金额')
    if problem=='filename':name=name.replace('测试','错误')
    if problem=='date':s.cell(3,1,'估值日期：2026-11-24')
    if problem=='nav':s.cell(3,11,'单位净值：1.2000')
    if problem=='currency':s.cell(5,12,1001)
    if problem=='aux':
        for col in (5,8,12,13):s.cell(15,col,99)
    if problem=='offset':
        for col in (5,8,12,13):s.cell(13,col,-99)
    if problem=='missing_contract':s.delete_rows(15)
    if problem=='direction':s.cell(9,2,'方向未知')
    if problem=='class':s.append(['基金单位净值：未知A类','1.1'])
    out=io.BytesIO();book.save(out)
    try:r=parse_valuation(name,out.getvalue())
    except ValueError:return
    assert any(c['status']=='failed' for c in r['checks'])


@pytest.mark.parametrize('identities',[0,1,2])
def test_swhy_import_requires_unique_manager_scoped_identity(env,identities):
    app,_,ids=env;name,raw=statement()
    with app.state.factory.begin() as db:
        for i in range(identities):
            p=Product(manager_id=ids['a'],code=f'SWHY{i}',name='申万测试基金');db.add(p);db.flush()
            db.add(ShareClass(manager_id=ids['a'],product_id=p.id,name='总'))
        # Same name on a different manager must never identify this document.
        db.add(Product(manager_id=ids['b'],code='OTHER',name='申万测试基金'))
        d=archive(db,app.state.settings,ids['a'],name,raw,'upload')
        job=process_valuation_document(db,app.state.settings,d)
        assert job.status==('succeeded' if identities==1 else 'needs_review')
        if identities==1:
            snapshot=db.get(ValuationSnapshot,job.snapshot_id)
            assert snapshot.payload['product_code']=='SWHY0'
            assert snapshot.valid
            parse_job=db.scalar(select(ParseJob).where(ParseJob.document_id==d.id))
            assert parse_job.status=='completed',parse_job.result
            assert parse_job.result['nav_status']=='recorded'
            assert db.get(NavRecord,parse_job.result['record_ids'][0]).product_id == snapshot.product_id


def test_option_valuation_reference_is_not_a_second_position():
    name,raw=statement();book=load_workbook(io.BytesIO(raw));s=book.active
    for row in s.iter_rows():
        if str(row[0].value).startswith('310203'):
            row[0].value=row[0].value.replace('310203','3102DB',1)
    s.cell(9,2,'商品期货期权认沽权利方');s.cell(10,2,'期权成本')
    for row in (8,9):
        for col in (5,12):s.cell(row,col,100)
        for col in (8,13):s.cell(row,col,200)
    for row in (16,18):
        for col in (5,8,12,13):s.cell(row,col,1200)
    s.cell(3,11,'单位净值：1.2000');s.cell(20,2,'1.2000');s.cell(21,2,'1.2000')
    s.delete_rows(12,2)
    out=io.BytesIO();book.save(out);result=parse_valuation(name,out.getvalue())
    assert all(c['status']=='passed' for c in result['checks']),result['checks']
    assert len(result['holdings'])==1
    assert result['holdings'][0]['category']=='期权'
    assert result['holdings'][0]['market_value']=='200'
