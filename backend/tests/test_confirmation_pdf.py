"""Synthetic signed-form-style tables: no real investor details in fixtures."""
from io import BytesIO
from decimal import Decimal
import shutil

import pytest
from pypdf import PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                           NameObject, NumberObject, TextStringObject)
from sqlalchemy import func, select

from app.models import (BusinessMatter, InvestorShareEvent, PositionChange,
                        PositionConfirmation, ShareClass)
from app.position_changes import parse_confirmation, run_position_change_checks
from app.confirmation_pdf import VERSION
from test_position_changes import setup, make_change, receipt, detail

pytestmark = pytest.mark.skipif(not shutil.which('pdftotext'), reason='Poppler pdftotext is required')


def table_pdf(**overrides):
    values = dict(product_code='PDF001', investor_name='测试投资者', share_name='前收费',
                  confirmation_date='2026-10-26', business_type='申购', units='117,068.60',
                  amount='100,000.00', business_ref='202610260000123456', status='确认成功') | overrides
    writer = PdfWriter()
    page = writer.add_blank_page(595.32, 841.92)
    cid = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/CIDFontType0'), NameObject('/BaseFont'): NameObject('/SimHei'),
        NameObject('/DW'): NumberObject(500),
        NameObject('/CIDSystemInfo'): DictionaryObject({NameObject('/Registry'): TextStringObject('Adobe'),
            NameObject('/Ordering'): TextStringObject('GB1'), NameObject('/Supplement'): NumberObject(4)})})
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type0'), NameObject('/BaseFont'): NameObject('/SimHei'),
        NameObject('/Encoding'): NameObject('/UniGB-UTF16-H'),
        NameObject('/DescendantFonts'): ArrayObject([writer._add_object(cid)])})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):
        DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
    chunks = []

    def word(x, top, text):
        if text:
            chunks.append(f'BT /F1 8 Tf 1 0 0 1 {x} {841.92-top-8} Tm <{text.encode("utf-16-be").hex()}> Tj ET')

    word(200, 30, '基金交易确认函')
    word(200, 70, 'CITICS')
    if values.get('fund_short_name'):
        word(29, 257, '基金简称')
        word(126, 263, values['fund_short_name'])
    if 'association_code' in values:
        word(371, 232, '协会基金代码')
        word(482, 238, values['association_code'])
    for label, key, x, y, value_x in [
        ('投资人名称', 'investor_name', 209, 106, 298),
        ('基金代码', 'product_code', 371, 208, 482),
        ('业务类型', 'business_type', 209, 257, 298),
        ('确认状态', 'status', 371, 257, 482),
        ('TA确认号', 'business_ref', 209, 281, 298),
        ('确认日期', 'confirmation_date', 209, 306, 298),
        ('确认金额(元)', 'amount', 209, 330, 298),
        ('确认份额', 'units', 209, 357, 298),
        ('份额类别', 'share_name', 29, 379, 126),
    ]:
        word(x, y, label)
        word(value_x, y + 6, values[key])
    for x, y, label, val in [(29, 306, '申请日期', '2026-10-23'),
                            (29, 330, '申请金额(元)', '200,000.00'),
                            (371, 330, '净确认金额(元)', '99,900.00'),
                            (29, 357, '申请份额', '999.00'),
                            (371, 357, '份额余额', values.get('share_balance', '1,999,999.99'))]:
        word(x, y, label)
        word(126 if x == 29 else 482, y + 6, val)
    stream = DecodedStreamObject()
    stream.set_data('\n'.join(chunks).encode())
    page[NameObject('/Contents')] = writer._add_object(stream)
    buf = BytesIO(); writer.write(buf)
    return buf.getvalue()


def test_pdf_reads_confirmed_cells_not_application_balance_or_net_amount():
    record = parse_confirmation('表格确认函.pdf', table_pdf())[0]
    assert record == dict(product_code='PDF001', investor_name='测试投资者', share_name='总份额',
        confirmation_date='2026-10-26', business_type='purchase', units='117068.60', amount='100000.00',
        business_ref='202610260000123456', fee_mode='前收费', share_scope='fund',
        raw_share_name='前收费', share_balance='1999999.99', recognition_version=VERSION,
        custodian_product_code='PDF001')


@pytest.mark.parametrize('overrides', [dict(amount=''), dict(units=''), dict(investor_name=''),
    dict(status='确认失败'), dict(amount='NaN'), dict(units='-12'), dict(confirmation_date='2026-02-30')])
def test_incomplete_or_failed_pdf_is_not_inferred_from_neighbor_cells(overrides):
    with pytest.raises(ValueError):
        parse_confirmation('确认函.pdf', table_pdf(**overrides))


def test_zero_amount_and_explicit_class_preserved():
    record = parse_confirmation('确认函.pdf', table_pdf(amount='0.00', share_name='A类'))[0]
    assert record['amount'] == '0.00' and record['share_name'] == 'A类'
    assert 'share_scope' not in record


def test_old_failed_link_is_reparsed_once_without_creating_business(setup):
    app, client, _, p = setup
    change = make_change(setup)
    doc_id = receipt(setup, suffix='pdf', content=table_pdf(product_code=p['code'],
        investor_name='持仓投资者', business_type='赎回', units='20'))
    with app.state.factory.begin() as db:
        db.add(PositionConfirmation(document_id=doc_id, manager_id=change['manager_id'],
                                   records=[], error='ValueError:需人工关联核对'))
        from app.models import PositionChangeDocument
        db.add(PositionChangeDocument(manager_id=change['manager_id'], change_id=change['id'],
                                      document_id=doc_id, method='manual'))
    run_position_change_checks(app.state.factory, app.state.settings)
    recognized = detail(setup, change)
    assert recognized['documents'][0]['recognized'][0]['amount'] == '100000.00'
    assert recognized['documents'][0]['recognized'][0]['units'] == '20'
    assert recognized['revision'] > change['revision']
    run_position_change_checks(app.state.factory, app.state.settings)
    assert detail(setup, change)['revision'] == recognized['revision']
    with app.state.factory() as db:
        assert db.get(PositionConfirmation, doc_id).error is None
        assert db.get(PositionChange, change['id']).completed_at is None
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 0
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0


def test_pdf_total_cannot_match_a_product_with_multiple_share_classes(setup):
    app, client, _, p = setup
    change = make_change(setup)
    with app.state.factory.begin() as db:
        db.add(ShareClass(manager_id=change['manager_id'], product_id=p['id'], name='A类'))
    doc_id = receipt(setup, suffix='pdf', content=table_pdf(product_code=p['code'],
        investor_name='持仓投资者', business_type='赎回', units='20'))
    run_position_change_checks(app.state.factory, app.state.settings)
    assert detail(setup, change)['documents'] == []
    linked = client.post(f"/api/position-changes/{change['id']}/documents",
        json={'revision': detail(setup, change)['revision'], 'document_id': doc_id})
    assert linked.status_code == 200, linked.text
    assert linked.json()['documents'][0]['recognized'] == []


def test_manual_pdf_link_prefills_and_registers_the_exact_confirmation(setup):
    app, client, _, p = setup
    change = make_change(setup)
    doc_id = receipt(setup, suffix='pdf', content=table_pdf(product_code=p['code'],
        investor_name='持仓投资者', business_type='赎回', units='20'))
    url = f"/api/position-changes/{change['id']}"
    linked = client.post(url + '/documents', json={'revision': change['revision'], 'document_id': doc_id})
    assert linked.status_code == 200, linked.text
    change = linked.json()
    record = change['documents'][0]['recognized'][0]
    payload = dict(revision=change['revision'], business_type=record['business_type'],
                   confirmation_date=record['confirmation_date'], matter_revisions={},
                   transaction=dict(document_id=doc_id, confirmed_shares=record['units'],
                                    confirmed_amount=record['amount'], business_ref=record['business_ref']))
    wrong = payload | {'transaction': payload['transaction'] | {'confirmed_amount': '200000'}}
    assert client.post(url + '/complete', json=wrong).status_code == 422
    response = client.post(url + '/complete', json=payload)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'completed'
    assert Decimal(response.json()['matters'][0]['confirmed_amount']) == Decimal('100000.00')
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0


def test_unavailable_extractor_keeps_manual_review(monkeypatch):
    def unavailable(*args, **kwargs):
        raise FileNotFoundError('pdftotext')
    monkeypatch.setattr('app.confirmation_pdf.subprocess.run', unavailable)
    with pytest.raises(ValueError, match='extraction_unavailable'):
        parse_confirmation('确认函.pdf', table_pdf())


def test_fee_mode_and_short_name_class_are_separate():
    record = parse_confirmation('确认函.pdf', table_pdf(fund_short_name='测试基金1号A', share_balance='0.00'))[0]
    assert record['share_name'] == 'A类'
    assert record['fee_mode'] == record['raw_share_name'] == '前收费'
    assert record['share_class_source'] == 'fund_short_name'
    assert record['share_balance'] == '0.00'
    with pytest.raises(ValueError, match='conflicting_confirmation_share_class'):
        parse_confirmation('确认函.pdf', table_pdf(fund_short_name='测试基金1号A', share_name='B类'))
    for balance in ('', 'NaN', '-1', '0.0000001'):
        with pytest.raises((ValueError, ArithmeticError)):
            parse_confirmation('确认函.pdf', table_pdf(share_balance=balance))


def test_association_code_identifies_product_and_preserves_custodian_code():
    record = parse_confirmation('确认函.pdf', table_pdf(product_code='T00001', association_code='PDF001', fund_short_name='测试1号B'))[0]
    assert record['product_code'] == 'PDF001'
    assert record['custodian_product_code'] == 'T00001'
    assert record['product_code_source'] == 'association_code'
    assert record['share_name'] == 'B类'
    with pytest.raises(ValueError, match='invalid_confirmation_association_code'):
        parse_confirmation('确认函.pdf', table_pdf(association_code=''))


def full_exit(setup, **overrides):
    from test_missing_positions import missing, check
    app, client, _, p = setup
    missing(setup)
    change = check(setup)[0]
    with app.state.factory.begin() as db:
        db.add_all([ShareClass(manager_id=change['manager_id'], product_id=p['id'], name=name) for name in ('A类', 'B类')])
    values = dict(product_code=p['code'], investor_name='持仓投资者', business_type='赎回',
                  units='100', share_balance='0.00', fund_short_name='测试基金1号A') | overrides
    doc = receipt(setup, suffix='pdf', content=table_pdf(**values))
    url = f"/api/position-changes/{change['id']}"
    response = client.post(url + '/documents', json={'revision':change['revision'], 'document_id':doc})
    assert response.status_code == 200, response.text
    return response.json(), doc


def test_explicit_class_full_exit_prefills_total_without_posting_holding(setup):
    from app.models import AuditEvent, InvestorPositionSnapshot
    app, client, _, _ = setup
    change, doc = full_exit(setup)
    record = change['documents'][0]['recognized'][0]
    assert record['share_name'] == 'A类'
    assert '总持仓全部赎回核对' in record['share_match_note']
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 0
        before_count = db.scalar(select(func.count()).select_from(InvestorPositionSnapshot))
    payload = dict(revision=change['revision'], business_type='redemption', confirmation_date='2026-10-26',
                   missing_reason='redeemed', matter_revisions={}, transaction=dict(document_id=doc,
                   confirmed_shares='100', confirmed_amount='100000', business_ref=record['business_ref']))
    response = client.post(f"/api/position-changes/{change['id']}/complete", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()['share_name'] == '总'
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0
        assert db.scalar(select(func.count()).select_from(InvestorPositionSnapshot)) == before_count
        event = db.scalar(select(AuditEvent).where(AuditEvent.action == 'position_change.trade_registered'))
        assert event.details['confirmation_share_evidence']['share_name'] == 'A类'


@pytest.mark.parametrize('overrides', [dict(units='99'), dict(share_balance='1'),
    dict(confirmation_date='2026-10-22'), dict(confirmation_date='2026-10-27'),
    dict(fund_short_name='测试基金1号C'), dict(business_type='申购'),
    dict(product_code='OTHER'), dict(investor_name='另一投资者')])
def test_total_exit_rejects_partial_outside_interval_or_wrong_identity(setup, overrides):
    change, _ = full_exit(setup, **overrides)
    assert change['documents'][0]['recognized'] == []


def test_total_exit_rejects_positive_class_holdings_and_conflicting_baseline(setup):
    from app.models import InvestorPositionSnapshot
    app, _, _, _ = setup
    change, _ = full_exit(setup)
    with app.state.factory.begin() as db:
        before = db.get(InvestorPositionSnapshot, change['before']['id'])
        share = db.scalar(select(ShareClass).where(ShareClass.product_id == change['product_id'], ShareClass.name == 'B类'))
        extra = InvestorPositionSnapshot(manager_id=before.manager_id, investor_id=before.investor_id,
            product_id=before.product_id, share_id=share.id, as_of_date=before.as_of_date, units=1, created_by=before.created_by)
        db.add(extra)
        db.flush(); extra_id = extra.id
    assert detail(setup, change)['documents'][0]['recognized'] == []
    with app.state.factory.begin() as db:
        # A conflicting total baseline must also block; keep both originals.
        db.get(InvestorPositionSnapshot, extra_id).share_id = change['share_id']
    assert detail(setup, change)['documents'][0]['recognized'] == []


def test_successful_legacy_cache_upgrades_once_and_preserves_pending_review(setup):
    from app.models import AuditEvent
    from app.position_changes import cache_confirmation
    app, _, _, _ = setup
    change, doc = full_exit(setup)
    with app.state.factory.begin() as db:
        cached = db.get(PositionConfirmation, doc)
        old = {k:v for k,v in cached.records[0].items() if k not in ('recognition_version', 'share_class_source', 'fund_short_name', 'share_balance')}
        old.update(share_scope='fund', share_name='总份额')
        cached.records = [old]
    run_position_change_checks(app.state.factory, app.state.settings)
    updated = detail(setup, change)
    assert updated['documents'][0]['recognized'][0]['share_name'] == 'A类'
    assert updated['revision'] > change['revision']
    assert updated['status'] != 'completed'
    run_position_change_checks(app.state.factory, app.state.settings)
    assert detail(setup, change)['revision'] == updated['revision']
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 0
        event = db.scalar(select(AuditEvent).where(AuditEvent.action == 'position_confirmation.recognition_updated'))
        assert event.details['previous_records'][0]['share_name'] == '总份额'


def test_class_receipt_cannot_register_twice_under_total_and_class_scope(setup):
    app, client, ids, p = setup
    change, doc = full_exit(setup)
    record = change['documents'][0]['recognized'][0]
    with app.state.factory.begin() as db:
        share = db.scalar(select(ShareClass).where(ShareClass.product_id == p['id'], ShareClass.name == 'A类'))
        db.add(BusinessMatter(manager_id=ids['a'], product_id=p['id'], investor_id=change['investor_id'],
            share_id=share.id, business_type='redemption', status='confirmed', work_status='completed',
            external_business_ref=record['business_ref'], created_by=ids['ops'], updated_by=ids['ops']))
    payload = dict(revision=change['revision'], business_type='redemption', confirmation_date='2026-10-26',
                   missing_reason='redeemed', matter_revisions={}, transaction=dict(document_id=doc,
                   confirmed_shares='100', confirmed_amount='100000', business_ref=record['business_ref']))
    response = client.post(f"/api/position-changes/{change['id']}/complete", json=payload)
    assert response.status_code == 409, response.text
    assert '其他份额类别' in response.text
    assert detail(setup, change)['status'] != 'completed'
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 1


def test_unattached_old_failure_is_upgraded_and_completed_only_cache_is_preserved(setup):
    app, client, _, p = setup
    change = make_change(setup)
    doc = receipt(setup, suffix='pdf', content=table_pdf(product_code=p['code'],
        investor_name='持仓投资者', business_type='赎回', units='20'))
    with app.state.factory.begin() as db:
        db.add(PositionConfirmation(document_id=doc, manager_id=change['manager_id'],
                                   records=[], error='pdf-table-v1:ValueError:需人工关联核对'))
    run_position_change_checks(app.state.factory, app.state.settings)
    updated = detail(setup, change)
    assert len(updated['documents']) == 1
    with app.state.factory.begin() as db:
        cached = db.get(PositionConfirmation, doc)
        original = [{k:v for k,v in cached.records[0].items() if k != 'recognition_version'}]
        cached.records = original
        db.get(PositionChange, change['id']).status = 'completed'
    run_position_change_checks(app.state.factory, app.state.settings)
    with app.state.factory() as db:
        assert db.get(PositionConfirmation, doc).records == original
        assert db.get(PositionChange, change['id']).revision == updated['revision']


def test_proven_full_exit_attaches_to_missing_review_without_completing(setup):
    from test_missing_positions import missing, check
    app, _, _, p = setup
    missing(setup)
    change = check(setup)[0]
    receipt(setup, suffix='pdf', content=table_pdf(product_code=p['code'], investor_name='持仓投资者',
        business_type='赎回', units='100', share_balance='0', fund_short_name='测试1号A'))
    run_position_change_checks(app.state.factory, app.state.settings)
    updated = detail(setup, change)
    assert len(updated['documents']) == 1
    assert updated['documents'][0]['method'] == 'automatic'
    assert updated['status'] == 'needs_review'
    assert updated['after']['units'] is None
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 0
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0
