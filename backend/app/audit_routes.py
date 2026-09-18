from fastapi import Depends, HTTPException
from sqlalchemy import select

from .models import AuditEvent, User


def register_audit_routes(app, db, user, manager_permission, serialize):
    @app.get("/api/managers/{manager_id}/audit")
    def audit_trail(
        manager_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        permissions = manager_permission(session, actor, manager_id)
        if not (permissions["archive"] or permissions["admin"]):
            raise HTTPException(403, "没有牌照日志查看权限")
        events = list(
            session.scalars(
                select(AuditEvent)
                .where(AuditEvent.manager_id == manager_id)
                .order_by(AuditEvent.created_at.desc())
                .limit(500)
            )
        )
        return [
            {
                **serialize(event),
                "actor_name": (
                    session.get(User, event.actor_id).name
                    if event.actor_id
                    else "系统"
                ),
            }
            for event in events
        ]
