"""ETF auxiliary gains must be proved, never blindly removed from the ledger."""
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app import valuation_ebscn
from app.models import Document, DocumentMaterial, MailItem, NavRecord, ParseJob, User, ValuationImport, ValuationSelection, ValuationSnapshot
from app.services import archive
from app.valuation_parser import parse_valuation
from app.valuations import process_valuation_document, processing_allowed, run_valuation_imports
from app.worker import parse_one
from conftest import login
from test_valuation_ebscn import statement


def etf_statement(gain=-10, change=None):
    filename, raw = statement()
    book = load_workbook(io.BytesIO(raw))
    sheet = book.active
    for row, code, name in [
        (8, '1105', '基金投资'), (9, '110503', 'ETF基金'),
        (10, '11050301', 'ETF基金成本'), (11, '11050301159502', '测试ETF'),
    ]:
        for col, value in {1: code, 2: name, 3: 10, 4: (100-gain)/10,
                           5: 100-gain, 10: gain}.items():
            sheet.cell(row, col, value)
    sheet.append(['11050399', 'ETF基金估值增值', None, None, gain, None, None, gain])
    if change:
        change(sheet)
    out = io.BytesIO()
    book.save(out)
    return filename, out.getvalue()


@pytest.mark.parametrize('gain', [-10, 10, 0])
def test_proven_etf_reference_keeps_original_amounts_and_only_one_position(gain):
    p = parse_valuation(*etf_statement(gain))
    assert all(c['status'] == 'passed' for c in p['checks'])
    reference = next(a for a in p['accounts'] if a['code'] == '1105.03.99')
    assert reference['ledger_role'] == 'valuation_reference'
    assert reference['market_value'] == reference['cost'] == str(gain)
    assert reference['quantity'] is None
    assert len(p['holdings']) == 1
    assert p['holdings'][0]['code'] == '1105.03.01.159502'
    assert p['summary']['net_assets'] == '1090'


@pytest.mark.parametrize('problem', [
    'reference_amount', 'reference_cost', 'reference_quantity', 'reference_gain',
    'reference_name', 'reference_child', 'missing_reference_amount',
    'position_cost', 'position_gain', 'position_quantity', 'missing_leaf_cost',
    'group_cost', 'group_quantity', 'leaf_gain', 'extra_group',
])
def test_etf_reference_does_not_hide_real_errors_or_unknown_structures(problem):
    def change(s):
        r = s.max_row
        edits = {
            'reference_amount': (r, 8, -9), 'reference_cost': (r, 5, -9),
            'reference_quantity': (r, 3, 1), 'reference_gain': (r, 10, 1),
            'reference_name': (r, 2, '其他投资'), 'missing_reference_amount': (r, 8, None),
            'position_cost': (10, 5, 109), 'position_gain': (10, 10, -9),
            'position_quantity': (10, 3, 11), 'missing_leaf_cost': (11, 5, None),
            'group_cost': (9, 5, 109), 'group_quantity': (9, 3, 11),
            'leaf_gain': (11, 10, -9),
        }
        if problem in edits:
            row, col, value = edits[problem]
            s.cell(row, col).value = value
        else:
            code = '11050399159502' if problem == 'reference_child' else '11050302'
            s.append([code, '未适配科目', None, None, 0, None, None, 0])
    p = parse_valuation(*etf_statement(change=change))
    assert next(c for c in p['checks'] if c['key'] == 'ebscn_etf_reference')['status'] == 'failed'
    if problem not in {'reference_child', 'missing_reference_amount'}:
        assert next(c for c in p['checks'] if c['key'] == 'holdings_coverage')['status'] == 'failed'
    assert not any(a.get('ledger_role') == 'valuation_reference' for a in p['accounts'])


def test_multiple_etfs_are_reconciled_individually_and_in_total():
    def split(s):
        for col, value in {3: 4, 5: 44, 8: 40, 10: -4}.items():
            s.cell(11, col, value)
        s.append(['11050301159503', '另一ETF', 6, 11, 66, None, 10, 60, None, -6])
    p = parse_valuation(*etf_statement(change=split))
    assert all(c['status'] == 'passed' for c in p['checks'])
    assert len(p['holdings']) == 2


def test_new_rule_changes_fingerprint_only_when_reference_is_proven(monkeypatch):
    filename, raw = etf_statement()
    updated = parse_valuation(filename, raw)
    plain = parse_valuation(*statement())
    monkeypatch.setattr(valuation_ebscn, 'validate_etf_reference', lambda accounts: None)
    legacy = parse_valuation(filename, raw)
    assert updated['fingerprint'] != legacy['fingerprint']
    assert updated['summary'] == legacy['summary']
    assert updated['holdings'] == legacy['holdings']
    assert parse_valuation(*statement())['fingerprint'] == plain['fingerprint']


@pytest.mark.parametrize('disposition', [None, 'notification', 'duplicate', 'archive'])
def test_reparse_preserves_old_snapshot_requires_selection_and_is_idempotent(env, monkeypatch, disposition):
    app, client, ids = env
    login(client)
    product = client.post(f"/api/managers/{ids['a']}/products", json={
        'code': 'STEST1', 'name': '光大测试产品', 'shares': ['总', 'A类', 'B类'],
    }).json()
    filename, raw = etf_statement()
    with monkeypatch.context() as old:
        old.setattr(valuation_ebscn, 'validate_etf_reference', lambda accounts: None)
        with app.state.factory.begin() as db:
            package_id = None
            if disposition:
                parent = archive(db, app.state.settings, ids['a'], '通知.eml', b'notice', 'email')
                package = archive(db, app.state.settings, ids['a'], '估值.zip', b'package', 'email', parent_id=parent.id)
                parent_id, package_id = parent.id, package.id
            doc = archive(db, app.state.settings, ids['a'], filename, raw, 'email', parent_id=package_id)
            document_id = doc.id
            job = process_valuation_document(db, app.state.settings, doc)
            old_id = job.snapshot_id
            old_payload = db.get(ValuationSnapshot, old_id).payload
            assert job.status == 'needs_review'
    if disposition:
        with app.state.factory.begin() as db:
            db.add(MailItem(manager_id=ids['a'], document_id=parent_id, title='重复估值',
                category='notification', handling_mode='archive', classification_source='manual'))
            sibling = archive(db, app.state.settings, ids['a'], '其他估值表.xlsx', b'other', 'email', parent_id=package_id)
            sibling_id = sibling.id
            db.add(ParseJob(manager_id=ids['a'], document_id=sibling.id, status='skipped', result={'mail_disposition': disposition}))
            parse_job = db.scalar(select(ParseJob).where(ParseJob.document_id == document_id))
            parse_job.status, parse_job.result = 'skipped', {'mail_disposition': disposition, 'skip_reason': '邮件已停止处理'}
        run_valuation_imports(app.state.factory, app.state.settings)
    path = f"/api/products/{product['id']}/valuations/2026-11-24"
    detail = client.get(path).json()
    assert detail['primary_document_id'] == document_id
    assert detail['source_parse_status'] == ('skipped' if disposition else 'review')
    response = client.post(f"/api/documents/{detail['primary_document_id']}/reparse")
    assert response.status_code == 200, response.text
    request_id = response.json()['request_id']
    assert client.post(f'/api/documents/{document_id}/reparse').json()['request_id'] == request_id
    run_valuation_imports(app.state.factory, app.state.settings)
    assert client.get(path).json()['source_parse_status'] == 'queued'
    assert parse_one(app.state.factory, app.state.settings)
    with app.state.factory.begin() as db:
        job = db.get(ValuationImport, document_id)
        new_id = job.snapshot_id
        assert job.status == 'succeeded' and new_id != old_id
        assert db.get(ValuationSnapshot, old_id).payload == old_payload
        selection = db.get(ValuationSelection, (product['id'], '2026-11-24'))
        assert selection.status == 'conflict' and selection.snapshot_id is None
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 0
        if disposition:
            assert db.scalar(select(ParseJob).where(ParseJob.document_id == sibling_id)).status == 'skipped'
            mail = db.scalar(select(MailItem).where(MailItem.document_id == parent_id))
            assert (mail.category, mail.handling_mode, mail.classification_source) == ('notification', 'archive', 'manual')
            assert not processing_allowed(db, db.get(Document, document_id))
            assert not processing_allowed(db, db.get(Document, document_id), manual_reparse=True)
    detail = client.get(path).json()
    assert detail['snapshot_id'] == new_id and detail['valid']
    result = client.get(f'/api/documents/{document_id}/reparse').json()
    assert result['request_id'] == request_id and result['snapshot_id'] == new_id
    assert result['valid'] and not result['reused']
    with app.state.factory.begin() as db:
        job = db.scalar(select(ParseJob).where(ParseJob.document_id == document_id))
        assert job.result['manual_reparse']['pending'] is False
        # Requeueing by another workflow must not resurrect a consumed exception.
        job.status = 'queued'
        db.flush()
        assert not processing_allowed(db, db.get(Document, document_id), manual_reparse=True)
        job.status = 'completed'
    # The preserved old snapshot has no current import sources, but its original
    # remains available to the reparse action and exposes the completed job.
    old_detail = client.get(path, params={'snapshot_id': old_id}).json()
    assert old_detail['snapshot_id'] == old_id and old_detail['sources'] == []
    assert old_detail['primary_document_id'] == document_id
    assert old_detail['source_parse_status'] == 'completed'
    selected = client.post(path+'/select', json={
        'snapshot_id': new_id, 'revision': detail['revision'], 'reason': '核对原件，修复辅助估值重复加总',
    })
    assert selected.status_code == 200, selected.text
    assert client.post(f'/api/documents/{document_id}/reparse').status_code == 200
    assert parse_one(app.state.factory, app.state.settings)
    assert client.get(f'/api/documents/{document_id}/reparse').json()['reused']
    with app.state.factory.begin() as db:
        job = db.get(ValuationImport, document_id)
        assert job.snapshot_id == new_id
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot)) == 2
        assert db.get(ValuationSelection, (product['id'], '2026-11-24')).status == 'ready'
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 1


@pytest.mark.parametrize('stop', ['actor', 'material'])
def test_manual_reparse_rechecks_actor_access_and_reports_skip(env, stop):
    app, client, ids = env
    login(client)
    client.post(f"/api/managers/{ids['a']}/products", json={
        'code': 'STEST1', 'name': '光大测试产品', 'shares': ['总', 'A类', 'B类'],
    })
    filename, raw = etf_statement()
    with app.state.factory.begin() as db:
        doc = archive(db, app.state.settings, ids['a'], filename, raw, 'email')
        document_id = doc.id
        process_valuation_document(db, app.state.settings, doc)
    assert client.post(f'/api/documents/{document_id}/reparse').status_code == 200
    with app.state.factory.begin() as db:
        if stop == 'actor':
            db.get(User, ids['ops']).active = False
        else:
            material = db.get(DocumentMaterial, document_id)
            if not material:
                material = DocumentMaterial(document_id=document_id, manager_id=ids['a'])
                db.add(material)
            material.category = 'other'
    assert parse_one(app.state.factory, app.state.settings)
    login(client, 'colleague')
    result = client.get(f'/api/documents/{document_id}/reparse').json()
    assert result['status'] == 'skipped' and '权限' in result['message']
    assert result['snapshot_id'] is None
    login(client, 'outsider')
    assert client.post(f'/api/documents/{document_id}/reparse').status_code == 403
    assert client.get(f'/api/documents/{document_id}/reparse').status_code == 403
    login(client, 'fund')
    assert client.post(f'/api/documents/{document_id}/reparse').status_code == 403


def test_manual_reparse_failure_has_no_stale_result_and_retry_needs_adoption(env, monkeypatch):
    app, client, ids = env
    login(client)
    product = client.post(f"/api/managers/{ids['a']}/products", json={
        'code': 'STEST1', 'name': '光大测试产品', 'shares': ['总', 'A类', 'B类'],
    }).json()
    filename, raw = etf_statement()
    with app.state.factory.begin() as db:
        doc = archive(db, app.state.settings, ids['a'], filename, raw, 'email')
        document_id = doc.id
        db.add(ParseJob(manager_id=ids['a'], document_id=doc.id, status='review', result={'errors': [{'reason': '旧规则无法识别'}]}))
    assert client.post(f'/api/documents/{document_id}/reparse').status_code == 200
    with monkeypatch.context() as broken:
        def fail(*args, **kwargs):
            raise ValueError('原件校验失败')
        broken.setattr('app.valuations.read_verified', fail)
        assert parse_one(app.state.factory, app.state.settings)
    failure = client.get(f'/api/documents/{document_id}/reparse').json()
    assert failure['status'] == 'review' and failure['snapshot_id'] is None
    assert failure['message'] == '原件校验失败'
    assert client.post(f'/api/documents/{document_id}/reparse').status_code == 200
    assert parse_one(app.state.factory, app.state.settings)
    detail = client.get(f"/api/products/{product['id']}/valuations/2026-11-24").json()
    assert detail['valid'] and detail['active_snapshot_id'] is None
    assert detail['status'] == 'conflict'
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 0
