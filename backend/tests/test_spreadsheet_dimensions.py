"""Cached XLSX dimensions must neither truncate data nor bypass limits."""

import io
import re
import zipfile

import pytest
from openpyxl import Workbook

from app.document_preview import _spreadsheet
from app.parsing import extract_tables
from app.valuation_parser import parse_valuation
from test_valuation_templates import statement


def with_dimension(content, ref):
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as source:
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
            for item in source.infolist():
                data = source.read(item.filename)
                if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", item.filename):
                    replacement = b'' if ref is None else f'<dimension ref="{ref}"/>'.encode()
                    data, count = re.subn(rb'<dimension\b[^>]*/>', replacement, data)
                    assert count == 1
                target.writestr(item, data)
    return output.getvalue()


def workbook_at(row, column=14, sheets=1):
    book = Workbook()
    for index in range(sheets):
        sheet = book.active if index == 0 else book.create_sheet()
        sheet['A1'] = '估值表'
        sheet.cell(row, 1, '基金资产净值:')
        sheet.cell(row, column, 123456.78)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


@pytest.mark.parametrize('last_row', [20, 79, 524, 1200])
@pytest.mark.parametrize('dimension', ['A1:K79', 'A1:XFD1048576', None])
def test_reads_actual_dynamic_extent_and_preserves_coordinates(last_row, dimension):
    tables = list(extract_tables('估值表.xlsx', with_dimension(workbook_at(last_row), dimension)))
    name, rows = tables[0]
    assert name == 'Sheet'
    assert len(rows) == last_row
    assert all(len(row) == 14 for row in rows)
    assert rows[0][0] == '估值表'
    assert rows[1] == (None,) * 14
    assert rows[-1][0] == '基金资产净值:'
    assert rows[-1][13] == 123456.78


@pytest.mark.parametrize('vendor', ['htsc', 'cmschina'])
def test_valuation_result_is_identical_with_understated_dimension(vendor):
    filename, content = statement(vendor)
    expected = parse_valuation(filename, content)
    assert all(check['status'] == 'passed' for check in expected['checks'])
    assert parse_valuation(filename, with_dimension(content, 'A1:B8')) == expected


@pytest.mark.parametrize(('row', 'column', 'sheets', 'limit', 'message'), [
    (11, 14, 1, 10, '工作簿总行数超限'),
    (2, 201, 1, 10, '工作表超出行列限制'),
    (6, 14, 2, 10, '工作簿总行数超限'),
])
def test_actual_extent_cannot_bypass_limits(row, column, sheets, limit, message):
    content = with_dimension(workbook_at(row, column, sheets), 'A1')
    with pytest.raises(ValueError, match=message):
        list(extract_tables('估值表.xlsx', content, max_rows=limit))


def test_actual_extent_at_limits_is_accepted():
    content = with_dimension(workbook_at(10, 200), 'A1')
    rows = list(extract_tables('估值表.xlsx', content, max_rows=10))[0][1]
    assert len(rows) == 10 and len(rows[-1]) == 200
    assert rows[-1][-1] == 123456.78


def test_preview_reads_beyond_cached_extent():
    content = with_dimension(workbook_at(100), 'A1:K79')
    html, truncated = _spreadsheet('估值表.xlsx', content)
    assert '基金资产净值:' in html and '123456.78' in html
    assert not truncated


@pytest.mark.parametrize(('row', 'column'), [(201, 14), (2, 41)])
def test_preview_still_reports_its_own_truncation(row, column):
    content = with_dimension(workbook_at(row, column), 'A1')
    html, truncated = _spreadsheet('估值表.xlsx', content)
    assert truncated
    assert '123456.78' not in html
