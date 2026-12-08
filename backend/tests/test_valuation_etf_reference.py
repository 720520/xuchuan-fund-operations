"""ETF auxiliary gains must be proved, never blindly removed from the ledger."""
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app import valuation_ebscn
from app.models import Document, NavRecord, ValuationSelection, ValuationSnapshot
from app.services import archive
from app.valuation_parser import parse_valuation
from app.valuations import process_valuation_document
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


def test_reparse_preserves_old_snapshot_requires_selection_and_is_idempotent(env, monkeypatch):
    app, client, ids = env
    login(client)
    product = client.post(f"/api/managers/{ids['a']}/products", json={
        'code': 'STEST1', 'name': '光大测试产品', 'shares': ['总', 'A类', 'B类'],
    }).json()
    filename, raw = etf_statement()
    with monkeypatch.context() as old:
        old.setattr(valuation_ebscn, 'validate_etf_reference', lambda accounts: None)
        with app.state.factory.begin() as db:
            doc = archive(db, app.state.settings, ids['a'], filename, raw, 'email')
            document_id = doc.id
            job = process_valuation_document(db, app.state.settings, doc)
            old_id = job.snapshot_id
            old_payload = db.get(ValuationSnapshot, old_id).payload
            assert job.status == 'needs_review'
    path = f"/api/products/{product['id']}/valuations/2026-11-24"
    detail = client.get(path).json()
    assert detail['primary_document_id'] == document_id
    assert detail['source_parse_status'] == 'review'
    response = client.post(f"/api/documents/{detail['primary_document_id']}/reparse")
    assert response.status_code == 200, response.text
    assert client.get(path).json()['source_parse_status'] == 'queued'
    assert parse_one(app.state.factory, app.state.settings)
    with app.state.factory.begin() as db:
        from app.models import ValuationImport
        job = db.get(ValuationImport, document_id)
        new_id = job.snapshot_id
        assert job.status == 'succeeded' and new_id != old_id
        assert db.get(ValuationSnapshot, old_id).payload == old_payload
        selection = db.get(ValuationSelection, (product['id'], '2026-11-24'))
        assert selection.status == 'conflict' and selection.snapshot_id is None
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 0
    detail = client.get(path).json()
    # The preserved old snapshot has no current import sources, but its original
    # remains available to the reparse action and exposes the completed job.
    assert detail['snapshot_id'] == old_id and detail['sources'] == []
    assert detail['primary_document_id'] == document_id
    assert detail['source_parse_status'] == 'completed'
    selected = client.post(path+'/select', json={
        'snapshot_id': new_id, 'revision': detail['revision'], 'reason': '核对原件，修复辅助估值重复加总',
    })
    assert selected.status_code == 200, selected.text
    with app.state.factory.begin() as db:
        job = process_valuation_document(db, app.state.settings, db.get(Document, document_id), retry=True)
        assert job.snapshot_id == new_id
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot)) == 2
        assert db.get(ValuationSelection, (product['id'], '2026-11-24')).status == 'ready'
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 1
