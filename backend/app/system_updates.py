"""Admin-only bridge to the host updater; never exposes Docker or a shell."""
import json
import socket

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .security import audit, require


class UpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str = Field(pattern=r"^[0-9a-f]{40}$")
    confirmed: bool


def updater_request(path, payload):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(3)
            connection.connect(path)
            connection.sendall(json.dumps(payload).encode() + b"\n")
            with connection.makefile("rb") as stream:
                raw = stream.readline(65537)
            if len(raw) > 65536:
                raise ValueError("oversized response")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError("invalid response")
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "更新服务暂不可用，请联系部署管理员检查宿主机服务") from exc
    if "error" in result:
        raise HTTPException(409, result["error"])
    return result


def register_system_update_routes(app, db, user, settings):
    def authorized(session, actor, manager_id):
        require(session, actor, manager_id, "admin")
        if actor.email.lower() not in settings.system_update_admins:
            raise HTTPException(403, "此操作需要平台发布权限，请联系部署管理员授权")

    base = "/api/managers/{manager_id}/system-update"

    @app.get(base)
    def status(manager_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        require(session, actor, manager_id, "admin")
        permitted = actor.email.lower() in settings.system_update_admins
        if not permitted or not settings.system_update_socket:
            return {"enabled": False, "message": (
                "当前账号未获得平台发布权限，请联系部署管理员配置。" if not permitted
                else "尚未接入宿主机更新服务，请先完成一次性安装。"
            )}
        return {"enabled": True, **updater_request(settings.system_update_socket, {"action": "status"})}

    def dispatch(action, manager_id, actor, session, **extra):
        authorized(session, actor, manager_id)
        if not settings.system_update_socket:
            raise HTTPException(503, "尚未接入宿主机更新服务")
        # Persist the request before the host can begin a database backup.
        audit(session, actor, manager_id, f"system.update.{action}.requested", manager_id, extra)
        session.commit()
        return {"enabled": True, **updater_request(settings.system_update_socket, {
            "action": action, "actor_id": actor.id, **extra,
        })}

    @app.post(base + "/check", status_code=202)
    def check(manager_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        return dispatch("check", manager_id, actor, session)

    @app.post(base + "/start", status_code=202)
    def start(manager_id: str, data: UpdateRequest, actor=Depends(user), session=Depends(db, scope="function")):
        authorized(session, actor, manager_id)
        if not data.confirmed:
            raise HTTPException(422, "请确认更新期间的停服影响")
        return dispatch("update", manager_id, actor, session, target=data.target)
