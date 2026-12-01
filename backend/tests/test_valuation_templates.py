import io

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select

from app.models import Document, ExceptionTask, MailItem, ParseJob, Product, ValuationImport, ValuationSnapshot
from app.services import archive
from app.valuation_parser import parse_valuation
from app.valuations import run_valuation_imports
from app.worker import parse_one
from conftest import login


def statement(vendor, code='NEW001', name='新托管测试产品', day='2026-11-20'):
    b=Workbook();s=b.active
    stamp=day.replace('-','')
    if vendor=='htsc':
        filename=f'华泰证券_估值表_{code}_{name}_{stamp}_四级科目.xlsx'
        s.append([f'{code}_{name}_产品估值表_日报_{stamp}']);s.append([])
        s.append([f'华泰证券股份有限公司__{name}__专用表'])
        s.append(['日期：'+day])
        s.append(['科目代码','科目名称','币种','汇率','数量','单位成本','成本','','成本占比','行情','市值','','市值占比','估值增值','','停牌信息'])
        s.append(['','','','','','','原币','本币','','','原币','本币','','原币','本币',''])
        s.append([])
        def account(code,name,market,qty=None,cost=90):
            s.append([code,name,'CNY',1,qty,9,888,cost,0.1,10,999,market,0.2,777,10,'正常交易'])
    else:
        filename=f'{code}{name}委托资产资产估值表{stamp}.xlsx'
        s.append([f'{code}{name}委托资产资产估值表{stamp}']);s.append([])
        s.append([f'招商证券股份有限公司_{name}_专用表']);s.append(['日期：'+day])
        s.append(['科目代码','科目名称','币种','汇率','数量','单位成本','成本-本币','成本占比','行情','市值-本币','市值占比','估值增值-本币','停牌信息','权益信息'])
        s.append(['科目代码','科目名称','币种','汇率','数量','单位成本','成本','成本占比','行情','市值','市值占比','估值增值','停牌信息','权益信息'])
        s.append(['','','','','','','本币','','','本币','','本币','',''])
        s.append([])
        def account(code,name,market,qty=None,cost=90):
            s.append([code,name,'CNY',1,qty,9,cost,0.1,10,market,0.2,10,'正常交易',''])
    account('1002','银行存款',1000)
    for code in ['1102','1102.01','1102.01.01','1102.01.01.600000 SH']:
        account(code,'测试股票',100,10 if code.endswith('SH') else None)
    account('2206','应付管理费',10)
    account('资产合计','',1100);account('负债合计','',10);account('资产净值','',1090)
    account('实收资本','',1000,1000)
    account('－－资产净值其中[A][A类]','',1090)
    account('－－实收资本其中[A][A类]','',1000,1000)
    s.append(['单位净值',1.09]);s.append(['累计单位净值',1.19])
    s.append(['－－单位净值其中[A][A类]',1.09]);s.append(['－－累计单位净值其中[A][A类]',1.19])
    out=io.BytesIO();b.save(out)
    return filename,out.getvalue()


@pytest.mark.parametrize('vendor',['htsc','cmschina'])
def test_verified_layout_extracts_local_amounts_and_preserves_rows(vendor):
    filename,raw=statement(vendor)
    p=parse_valuation(filename,raw)
    assert p['product_code']=='NEW001' and p['valuation_date']=='2026-11-20'
    assert p['parser_version']==vendor+'-ledger:1'
    assert p['summary']['net_assets']=='1090' and p['summary']['unit_nav']=='1.09'
    assert p['classes'][0]['unit_nav']=='1.09'
    holding=p['holdings'][0]
    assert (holding['cost'],holding['market_value'],holding['quantity'],holding['valuation_gain'])==('90','100','10','10')
    assert holding['row']==(12 if vendor=='htsc' else 13)
    assert all(c['status']=='passed' for c in p['checks'])


@pytest.mark.parametrize('vendor',['htsc','cmschina'])
@pytest.mark.parametrize('problem',['currency','custodian','date','wrong_column','duplicate_summary','missing_summary'])
def test_changed_or_incomplete_templates_fail_closed(vendor,problem):
    filename,raw=statement(vendor);book=load_workbook(io.BytesIO(raw));s=book.active
    if problem=='currency':s.cell(6 if vendor=='htsc' else 7,8 if vendor=='htsc' else 7,'原币')
    if problem=='custodian':s.cell(3,1,'另一托管机构_专用表')
    if problem=='date':s.cell(4,1,'日期：2026-11-19')
    if problem=='wrong_column':s.cell(5,11 if vendor=='htsc' else 10,'行情')
    if problem=='duplicate_summary':s.append(['单位净值',1.2])
    if problem=='missing_summary':
        row=next(r[0].row for r in s if r[0].value=='负债合计');s.delete_rows(row)
    out=io.BytesIO();book.save(out)
    with pytest.raises(ValueError):parse_valuation(filename,out.getvalue())


@pytest.mark.parametrize('vendor',['htsc','cmschina'])
def test_filename_must_agree_with_workbook(vendor):
    filename,raw=statement(vendor)
    for wrong in [filename.replace('NEW001','WRONG1'),filename.replace('20261120','20261119'),filename.replace('新托管测试产品','其他产品')]:
        with pytest.raises(ValueError,match='附件名称'):parse_valuation(wrong,raw)


def incoming(env,day,manual=False):
    app,_,ids=env;filename,raw=statement('htsc',day=day)
    with app.state.factory.begin() as db:
        parent=archive(db,app.state.settings,ids['a'],day+'.eml',day.encode(),'email')
        db.add(MailItem(manager_id=ids['a'],document_id=parent.id,title='估值报告及风险提示',
                       category='risk_monitoring',handling_mode='task',classification_source='manual' if manual else 'rule'))
        doc=archive(db,app.state.settings,ids['a'],filename,raw,'email',parent_id=parent.id)
        return doc.id


def test_risk_mail_valuation_generates_registration_and_resumes_after_confirmation(env):
    app,client,ids=env;login(client)
    first=incoming(env,'2026-11-20');second=incoming(env,'2026-11-19')
    run_valuation_imports(app.state.factory,app.state.settings)
    groups=client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items']
    assert len(groups)==1 and groups[0]['source_count']==2
    assert groups[0]['candidate']['product_code']=='NEW001'
    tasks=client.get(f"/api/managers/{ids['a']}/tasks").json()
    registration=[t for t in tasks if t['payload'].get('next_action')=='register_product']
    assert len(registration)==2
    assert all(t['product_name']=='新托管测试产品' and t['valuation_date'] for t in registration)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Product))==0
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot))==0
        assert db.scalar(select(ParseJob).where(ParseJob.document_id==first)).result['parser_version']=='htsc-ledger:1'
    response=client.post(f'/api/documents/{first}/confirm-product',json={
        'code':'NEW001','name':'新托管测试产品','shares':['总','A类']})
    assert response.status_code==201,response.text
    assert response.json()['requeued_documents']==2
    # Manual reparse must work even when the parent mail also contains a risk alert.
    assert parse_one(app.state.factory,app.state.settings)
    run_valuation_imports(app.state.factory,app.state.settings)
    with app.state.factory() as db:
        assert all(db.get(ValuationImport,id).status=='succeeded' for id in [first,second])
        assert not db.scalar(select(ExceptionTask).where(ExceptionTask.status!='resolved'))
    assert client.get(f"/api/managers/{ids['a']}/product-candidates").json()['items']==[]


def test_manually_excluded_risk_mail_stays_excluded(env):
    app,_,_=env;document=incoming(env,'2026-11-20',manual=True)
    run_valuation_imports(app.state.factory,app.state.settings)
    with app.state.factory() as db:assert db.get(ValuationImport,document) is None


def test_truncated_shenwan_statement_requests_complete_original():
    book=Workbook();sheet=book.active
    sheet.append(['估值表'])
    sheet.append(['申万宏源证券有限公司___测试产品___专用表'])
    sheet.append(['估值日期：2026-11-24'])
    sheet.append(['科目代码','科目名称','数量','单位成本','成本','成本占净值(%)','市价','市值','市值占净值(%)','估值增值','停牌信息'])
    sheet.append(['1002','银行存款',0,0,100,100,0,100,100,0,''])
    sheet.append(['31020501','期货明细',1,1,1,1,1,1,1,0,''])
    out=io.BytesIO();book.save(out)
    with pytest.raises(ValueError,match='缺少必需汇总项.*资产净值.*请提供完整估值表'):
        parse_valuation('测试产品2026-11-24资产估值表.xlsx',out.getvalue())
