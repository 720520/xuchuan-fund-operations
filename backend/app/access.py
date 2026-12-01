from fastapi import Depends, HTTPException
from sqlalchemy import delete, select

from . import schemas as S
from .models import Manager, Membership, Product, ProductGrant, User
from .security import OPERATORS, ROLES, audit, password_hash, require


def register_access_routes(app, db, user, manager_permission, serialize):
    def save_access(session, actor, manager_id, target, data):
        if not set(data.roles) <= ROLES or len(set(data.roles)) != len(data.roles):
            raise HTTPException(422, "未知或重复角色")
        for product_id in set(data.product_ids):
            product = session.get(Product, product_id)
            if not product or product.manager_id != manager_id:
                raise HTTPException(422, "产品授权不能跨牌照")
        membership = session.scalar(
            select(Membership)
            .where(
                Membership.user_id == target.id,
                Membership.manager_id == manager_id,
            )
            .with_for_update()
        )
        if membership and "admin" in membership.roles and "admin" not in data.roles:
            admins = [
                member
                for member in session.scalars(
                    select(Membership).where(Membership.manager_id == manager_id)
                )
                if "admin" in member.roles
                and session.get(User, member.user_id).active
            ]
            if len(admins) <= 1:
                raise HTTPException(422, "不能移除牌照最后一位管理员")
        before = serialize(membership)
        if not membership:
            membership = Membership(manager_id=manager_id, user_id=target.id)
            session.add(membership)
        membership.roles = data.roles
        membership.can_download = data.can_download
        session.execute(
            delete(ProductGrant).where(
                ProductGrant.user_id == target.id,
                ProductGrant.product_id.in_(
                    select(Product.id).where(Product.manager_id == manager_id)
                ),
            )
        )
        for product_id in set(data.product_ids):
            session.add(ProductGrant(user_id=target.id, product_id=product_id))
        audit(
            session,
            actor,
            manager_id,
            "membership.updated",
            target.id,
            {"before": before, "after": data.model_dump(exclude={"password"})},
        )

    @app.get("/api/managers/{manager_id}/members")
    def members(
        manager_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "admin")
        result = []
        for membership in session.scalars(
            select(Membership).where(Membership.manager_id == manager_id)
        ):
            target = session.get(User, membership.user_id)
            grants = list(
                session.scalars(
                    select(ProductGrant.product_id)
                    .join(Product, Product.id == ProductGrant.product_id)
                    .where(
                        ProductGrant.user_id == target.id,
                        Product.manager_id == manager_id,
                    )
                )
            )
            result.append(
                {
                    **serialize(membership),
                    "name": target.name,
                    "email": target.email,
                    "active": target.active,
                    "product_ids": grants,
                }
            )
        return result

    @app.get("/api/managers/{manager_id}/operators")
    def operators(
        manager_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        permissions = manager_permission(session, actor, manager_id)
        if not (permissions["write"] or permissions["admin"]):
            raise HTTPException(403, "没有运营人员列表权限")
        return [
            {
                "user_id": membership.user_id,
                "name": session.get(User, membership.user_id).name,
                "roles": membership.roles,
            }
            for membership in session.scalars(
                select(Membership).where(Membership.manager_id == manager_id)
            )
            if set(membership.roles) & OPERATORS
            and session.get(User, membership.user_id).active
        ]

    @app.post("/api/managers/{manager_id}/members", status_code=201)
    def create_user(
        manager_id: str,
        data: S.UserCreate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "admin")
        email = data.email.lower()
        if session.scalar(select(User.id).where(User.email == email)):
            raise HTTPException(
                409,
                "账号已存在；请由部署管理员通过 CLI 关联牌照，不会覆盖账号密码",
            )
        target = User(
            email=email,
            name=data.name,
            password_hash=password_hash(data.password),
        )
        session.add(target)
        session.flush()
        save_access(session, actor, manager_id, target, data)
        return {"id": target.id, "name": target.name}

    @app.put("/api/managers/{manager_id}/members/{user_id}")
    def set_access(
        manager_id: str,
        user_id: str,
        data: S.Access,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "admin")
        target = session.get(User, user_id)
        if not target or not session.scalar(
            select(Membership.id).where(
                Membership.manager_id == manager_id,
                Membership.user_id == user_id,
            )
        ):
            raise HTTPException(404, "本牌照成员不存在")
        # Serialize membership edits to keep at least one administrator under concurrency.
        session.scalar(
            select(Manager).where(Manager.id == manager_id).with_for_update()
        )
        save_access(session, actor, manager_id, target, data)
        return {"ok": True}
