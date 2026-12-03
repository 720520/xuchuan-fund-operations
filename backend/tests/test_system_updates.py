import json
import socket
import threading

import pytest
from sqlalchemy import select

from app import system_updates
from app.models import AuditEvent
from conftest import login


@pytest.fixture
def update_env(monkeypatch, request, tmp_path):
    monkeypatch.setenv("SYSTEM_UPDATE_ADMINS", "ops@test.invalid")
    monkeypatch.setenv("SYSTEM_UPDATE_SOCKET", str(tmp_path / "updater.sock"))
    return request.getfixturevalue("env")


def test_only_explicitly_authorized_admin_can_start(update_env, monkeypatch):
    app, client, ids = update_env
    calls = []
    monkeypatch.setattr(system_updates, "updater_request", lambda path, payload: calls.append(payload) or {"job": {"status": "running"}})
    base = f"/api/managers/{ids['a']}/system-update"
    assert client.get(base).status_code == 401
    login(client, "colleague")
    assert client.get(base).status_code == 403
    assert client.post(base + "/check").status_code == 403
    login(client, "admin")
    assert client.get(base).json()["enabled"] is False
    assert client.post(base + "/start", json={"target": "a" * 40, "confirmed": True}).status_code == 403
    assert calls == []
    login(client)
    assert client.post(base + "/check").status_code == 202
    assert client.post(base + "/start", json={"target": "a" * 40, "confirmed": False}).status_code == 422
    assert client.post(base + "/start", json={"target": "$(id)", "confirmed": True}).status_code == 422
    assert client.post(base + "/start", json={"target": "a" * 40, "confirmed": True, "command": "id"}).status_code == 422
    assert client.post(base + "/start", headers={"origin": "https://evil.invalid"}, json={"target": "a" * 40, "confirmed": True}).status_code == 403
    assert client.post(base + "/start", json={"target": "a" * 40, "confirmed": True}).status_code == 202
    assert calls[-1] == {"action": "update", "actor_id": ids["ops"], "target": "a" * 40}
    with app.state.factory() as session:
        events = list(session.scalars(select(AuditEvent).where(AuditEvent.action.like("system.update.%"))))
        assert len(events) == 2
        assert events[-1].details == {"target": "a" * 40}


def test_cross_license_admin_cannot_operate(update_env):
    _, client, ids = update_env
    login(client)
    assert client.post(f"/api/managers/{ids['c']}/system-update/check").status_code == 403


def test_unavailable_host_returns_actionable_error(update_env):
    _, client, ids = update_env
    login(client)
    response = client.get(f"/api/managers/{ids['a']}/system-update")
    assert response.status_code == 503
    assert "更新服务暂不可用" in response.json()["detail"]


def test_socket_bridge_sends_structured_request(tmp_path):
    path = str(tmp_path / "host.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(path)
        server.listen(1)
        received = []

        def reply():
            connection, _ = server.accept()
            with connection, connection.makefile("rb") as stream:
                received.append(json.loads(stream.readline()))
                connection.sendall(b'{"branch":"main","job":null}\n')

        thread = threading.Thread(target=reply)
        thread.start()
        assert system_updates.updater_request(path, {"action": "status"})["branch"] == "main"
        thread.join(timeout=3)
        assert received == [{"action": "status"}]
