from sqlalchemy import select
from app.models import AuditEvent
from conftest import login, product


def operations(**overrides):
    return {
        "revision": 1,
        "custodian_name": "测试托管",
        "custodian_url": "https://custody.example.com/manager",
        "next_open_date": "2026-09-24",
        "opening_kind": "both",
        "materials_due_at": "2026-09-22T15:00",
        "opening_note": "按已核实的开放公告办理",
        "reason": "核对合同及开放公告",
        **overrides,
    }


def test_operations_persist_audit_and_reject_stale_edits(env):
    app, client, ids = env
    login(client, "admin")
    p = product(client, ids["a"], shares=["总", "A", "B"])
    endpoint = f"/api/products/{p['id']}/operations"
    result = client.put(endpoint, json=operations())
    assert result.status_code == 200, result.text
    assert result.json()["operations_revision"] == 2
    rows = client.get(f"/api/managers/{ids['a']}/products").json()
    assert rows[0]["custodian_url"] == "https://custody.example.com/manager"
    assert rows[0]["materials_due_at"] == "2026-09-22T15:00"
    assert len(rows[0]["shares"]) == 3
    assert client.put(endpoint, json=operations(custodian_name="过期修改")).status_code == 409
    with app.state.factory() as db:
        audits = list(db.scalars(select(AuditEvent).where(AuditEvent.action == "product.operations_updated")))
        assert len(audits) == 1
        assert audits[0].actor_id == ids["admin"]
        assert audits[0].details["before"]["custodian_url"] is None
        assert audits[0].details["after"]["next_open_date"] == "2026-09-24"
        assert audits[0].details["reason"] == "核对合同及开放公告"
    result = client.put(endpoint, json=operations(revision=2, custodian_name=None, custodian_url=None,
                        next_open_date=None, opening_kind=None, materials_due_at=None, opening_note=None))
    assert result.status_code == 200
    assert result.json()["next_open_date"] is None
    assert result.json()["operations_revision"] == 3


def test_operations_require_same_manager_admin(env):
    _, client, ids = env
    login(client)
    p = product(client, ids["a"])
    for role in ["colleague", "otherops", "outsider", "fund"]:
        login(client, role)
        assert client.put(f"/api/products/{p['id']}/operations", json=operations()).status_code == 403
    login(client, "admin")
    assert client.put(f"/api/products/{p['id']}/operations", json=operations()).status_code == 200


def test_custody_only_edit_preserves_retired_schedule_fields(env):
    app, client, ids = env
    login(client, "admin")
    p = product(client, ids["a"])
    endpoint = f"/api/products/{p['id']}/operations"
    saved = client.put(endpoint, json=operations()).json()
    result = client.put(endpoint, json={
        "revision": saved["operations_revision"],
        "custodian_name": "更新后的托管平台", "custodian_url": "https://custody.example.com/new",
        "reason": "更新托管平台",
    })
    assert result.status_code == 200, result.text
    assert result.json()["custodian_name"] == "更新后的托管平台"
    for field in ("next_open_date", "opening_kind", "materials_due_at", "opening_note"):
        assert result.json()[field] == saved[field]
    with app.state.factory() as db:
        event = db.scalars(select(AuditEvent).where(
            AuditEvent.action == "product.operations_updated",
        ).order_by(AuditEvent.created_at.desc())).first()
        assert set(event.details["after"]) == {"custodian_name", "custodian_url"}


def test_operations_validate_portal_schedule_and_reason(env):
    _, client, ids = env
    login(client)
    p = product(client, ids["a"])
    endpoint = f"/api/products/{p['id']}/operations"
    for invalid in [
        {"custodian_url": "javascript:alert(1)"},
        {"custodian_url": "https://user:password@example.com"},
        {"custodian_url": "https://example.com\\@evil.invalid"},
        {"custodian_name": ""},
        {"next_open_date": None},
        {"materials_due_at": "2026-09-25T15:00"},
        {"materials_due_at": "2026-09-22T15:00+08:00"},
        {"reason": "   "},
    ]:
        assert client.put(endpoint, json=operations(**invalid)).status_code == 422, invalid
    assert client.get(f"/api/managers/{ids['a']}/products").json()[0]["operations_revision"] == 1
