from fastapi import Depends, HTTPException
from sqlalchemy import select

from .models import AuditEvent, User


def register_audit_routes(app, db, user, manager_permission, serialize):
    @app.get("/api/managers/{manager_id}/audit")
    def audit_trail(
        manager_id: str,
        object_id: str | None = None,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        permissions = manager_permission(session, actor, manager_id)
        if not (permissions["archive"] or permissions["admin"]):
            raise HTTPException(403, "没有牌照日志查看权限")
        query = (select(AuditEvent, User.name)
                 .outerjoin(User, User.id == AuditEvent.actor_id)
                 .where(AuditEvent.manager_id == manager_id))
        if object_id is not None:
            query = query.where(AuditEvent.object_id == object_id)
        return [
            {**serialize(event), "actor_name": name if event.actor_id else "系统"}
            for event, name in session.execute(
                query.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(500)
            )
        ]
