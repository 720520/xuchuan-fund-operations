"""Read-only aggregate queries for the workspace overview."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from .models import (
    AuditEvent,
    Document,
    EffectiveNav,
    NavRecord,
    Product,
    ReceiptExpectation,
    ShareClass,
)
from .trading_calendar import VERSION, expected_on


def get_nav_progress(db, manager_id, valuation_date, product_ids, permissions):
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    local_start = (
        datetime(today.year, today.month, today.day, tzinfo=ZoneInfo("Asia/Shanghai"))
        .astimezone(timezone.utc)
        .isoformat()
    )
    expected_products = [
        product.id
        for product in db.scalars(select(Product).where(Product.id.in_(product_ids)))
        if expected_on(product, valuation_date)
    ]
    expected_shares = list(
        db.scalars(
            select(ShareClass.id).where(ShareClass.product_id.in_(expected_products))
        )
    )
    confirmed = db.scalar(
        select(func.count())
        .select_from(EffectiveNav)
        .where(
            EffectiveNav.share_id.in_(expected_shares),
            EffectiveNav.valuation_date == valuation_date.isoformat(),
        )
    )
    received_shares = set(
        db.scalars(
            select(NavRecord.share_id).where(
                NavRecord.manager_id == manager_id,
                NavRecord.share_id.in_(expected_shares),
                NavRecord.valuation_date == valuation_date.isoformat(),
            )
        )
    )
    received_shares.update(
        db.scalars(
            select(ReceiptExpectation.share_id).where(
                ReceiptExpectation.share_id.in_(expected_shares),
                ReceiptExpectation.valuation_date == valuation_date.isoformat(),
                ReceiptExpectation.received_at.is_not(None),
            )
        )
    )
    archived = (
        db.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.manager_id == manager_id)
        )
        if permissions["archive"]
        else None
    )
    processed_today = (
        db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(
                AuditEvent.manager_id == manager_id,
                AuditEvent.created_at >= local_start,
                AuditEvent.action.in_(["nav.received", "nav.selected", "nav.reversal"]),
            )
        )
        if permissions["all_products"]
        else None
    )
    return {
        "valuation_date": valuation_date.isoformat(),
        "expected": len(expected_shares),
        "received": len(received_shares),
        "confirmed": confirmed,
        "archived": archived,
        "processed_today": processed_today,
        "calendar": VERSION,
    }
