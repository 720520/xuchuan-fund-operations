"""Single write boundary for ExceptionTask lifecycle changes."""

from fastapi import HTTPException
from sqlalchemy import select, update

from .db import now
from .models import ExceptionTask
from .security import audit


def find_issue(db, manager_id, dedup_key, *, for_update=False):
    query = select(ExceptionTask).where(
        ExceptionTask.manager_id == manager_id,
        ExceptionTask.dedup_key == dedup_key,
    )
    if for_update:
        query = query.with_for_update()
    return db.scalar(query)


def open_issue(
    db,
    manager_id,
    kind,
    dedup_key,
    payload,
    product_id=None,
    share_id=None,
    valuation_date=None,
):
    current = find_issue(db, manager_id, dedup_key, for_update=True)
    if current:
        if current.status == "resolved":
            audit(
                db,
                None,
                manager_id,
                "exception.reopened",
                current.id,
                {"previous_resolution": current.resolution},
            )
            current.status, current.assignee_id, current.resolution = "open", None, None
        current.payload = {**current.payload, **payload}
        current.updated_at, current.revision = now(), current.revision + 1
        return current
    current = ExceptionTask(
        manager_id=manager_id,
        kind=kind,
        dedup_key=dedup_key,
        payload=payload,
        product_id=product_id,
        share_id=share_id,
        valuation_date=valuation_date,
    )
    db.add(current)
    db.flush()
    return current


def lock_issue(db, issue_id, expected_revision=None):
    issue = db.scalar(
        select(ExceptionTask)
        .where(ExceptionTask.id == issue_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not issue:
        raise HTTPException(404, "待办不存在")
    if issue.status == "resolved":
        raise HTTPException(409, "该待办已经解决")
    if expected_revision is not None and issue.revision != expected_revision:
        raise HTTPException(409, "待办已更新，请刷新后处理")
    return issue


def resolve_issue(
    db,
    issue,
    resolution,
    *,
    actor=None,
    audit_action=None,
    expected_revision=None,
):
    if expected_revision is not None:
        changed = db.execute(
            update(ExceptionTask)
            .where(
                ExceptionTask.id == issue.id,
                ExceptionTask.revision == expected_revision,
                ExceptionTask.status != "resolved",
            )
            .values(
                status="resolved",
                resolution=resolution,
                updated_at=now(),
                revision=expected_revision + 1,
            )
        ).rowcount
        if not changed:
            raise HTTPException(409, "待办已更新，请刷新后处理")
        issue.status = "resolved"
        issue.resolution = resolution
        issue.updated_at = now()
        issue.revision = expected_revision + 1
    else:
        if issue.status == "resolved":
            return False
        issue.status = "resolved"
        issue.resolution = resolution
        issue.updated_at = now()
        issue.revision += 1
    if audit_action:
        audit(db, actor, issue.manager_id, audit_action, issue.id, resolution)
    return True


def update_issue_payload(db, issue, payload, *, actor=None, audit_action=None):
    if issue.status == "resolved":
        raise HTTPException(409, "该待办已经解决")
    issue.payload = payload
    issue.updated_at = now()
    issue.revision += 1
    if audit_action:
        audit(db, actor, issue.manager_id, audit_action, issue.id, dict(payload))
    return issue
