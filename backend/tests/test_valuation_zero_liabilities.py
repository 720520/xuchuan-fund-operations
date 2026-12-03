import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app.models import Document, ExceptionTask, NavRecord, ParseJob, ValuationImport, ValuationSnapshot
from app.valuation_parser import parse_valuation
from app.valuations import process_valuation_document, run_valuation_imports
from conftest import login, product
from test_valuations import put_file, workbook


def zero_statement(p=None, edit=None):
    p = p or {'code': 'ZERO', 'name': '零负债测试产品'}
    book = load_workbook(io.BytesIO(workbook(p)))
    sheet = book.active
    sheet.delete_rows(8, sheet.max_row)
    def row(label, name, amount, quantity=None):
        sheet.append([label, name, 'CNY', 1, quantity, None, amount, amount, None, None, amount, amount])
    row('1002', '银行存款', 11000076.39)
    row('1002.01', '本金', 11000000)
    row('1002.01.01', '存款本金', 11000000)
    row('1002.21', '应计利息', 76.39)
    row('1002.21.01', '存款利息', 76.39)
    row('实收资本', '', 11000000, 11000000)
    row('资产合计', '', 11000076.39)
    row('资产净值', '', 11000076.39)
    sheet.append(['今日单位净值', '1.0000'])
    sheet.append(['累计单位净值', '1.0000'])
    if edit:
        edit(sheet, row)
    output = io.BytesIO(); book.save(output)
    return output.getvalue()


def cell(sheet, label, column):
    return sheet.cell(next(r[0].row for r in sheet if r[0].value == label), column)


def test_omitted_zero_keeps_evidence_without_fabricating_source_row():
    parsed = parse_valuation('资产估值表.xlsx', zero_statement())
    assert parsed['summary']['liabilities'] == '0'
    assert 'liabilities' not in parsed['summary_rows']
    evidence = parsed['summary_derivations']['liabilities']
    assert evidence['source_rows'] == {'assets': 13, 'net_assets': 14, 'asset_accounts': [7], 'liability_accounts': []}
    assert all(c['status'] == 'passed' for c in parsed['checks'])
    assert parsed['holdings'] == []
    shifted = parse_valuation('资产估值表.xlsx', zero_statement(edit=lambda s, _: s.insert_rows(8)))
    assert shifted['fingerprint'] == parsed['fingerprint']
    explicit = parse_valuation('资产估值表.xlsx', zero_statement(edit=lambda s, row: row('负债合计', '', 0)))
    assert explicit['summary'] == parsed['summary']
    assert 'summary_derivations' not in explicit
    assert explicit['fingerprint'] != parsed['fingerprint']


@pytest.mark.parametrize('problem', ['net_mismatch', 'tiny_difference', 'ledger_mismatch', 'blank_top',
                                    'nonzero_liability', 'blank_liability', 'offset_liabilities', 'blank_summary'])
def test_missing_liability_is_never_a_generic_zero_default(problem):
    def edit(sheet, row):
        if problem == 'net_mismatch': cell(sheet, '资产净值', 12).value = 11000070
        if problem == 'tiny_difference': cell(sheet, '资产净值', 12).value = 11000076.389
        if problem == 'ledger_mismatch': cell(sheet, '1002', 12).value = 11000075
        if problem == 'blank_top': cell(sheet, '1002', 12).value = None
        if problem == 'nonzero_liability': row('2206', '应付管理费', 1)
        if problem == 'blank_liability': row('2206', '应付管理费', None)
        if problem == 'offset_liabilities':
            row('2206', '应付管理费', 1); row('2207', '应付托管费', -1)
        if problem == 'blank_summary': row('负债合计', '', None)
    with pytest.raises(ValueError, match='负债合计'):
        parse_valuation('资产估值表.xlsx', zero_statement(edit=edit))


def test_zero_liability_accounts_are_supported_and_other_checks_still_apply():
    parsed = parse_valuation('资产估值表.xlsx', zero_statement(edit=lambda s, row: row('2206', '应付管理费', 0)))
    assert all(c['status'] == 'passed' for c in parsed['checks'])
    def edit(sheet, row):
        cell(sheet, '1002.01.01', 12).value = 10999999
    parsed = parse_valuation('资产估值表.xlsx', zero_statement(edit=edit))
    assert next(c for c in parsed['checks'] if c['key'] == 'hierarchy')['status'] == 'failed'
    with pytest.raises(ValueError, match='今日单位净值'):
        parse_valuation('资产估值表.xlsx', zero_statement(edit=lambda s, _: s.delete_rows(cell(s, '今日单位净值', 1).row)))


def test_retry_resolves_existing_issues_and_preserves_history_nav_boundary(env, monkeypatch):
    app, client, ids = env
    login(client)
    p = product(client, ids['a'], shares=['总'])
    raw = zero_statement(p)
    first, second = put_file(env, p, raw), put_file(env, p, zero_statement(p, lambda s, _: s.insert_rows(8)))
    with monkeypatch.context() as patch:
        def old_parser(*args):
            raise ValueError('缺少必需汇总项：负债合计')
        patch.setattr('app.valuations.parse_valuation', old_parser)
        assert run_valuation_imports(app.state.factory, app.state.settings) == 2
    from dataclasses import replace
    settings = replace(app.state.settings, valuation_nav_auto_from_date='2026-11-12')
    with app.state.factory.begin() as db:
        issue_ids = list(db.scalars(select(ExceptionTask.id)))
        for doc_id in (first, second):
            job = process_valuation_document(db, settings, db.get(Document, doc_id), retry=True)
            assert job.status == 'succeeded' and job.error is None
        for doc_id in (first, second):
            process_valuation_document(db, settings, db.get(Document, doc_id), retry=True)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot)) == 1
        assert db.scalar(select(func.count()).select_from(NavRecord)) == 0
        assert set(db.scalars(select(ExceptionTask.id))) == set(issue_ids)
        assert all(db.get(ExceptionTask, key).status == 'resolved' for key in issue_ids)
        assert all(db.get(ValuationImport, key).status == 'succeeded' for key in (first, second))
        assert all(job.status == 'completed' and not job.result['errors'] for job in db.scalars(select(ParseJob)))
        assert client.get(f"/api/managers/{ids['a']}/processing-reviews?stage=valuation").json()['total'] == 0
