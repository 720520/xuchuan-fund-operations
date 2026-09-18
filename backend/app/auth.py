from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, select

from . import schemas as S
from .db import now
from .models import LoginAttempt, Manager, Membership, Session, User
from .security import (
    audit,
    digest,
    new_session,
    password_hash,
    rights,
    verify_password,
)


def register_auth_routes(app, db, user, settings, serialize):
    @app.get("/api/health")
    def health(session=Depends(db, scope="function")):
        session.execute(select(1))
        return {"status": "ok", "version": "0.1.0"}

    @app.post("/api/auth/login")
    def login(
        data: S.Login,
        response: Response,
        session=Depends(db, scope="function"),
    ):
        email = data.email.strip().lower()
        key = digest(email)
        # Row lock makes the persistent counter safe across API workers.
        attempt = session.scalar(
            select(LoginAttempt).where(LoginAttempt.key == key).with_for_update()
        )
        if attempt and attempt.blocked_until and attempt.blocked_until > now():
            raise HTTPException(429, "尝试次数过多，请 15 分钟后重试")
        actor = session.scalar(select(User).where(User.email == email))
        valid = (
            actor
            and actor.active
            and verify_password(actor.password_hash, data.password)
        )
        if not valid:
            # A dummy Argon2 verification prevents cheap account enumeration.
            if not actor:
                verify_password(app.state.dummy_hash, data.password)
            if not attempt:
                attempt = LoginAttempt(key=key, failures=0)
                session.add(attempt)
            if attempt.blocked_until and attempt.blocked_until <= now():
                attempt.failures = 0
            attempt.failures += 1
            if attempt.failures >= 5:
                attempt.blocked_until = (
                    datetime.now(timezone.utc) + timedelta(minutes=15)
                ).isoformat()
            session.commit()  # Failed authentication still persists its throttle.
            raise HTTPException(401, "账号或密码错误")
        if attempt:
            session.delete(attempt)
        token = new_session(session, actor.id, settings.session_hours)
        response.set_cookie(
            "xuchuan_session",
            token,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="strict",
            max_age=settings.session_hours * 3600,
            path="/",
        )
        for member in session.scalars(
            select(Membership).where(Membership.user_id == actor.id)
        ):
            audit(session, actor, member.manager_id, "auth.login", actor.id)
        return {"id": actor.id, "name": actor.name, "email": actor.email}

    app.state.dummy_hash = password_hash("not-an-account-password")

    @app.post("/api/auth/logout")
    def logout(
        request: Request,
        response: Response,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        session.execute(
            delete(Session).where(
                Session.token_hash == digest(request.cookies["xuchuan_session"])
            )
        )
        response.delete_cookie("xuchuan_session", path="/")
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(actor=Depends(user), session=Depends(db, scope="function")):
        managers = []
        for manager in session.scalars(select(Manager).order_by(Manager.name)):
            permissions = rights(session, actor, manager.id)
            if permissions["member"] or permissions["read"] or permissions["admin"]:
                managers.append(
                    {**serialize(manager), "permissions": permissions}
                )
        return {
            "id": actor.id,
            "name": actor.name,
            "email": actor.email,
            "managers": managers,
        }

    @app.post("/api/auth/password")
    def change_password(
        data: S.PasswordChange,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        if not verify_password(actor.password_hash, data.old_password):
            raise HTTPException(422, "当前密码不正确")
        actor.password_hash = password_hash(data.new_password)
        session.execute(delete(Session).where(Session.user_id == actor.id))
        return {"ok": True, "message": "所有会话已失效，请重新登录"}
