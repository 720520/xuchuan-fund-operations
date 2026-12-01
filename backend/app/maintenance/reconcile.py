"""Idempotent reconciliation for data created by older application versions."""

from ..services import (
    organize_completed_nav_documents,
    reconcile_pending_investor_share_events,
)


def reconcile_legacy_data(db):
    return {
        "organized_nav_documents": organize_completed_nav_documents(db),
        "reconciled_investor_share_events": reconcile_pending_investor_share_events(db),
    }
