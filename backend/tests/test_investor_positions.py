from types import SimpleNamespace

from app.investor_shares import calculate_current_position


def event(identifier, day, *, delta=None, balance=None, status="confirmed"):
    return SimpleNamespace(
        id=identifier,
        status=status,
        supersedes_event_id=None,
        effective_date=day,
        confirmation_date=None,
        application_date=None,
        units_delta=delta,
        balance_after=balance,
        created_at=f"{day}T10:00:00",
    )


def snapshot(identifier, day, units):
    return SimpleNamespace(
        id=identifier,
        as_of_date=day,
        units=units,
        created_at=f"{day}T18:00:00",
    )


def test_delta_without_a_reliable_baseline_remains_unconfirmed():
    result = calculate_current_position(
        [event("e1", "2026-09-10", delta=100)], []
    )

    assert result.units is None
    assert result.source == "unconfirmed"
    assert result.confirmed_delta_total == 100


def test_snapshot_is_a_baseline_for_later_confirmed_events():
    result = calculate_current_position(
        [event("e1", "2026-09-11", delta=-25)],
        [snapshot("s1", "2026-09-10", 100)],
    )

    assert result.units == 75
    assert result.as_of_date == "2026-09-11"
    assert result.source == "snapshot_plus_events"


def test_later_balance_replaces_an_older_baseline():
    result = calculate_current_position(
        [
            event("e1", "2026-09-11", delta=20, balance=120),
            event("e2", "2026-09-12", delta=10),
        ],
        [snapshot("s1", "2026-09-10", 100)],
    )

    assert result.units == 130
    assert result.source == "event_balance_plus_events"
