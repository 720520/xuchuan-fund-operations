from decimal import Decimal

import pytest
from sqlalchemy import select, func

from app.db import now
from app.models import (PositionChange, Document, BusinessMatter, AuditEvent,
                        InvestorPositionSnapshot, InvestorShareEvent)
from app.position_trade import backfill_reviewed_trade
from test_position_changes import setup, import_rows, make_change
from test_missing_positions import missing, check
from test_position_trade import link, payload
from test_position_import_jobs import row


def prepare(setup):
    missing(setup)
    change = check(setup)[0]
    return link(setup, change, units='100', day='2026-10-24')


def test_completed_full_redemption_is_visible_until_new_holding_evidence(setup):
    app, client, _, product = setup
    change, doc = prepare(setup)
    url = f"/api/investors/{change['investor_id']}/share-events"
    assert client.get(url).json()['positions'][0]['reviewed_exit'] is None
    response = client.post(f"/api/position-changes/{change['id']}/complete",
        json=payload(change, doc, confirmed_shares='100'))
    assert response.status_code == 200, response.text
    position = client.get(url).json()['positions'][0]
    assert position['current_units'] == '100.000000'  # Original statement is intact.
    assert position['reviewed_exit']['confirmation_date'] == '2026-10-24'
    assert position['reviewed_exit']['document_ids'] == [doc]
    assert len(position['reviewed_exit']['matter_ids']) == 1
    assert len(position['reviewed_exit']['mail_item_ids']) == 1
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0
    import_rows(setup, [row(product, day='2026-10-28', units=50)], 'reentered')
    position = client.get(url).json()['positions'][0]
    assert position['current_units'] == '50.000000'
    assert position['reviewed_exit'] is None


def legacy_target(setup):
    app, _, ids, _ = setup
    change, doc = prepare(setup)
    with app.state.factory.begin() as db:
        review = db.get(PositionChange, change['id'])
        review.status, review.business_type, review.missing_reason = 'completed', 'redemption', 'redeemed'
        review.confirmation_date = '2026-10-23'
        review.completed_by, review.completed_at = ids['ops'], now()
        target = {key: getattr(review, key) for key in ('product_id', 'investor_id', 'share_id', 'revision')}
        target.update(change_id=review.id, sha256=db.get(Document, doc).sha256,
            confirmation_date='2026-10-24', transaction={'document_id': doc,
                'confirmed_shares': '100', 'confirmed_amount': '123.45', 'business_ref': 'VERIFIED-1'})
    return target


def test_legacy_backfill_preserves_review_and_snapshot_and_is_repeatable(setup):
    app, client, _, _ = setup
    target = legacy_target(setup)
    with app.state.factory() as db:
        before = [(s.id, s.units) for s in db.scalars(select(InvestorPositionSnapshot))]
        completed_at = db.get(PositionChange, target['change_id']).completed_at
    for expected in ('registered', 'already_registered'):
        with app.state.factory.begin() as db:
            result = backfill_reviewed_trade(db, app.state.settings, target)
            assert result['status'] == expected
    with app.state.factory() as db:
        matter = db.scalar(select(BusinessMatter))
        assert matter.confirmed_shares == Decimal('100')
        assert matter.confirmed_amount == Decimal('123.45')
        assert matter.confirmation_date == '2026-10-24'
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 1
        assert db.get(PositionChange, target['change_id']).completed_at == completed_at
        assert before == [(s.id, s.units) for s in db.scalars(select(InvestorPositionSnapshot))]
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent)) == 0
        log = db.scalar(select(AuditEvent).where(AuditEvent.action == 'position_change.legacy_trade_backfilled'))
        assert log.actor_id is None
        assert log.details['original_confirmation_date'] == '2026-10-23'
    response = client.get(f"/api/managers/{setup[2]['a']}/business-matters?product_id={target['product_id']}")
    assert response.status_code == 200
    assert result['matter_id'] in str(response.json())


@pytest.mark.parametrize('field,value', [('revision', 999), ('sha256', 'wrong'),
    ('investor_id', 'wrong'), ('confirmation_date', '2026-11-30')])
def test_backfill_rejects_stale_or_unverified_facts(setup, field, value):
    app = setup[0]
    target = legacy_target(setup)
    with pytest.raises(ValueError), app.state.factory.begin() as db:
        backfill_reviewed_trade(db, app.state.settings, target | {field: value})
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(BusinessMatter)) == 0


def test_closed_non_transaction_review_does_not_claim_redemption(setup):
    app, client, _, _ = setup
    target = legacy_target(setup)
    with app.state.factory.begin() as db:
        review = db.get(PositionChange, target['change_id'])
        review.missing_reason, review.business_type = 'omitted', None
    position = client.get(f"/api/investors/{target['investor_id']}/share-events").json()['positions'][0]
    assert position['reviewed_exit'] is None


def test_legacy_partial_redemption_registers_trade_without_claiming_full_exit(setup):
    app, client, ids, _ = setup
    change, doc = link(setup, make_change(setup), day='2026-10-24')
    with app.state.factory.begin() as db:
        review = db.get(PositionChange, change['id'])
        review.status, review.business_type = 'completed', 'redemption'
        review.confirmation_date, review.completed_by, review.completed_at = '2026-10-24', ids['ops'], now()
        target = {key: getattr(review, key) for key in ('product_id', 'investor_id', 'share_id', 'revision')}
        target.update(change_id=review.id, sha256=db.get(Document, doc).sha256,
            confirmation_date='2026-10-24', transaction={'document_id': doc,
                'confirmed_shares': '20', 'confirmed_amount': '25'})
    with app.state.factory.begin() as db:
        assert backfill_reviewed_trade(db, app.state.settings, target)['status'] == 'registered'
    position = client.get(f"/api/investors/{change['investor_id']}/share-events").json()['positions'][0]
    assert position['current_units'] == '80.000000'
    assert position['reviewed_exit'] is None
