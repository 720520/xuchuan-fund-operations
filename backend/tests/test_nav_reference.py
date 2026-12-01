import io
from email.message import EmailMessage
from zipfile import ZipFile

from openpyxl import Workbook
from sqlalchemy import select, func

from app.exceptions import open_issue
from app.mail_classification import classify
from app.mail_sync import ingest_message
from app.models import (AuditEvent, Document, DocumentMaterial, DocumentMaterialProduct,
                        ExceptionTask, MailItem, NavRecord, ParseJob)
from app.nav import process_document
from app.nav_reference import TITLE, VERSION
from app.parsing import parse
from app.worker import run_once
from conftest import login, product
from test_mail_classification import mailbox


def reference_book(p, *, bad=False, mixed=False):
    book = Workbook(); sheet = book.active
    sheet.append(['客户名称', '基金账号', '估值基准日', '计提方式', '持仓份额',
                  '虚拟业绩报酬', '虚拟净值', '实际净值', '实际累计净值', '产品代码',
                  '未知列' if bad else '产品名称'])
    sheet.append(['测试投资者', 'TEST', '2026-11-17', '测试', 100, 10, 1.1, 1.2, 1.3, p['code'], p['name']])
    if mixed:
        book.create_sheet('未知').append(['不可忽略的其他资料'])
    output = io.BytesIO(); book.save(output)
    return output.getvalue()


def test_reference_archives_without_nav_resolves_once_and_protects_original(env):
    app, client, ids = env; login(client); p = product(client, ids['a'], shares=['总'])
    msg = EmailMessage(); msg['Subject'] = TITLE; msg['From'] = 'Auto-Disclosure@citics.com'
    msg.set_content('虚拟估算参考资料')
    msg.add_attachment(reference_book(p), maintype='application', subtype='octet-stream', filename=TITLE+'.xlsx')
    assert classify(msg).category == 'virtual_nav'
    with app.state.factory.begin() as db:
        root = ingest_message(db, app.state.settings, mailbox(db, ids['a']), '1', 'virtual', msg.as_bytes())
        document = db.scalar(select(Document).where(Document.parent_id == root))
        did = document.id
        issue = open_issue(db, ids['a'], 'parse', 'parse:'+did, {'errors': [{'reason': '旧模板不识别'}]})
        issue_id = issue.id
    run_once(app.state.factory, app.state.settings)
    with app.state.factory.begin() as db:
        job = db.scalar(select(ParseJob).where(ParseJob.document_id == did))
        assert job.status == 'completed' and job.result['parser_version'] == VERSION
        assert job.result['reference']['kind'] == 'virtual_nav'
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 0
        assert db.get(DocumentMaterial, did).sensitivity == 'investor_sensitive'
        assert db.scalar(select(DocumentMaterialProduct).where(DocumentMaterialProduct.document_id == did)).product_id == p['id']
        issue = db.get(ExceptionTask, issue_id)
        assert issue.status == 'resolved' and issue.payload['errors'][0]['reason'] == '旧模板不识别'
        revision = issue.revision
        events = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == 'document.reference_archived'))
        process_document(db, app.state.settings, db.get(Document, did))
        assert issue.revision == revision
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == 'document.reference_archived')) == events
    assert client.get('/api/documents/'+did+'/preview').status_code == 200
    login(client, 'fund')
    assert client.get('/api/documents/'+did+'/preview').status_code == 403
    assert client.get('/api/documents/'+root+'/preview').status_code == 403


def test_unknown_reference_template_sender_and_mixed_workbook_remain_review():
    p = {'code': 'F001', 'name': '测试产品'}
    for raw, context in [(reference_book(p, bad=True), {}), (reference_book(p, mixed=True), {}),
                         (reference_book(p), {'sender_domain': 'example.com'})]:
        result = parse(TITLE+'.xlsx', raw, context=context)
        assert result['errors'] and not result['records'] and not result.get('reference')
    raw = '产品代码,份额类别,估值日期,单位净值\nF001,总,2026-11-17,1.2\n'.encode()
    assert parse('正式净值.csv', raw)['records']
    assert parse(TITLE+'.csv', raw)['errors']
    archive = io.BytesIO()
    with ZipFile(archive, 'w') as z:
        z.writestr(TITLE+'.xlsx', reference_book(p))
    result = parse('附件.zip', archive.getvalue())
    assert result['errors'] and not result['records']
