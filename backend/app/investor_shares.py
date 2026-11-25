"""Authoritative investor position calculation from confirmed evidence."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select

from .db import now
from .exceptions import open_issue, resolve_issue
from .models import (
    Document,
    ExceptionTask,
    InvestorPositionSnapshot,
    InvestorShareEvent,
    MailItem,
    Product,
    PositionChange,
    PositionChangeDocument,
    PositionChangeMatter,
    ShareClass,
)


def event_date(event):
    return event.effective_date or event.confirmation_date or event.application_date or ""


def _event_key(event):
    return (event_date(event), event.created_at or "", event.id or "")


def _snapshot_key(snapshot):
    return (snapshot.as_of_date, snapshot.created_at or "", snapshot.id or "")


@dataclass(frozen=True)
class CurrentPosition:
    units: Decimal | None
    as_of_date: str | None
    source: str
    latest_event: object | None
    latest_snapshot: object | None
    confirmed_delta_total: Decimal | None


def calculate_current_position(events, snapshots):
    """Return a position only when the evidence contains a reliable balance baseline.

    A snapshot or an event's ``balance_after`` establishes the baseline. Confirmed
    deltas after that baseline are applied in order. Deltas without any baseline do
    not imply that the investor started at zero and therefore remain unconfirmed.
    """

    events = list(events)
    snapshots = list(snapshots)
    superseded = {
        event.supersedes_event_id
        for event in events
        if event.status != "void" and event.supersedes_event_id
    }
    confirmed = sorted(
        (
            event
            for event in events
            if event.status == "confirmed" and event.id not in superseded
        ),
        key=_event_key,
    )
    latest_event = confirmed[-1] if confirmed else None
    latest_snapshot = max(snapshots, key=_snapshot_key, default=None)
    deltas = [event.units_delta for event in confirmed if event.units_delta is not None]
    delta_total = sum(deltas, Decimal("0")) if deltas else None

    baseline_kind = None
    baseline_value = None
    baseline_date = ""
    baseline_event_index = -1
    if latest_snapshot is not None:
        baseline_kind = "snapshot"
        baseline_value = latest_snapshot.units
        baseline_date = latest_snapshot.as_of_date

    for index, event in enumerate(confirmed):
        if event.balance_after is None:
            continue
        candidate_date = event_date(event)
        if baseline_value is None or candidate_date > baseline_date:
            baseline_kind = "event_balance"
            baseline_value = event.balance_after
            baseline_date = candidate_date
            baseline_event_index = index

    if baseline_value is None:
        return CurrentPosition(
            units=None,
            as_of_date=event_date(latest_event) or None if latest_event else None,
            source="unconfirmed",
            latest_event=latest_event,
            latest_snapshot=latest_snapshot,
            confirmed_delta_total=delta_total,
        )

    units = baseline_value
    source = baseline_kind
    as_of_date = baseline_date
    for index, event in enumerate(confirmed):
        current_date = event_date(event)
        if baseline_kind == "snapshot":
            if current_date <= baseline_date:
                continue
        elif index <= baseline_event_index:
            continue

        if event.balance_after is not None:
            units = event.balance_after
            source = "event_balance"
        elif event.units_delta is not None:
            units += event.units_delta
            source = f"{baseline_kind}_plus_events"
        else:
            return CurrentPosition(
                units=None,
                as_of_date=current_date or as_of_date or None,
                source="unconfirmed",
                latest_event=latest_event,
                latest_snapshot=latest_snapshot,
                confirmed_delta_total=delta_total,
            )
        as_of_date = current_date or as_of_date

    return CurrentPosition(
        units=units,
        as_of_date=as_of_date or None,
        source=source,
        latest_event=latest_event,
        latest_snapshot=latest_snapshot,
        confirmed_delta_total=delta_total,
    )


def _row(value):
    result = {}
    for column in value.__table__.columns:
        item = getattr(value, column.name)
        result[column.name] = str(item) if isinstance(item, Decimal) else item
    return result


def share_event_result(db, event):
    product = db.get(Product, event.product_id)
    share = db.get(ShareClass, event.share_id) if event.share_id else None
    mail_item = db.get(MailItem, event.source_mail_item_id) if event.source_mail_item_id else None
    document = db.get(Document, event.source_document_id) if event.source_document_id else None
    values = _row(event)
    for field in (
        "requested_amount",
        "confirmed_amount",
        "units_delta",
        "unit_nav",
        "fee_amount",
        "balance_after",
    ):
        value = getattr(event, field)
        values[field] = str(value) if value is not None else None
    return {
        **values,
        "product_name": product.name if product else "",
        "share_name": share.name if share else None,
        "source_mail_title": mail_item.title if mail_item else None,
        "source_document_name": document.filename if document else None,
    }


def share_ledger_result(db, investor, product_id=None, *, statement_positions_only=False):
    event_query = select(InvestorShareEvent).where(
        InvestorShareEvent.investor_id == investor.id
    )
    snapshot_query = select(InvestorPositionSnapshot).where(
        InvestorPositionSnapshot.investor_id == investor.id
    )
    if product_id:
        event_query = event_query.where(InvestorShareEvent.product_id == product_id)
        snapshot_query = snapshot_query.where(
            InvestorPositionSnapshot.product_id == product_id
        )
    events = list(
        db.scalars(
            event_query.order_by(
                InvestorShareEvent.effective_date.desc().nulls_last(),
                InvestorShareEvent.confirmation_date.desc().nulls_last(),
                InvestorShareEvent.created_at.desc(),
                InvestorShareEvent.id.desc(),
            )
        )
    )
    snapshots = list(
        db.scalars(
            snapshot_query.order_by(
                InvestorPositionSnapshot.as_of_date.desc(),
                InvestorPositionSnapshot.created_at.desc(),
                InvestorPositionSnapshot.id.desc(),
            )
        )
    )
    events_by_position = {}
    for event in events:
        events_by_position.setdefault((event.product_id, event.share_id), []).append(event)
    snapshots_by_position = {}
    for snapshot in snapshots:
        snapshots_by_position.setdefault((snapshot.product_id, snapshot.share_id), []).append(
            snapshot
        )
    position_rows = []
    reviewed_exits = list(db.scalars(select(PositionChange).where(
        PositionChange.investor_id == investor.id,
        PositionChange.manager_id == investor.manager_id,
        PositionChange.status == "completed",
        PositionChange.business_type == "redemption",
        PositionChange.missing_reason == "redeemed",
        PositionChange.missing_key.is_not(None),
    ).order_by(PositionChange.completed_at.desc(), PositionChange.id.desc())))
    # Product holdings list is defined by statement rows. Confirmations may
    # reconcile those rows, but contracts and event-only classes cannot add rows.
    keys = set(snapshots_by_position)
    if not statement_positions_only:
        keys |= set(events_by_position)
    for key in sorted(keys, key=lambda key: (key[0], key[1] or "")):
        linked_product = db.get(Product, key[0])
        linked_share = db.get(ShareClass, key[1]) if key[1] else None
        position = calculate_current_position(
            events_by_position.get(key, []), snapshots_by_position.get(key, [])
        )
        if position.latest_event is None and position.latest_snapshot is None:
            continue
        latest_event = position.latest_event
        snapshot = position.latest_snapshot
        comparable_balance = None
        if (
            snapshot
            and latest_event
            and event_date(latest_event) == snapshot.as_of_date
            and latest_event.balance_after is not None
        ):
            comparable_balance = latest_event.balance_after
        difference = (
            snapshot.units - comparable_balance if comparable_balance is not None else None
        )
        reviewed_exit = None
        for review in reviewed_exits:
            if (not snapshot or review.before_snapshot_id != snapshot.id
                    or (review.product_id, review.share_id) != key
                    or not review.confirmation_date
                    or (latest_event and event_date(latest_event) >= review.confirmation_date)):
                continue
            documents = list(db.scalars(select(Document).join(
                PositionChangeDocument, PositionChangeDocument.document_id == Document.id,
            ).where(PositionChangeDocument.change_id == review.id,
                    PositionChangeDocument.method != "rejected")))
            if not documents:
                continue
            reviewed_exit = {
                "change_id": review.id, "confirmation_date": review.confirmation_date,
                "document_ids": [doc.id for doc in documents],
                "mail_item_ids": list(db.scalars(select(MailItem.id).where(
                    MailItem.manager_id == investor.manager_id,
                    MailItem.document_id.in_([doc.parent_id or doc.id for doc in documents]),
                ))),
                "matter_ids": list(db.scalars(select(PositionChangeMatter.matter_id).where(
                    PositionChangeMatter.change_id == review.id,
                    PositionChangeMatter.rejected.is_(False),
                ))),
            }
            break
        position_rows.append(
            {
                "product_id": key[0],
                "product_name": linked_product.name if linked_product else "",
                "share_id": key[1],
                "share_name": linked_share.name if linked_share else None,
                "confirmed_units": str(position.confirmed_delta_total)
                if position.confirmed_delta_total is not None
                else None,
                "latest_snapshot_units": str(snapshot.units) if snapshot else None,
                "snapshot_as_of_date": snapshot.as_of_date if snapshot else None,
                "difference": str(difference) if difference is not None else None,
                "current_units": str(position.units) if position.units is not None else None,
                "current_as_of_date": position.as_of_date,
                "current_source": position.source,
                # The reviewed conclusion is separate from immutable statement balances.
                "reviewed_exit": reviewed_exit,
            }
        )
    return {
        "events": [share_event_result(db, event) for event in events],
        "positions": position_rows,
        "snapshots": [
            {
                **_row(snapshot),
                "units": str(snapshot.units),
                "product_name": db.get(Product, snapshot.product_id).name,
                "share_name": db.get(ShareClass, snapshot.share_id).name
                if snapshot.share_id
                else None,
            }
            for snapshot in snapshots
        ],
    }


def create_share_review_task(db, event, reason, details=None):
    return open_issue(
        db,
        event.manager_id,
        "investor_share",
        f"investor_share:{event.id}",
        {
            "share_event_id": event.id,
            "investor_id": event.investor_id,
            "source_mail_item_id": event.source_mail_item_id,
            "document_id": event.source_document_id,
            "reason": reason,
            **(details or {}),
        },
        event.product_id,
        event.share_id,
        event_date(event) or None,
    )


def resolve_share_review_tasks(db, event, actor, reason):
    issues = list(
        db.scalars(
            select(ExceptionTask).where(
                ExceptionTask.manager_id == event.manager_id,
                ExceptionTask.kind == "investor_share",
                ExceptionTask.status != "resolved",
            )
        )
    )
    for issue in issues:
        if issue.payload.get("share_event_id") != event.id:
            continue
        resolve_issue(
            db,
            issue,
            {
                "via": "investor_share_status",
                "share_event_id": event.id,
                "status": event.status,
                "reason": reason,
            },
            actor=actor,
            audit_action="exception.investor_share_resolved",
        )


def update_snapshot_review_tasks(db, snapshot, actor, difference):
    for issue in db.scalars(
        select(ExceptionTask).where(
            ExceptionTask.manager_id == snapshot.manager_id,
            ExceptionTask.kind == "investor_share",
            ExceptionTask.product_id == snapshot.product_id,
            ExceptionTask.status != "resolved",
        )
    ):
        if (
            issue.payload.get("reason") != "position_difference"
            or issue.payload.get("investor_id") != snapshot.investor_id
            or issue.payload.get("share_id") != snapshot.share_id
        ):
            continue
        resolve_issue(
            db,
            issue,
            {
                "via": "new_position_snapshot",
                "snapshot_id": snapshot.id,
                "as_of_date": snapshot.as_of_date,
            },
            actor=actor,
            audit_action="exception.investor_share_snapshot_superseded",
        )
    if difference is None or difference == 0:
        return None
    return open_issue(
        db,
        snapshot.manager_id,
        "investor_share",
        f"investor_share_snapshot:{snapshot.id}",
        {
            "snapshot_id": snapshot.id,
            "investor_id": snapshot.investor_id,
            "share_id": snapshot.share_id,
            "source_mail_item_id": snapshot.source_mail_item_id,
            "document_id": snapshot.source_document_id,
            "reason": "position_difference",
            "message": "托管份额快照与同日确认后份额不一致。",
            "difference": str(difference),
            "as_of_date": snapshot.as_of_date,
        },
        snapshot.product_id,
        snapshot.share_id,
        snapshot.as_of_date,
    )
