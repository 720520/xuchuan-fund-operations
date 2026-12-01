import io

import pytest
from openpyxl import load_workbook

from app.valuation_parser import parse_valuation
from test_valuations import workbook


PRODUCT = {'code': 'REVIEW', 'name': '解析复核产品'}


def edited(edit):
    book = load_workbook(io.BytesIO(workbook(PRODUCT)))
    edit(book.active)
    output = io.BytesIO(); book.save(output)
    return output.getvalue()


def test_no_blank_separator_does_not_drop_first_account():
    content = edited(lambda sheet: sheet.delete_rows(7))
    result = parse_valuation('资产估值表.xlsx', content)
    assert result['accounts'][0]['code'] == '1002'
    assert all(c['status'] == 'passed' for c in result['checks'])


@pytest.mark.parametrize('label,column,value', [
    ('今日单位净值', 2, '100%'), ('实收资本', 5, '129000%'),
    ('1002', 12, True), ('1002', 12, '100000%'),
])
def test_amounts_and_units_reject_percent_or_boolean(label, column, value):
    def edit(sheet):
        row = next(row for row in sheet if row[0].value == label)
        sheet.cell(row[0].row, column, value)
    with pytest.raises(ValueError, match='百分比|布尔'):
        parse_valuation('资产估值表.xlsx', edited(edit))


def test_percent_return_and_weight_remain_supported():
    def edit(sheet):
        sheet.append(['日净值增长率', '0.25%'])
        sheet.cell(8, 13, '50%')
    parsed = parse_valuation('资产估值表.xlsx', edited(edit))
    assert parsed['summary']['daily_return'] == '0.0025'
    assert parsed['accounts'][0]['weight'] == '0.5'


def add_class(sheet, *, missing=False, mismatched=False, nav='1'):
    for kind, col, amount in [('资产净值', 12, 1290), ('实收资本', 5, 1290),
                              ('今日单位净值', 2, nav), ('累计单位净值', 2, '1')]:
        if missing and kind == '今日单位净值':
            continue
        name = 'B类' if mismatched and kind == '今日单位净值' else 'A类'
        cells = [None] * 17
        cells[0] = f'－－{kind}其中[A][{name}]'; cells[col-1] = amount
        sheet.append(cells)


@pytest.mark.parametrize('missing,mismatched', [(True, False), (False, True)])
def test_class_mapping_and_required_nav_fields(missing, mismatched):
    with pytest.raises(ValueError, match='份额'):
        parse_valuation('资产估值表.xlsx', edited(lambda s: add_class(s, missing=missing, mismatched=mismatched)))


def test_class_nav_must_agree_with_its_own_assets_and_units():
    result = parse_valuation('资产估值表.xlsx', edited(lambda s: add_class(s, nav='2')))
    assert next(c for c in result['checks'] if c['key'] == 'class_nav_A')['status'] == 'failed'


@pytest.mark.parametrize('kind', ['unknown_prefix', 'missing_quantity', 'missing_market'])
def test_unrecognized_investment_is_not_silently_reported_as_no_holdings(kind):
    def edit(sheet):
        for row in sheet:
            label = str(row[0].value or '')
            if kind == 'unknown_prefix' and label.startswith('1102'):
                row[0].value = label.replace('1102', '1103', 1)
            if label.startswith('1102.01.01.'):
                if kind == 'missing_quantity': row[4].value = None
                if kind == 'missing_market': row[11].value = None
    parsed = parse_valuation('资产估值表.xlsx', edited(edit))
    coverage = next(c for c in parsed['checks'] if c['key'] == 'holdings_coverage')
    assert coverage['status'] == 'failed' and len(coverage['errors']) == 1


@pytest.mark.parametrize('prefix', ['--', '——', '－－', '––'])
def test_class_prefix_variants_keep_all_share_facts(prefix):
    def edit(sheet):
        add_class(sheet)
        for row in sheet:
            if str(row[0].value or '').startswith('－－'):
                row[0].value = row[0].value.replace('－－', prefix, 1)
    result = parse_valuation('资产估值表.xlsx', edited(edit))
    assert len(result['classes']) == 1
    assert result['classes'][0]['total_shares'] == '1290'
    assert all(check['status'] == 'passed' for check in result['checks'])


def test_unrecognized_class_labels_do_not_disappear_as_unclassed_product():
    def edit(sheet):
        add_class(sheet)
        for row in sheet:
            if str(row[0].value or '').startswith('－－'):
                row[0].value = row[0].value.replace('[', '【').replace(']', '】')
    with pytest.raises(ValueError, match='份额类别标签尚未识别'):
        parse_valuation('资产估值表.xlsx', edited(edit))


def test_normalized_class_duplicates_are_rejected():
    def edit(sheet):
        add_class(sheet)
        sheet.append(['--今日单位净值其中[A][A类]', '1'])
    with pytest.raises(ValueError, match='重复科目或汇总标签'):
        parse_valuation('资产估值表.xlsx', edited(edit))


@pytest.mark.parametrize('label', ['昨日单位净值', '期初单位净值', '周初单位净值', '月初单位净值', '年初单位净值', '累计净值增长率'])
def test_historical_class_nav_is_not_mistaken_for_current_class_nav(label):
    def edit(sheet):
        add_class(sheet)
        sheet.append([f'－－{label}其中[A][A类]', '0.8'])
    parsed = parse_valuation('资产估值表.xlsx', edited(edit))
    assert parsed['classes'][0]['unit_nav'] == '1'
    assert all(c['status'] == 'passed' for c in parsed['checks'])


@pytest.mark.parametrize('code', ['11020101600000', None])
def test_unrecognized_or_missing_account_codes_cannot_silently_drop_rows(code):
    def edit(sheet):
        sheet.append([code, '新增投资明细', 'CNY', 1, 5, None, None, 100, None, 20, None, 100])
    with pytest.raises(ValueError, match='科目编码尚未识别|科目代码缺失'):
        parse_valuation('资产估值表.xlsx', edited(edit))


@pytest.mark.parametrize(('word', 'direction'), [('多头', '买方'), ('空头', '卖方'),
    ('权利仓', '买方'), ('义务仓', '卖方'), ('未知', None), ('买方卖方', None)])
def test_derivative_direction_must_be_unambiguous(word, direction):
    def edit(sheet):
        for row in sheet:
            if row[0].value == '3102.21':
                row[1].value = f'上期所_投机_{word}_商品期货'
    parsed = parse_valuation('资产估值表.xlsx', edited(edit))
    holding = next(h for h in parsed['holdings'] if h['category'] == '期货')
    coverage = next(c for c in parsed['checks'] if c['key'] == 'holdings_coverage')
    assert holding['direction'] == direction
    assert coverage['status'] == ('passed' if direction else 'failed')


def test_changed_direction_interpretation_does_not_reuse_old_fingerprint(monkeypatch):
    def edit(sheet):
        for row in sheet:
            if row[0].value == '3102.21':
                row[1].value = '上期所_投机_多头_商品期货'
    content = edited(edit)
    current = parse_valuation('资产估值表.xlsx', content)
    monkeypatch.setattr('app.valuation_parser.derivative_direction', lambda _: None)
    prior = parse_valuation('资产估值表.xlsx', content)
    assert current['accounts'] == prior['accounts']
    assert current['summary'] == prior['summary']
    assert current['fingerprint'] != prior['fingerprint']
