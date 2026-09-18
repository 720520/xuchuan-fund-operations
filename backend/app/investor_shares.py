"""Authoritative investor position calculation from confirmed evidence."""

from dataclasses import dataclass
from decimal import Decimal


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
