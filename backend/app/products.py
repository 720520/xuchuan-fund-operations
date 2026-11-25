"""Product read models and product-local serialization."""

from decimal import Decimal

from sqlalchemy import and_, func, select

from .models import EffectiveNav, NavRecord, ShareClass
from .product_share_basis import TOTAL_NAMES, total_share_bases


def _row(value):
    result = {}
    for column in value.__table__.columns:
        item = getattr(value, column.name)
        result[column.name] = str(item) if isinstance(item, Decimal) else item
    return result


def product_rows(db, query, *, include_latest=True):
    """Load products, shares and latest effective NAV in bounded batch queries."""
    products = list(db.scalars(query))
    product_ids = [product.id for product in products]
    if not product_ids:
        return []

    shares = list(
        db.scalars(select(ShareClass).where(ShareClass.product_id.in_(product_ids)))
    )
    shares_by_product = {}
    for share in shares:
        shares_by_product.setdefault(share.product_id, []).append(share)

    effective_by_share = {}
    records_by_id = {}
    if include_latest and shares:
        share_ids = [share.id for share in shares]
        latest_dates = (
            select(
                EffectiveNav.share_id.label("share_id"),
                func.max(EffectiveNav.valuation_date).label("valuation_date"),
            )
            .where(EffectiveNav.share_id.in_(share_ids))
            .group_by(EffectiveNav.share_id)
            .subquery()
        )
        effective_rows = list(
            db.scalars(
                select(EffectiveNav).join(
                    latest_dates,
                    and_(
                        EffectiveNav.share_id == latest_dates.c.share_id,
                        EffectiveNav.valuation_date == latest_dates.c.valuation_date,
                    ),
                )
            )
        )
        effective_by_share = {item.share_id: item for item in effective_rows}
        record_ids = [item.record_id for item in effective_rows]
        records_by_id = {
            record.id: record
            for record in db.scalars(select(NavRecord).where(NavRecord.id.in_(record_ids)))
        }

    total_records = []
    for product in products:
        totals = [s for s in shares_by_product.get(product.id, [])
                  if s.name.strip().lower() in TOTAL_NAMES]
        if len(totals) == 1:
            effective = effective_by_share.get(totals[0].id)
            record = records_by_id.get(effective.record_id) if effective else None
            if record:
                total_records.append(record)
    bases = total_share_bases(db, total_records)
    result = []
    for product in products:
        serialized_shares = []
        for share in shares_by_product.get(product.id, []):
            effective = effective_by_share.get(share.id)
            record = records_by_id.get(effective.record_id) if effective else None
            serialized_shares.append(
                {
                    **_row(share),
                    "latest": {
                        **_row(record),
                        "reversal": effective.reversal,
                        "total_shares_basis": bases.get(record.id),
                    }
                    if record and effective
                    else None,
                }
            )
        result.append({**_row(product), "shares": serialized_shares})
    return result
