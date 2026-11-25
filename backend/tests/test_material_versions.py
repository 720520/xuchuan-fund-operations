from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models import (
    AuditEvent,
    Document,
    LogicalMaterial,
    MaterialScope,
    MaterialVersion,
    MaterialVersionState,
    ProductGrant,
)
from conftest import login, product


def upload(client, manager, content=b"one-physical-original"):
    response = client.post(
        f"/api/managers/{manager}/documents",
        files={"file": ("营业执照.pdf", content, "application/pdf")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def organize(document, product_ids, **changes):
    payload = {
        "revision": document.get("material_revision", 0),
        "logical_revision": document["logical_revision"],
        "version_revision": document["version_revision"],
        "canonical_name": "管理人营业执照",
        "category": "filing",
        "material_type": "institution_certificate",
        "title": "营业执照",
        "business_date": None,
        "period_start": None,
        "period_end": None,
        "product_ids": product_ids,
        "investor_ids": [],
        "account_ids": [],
        "business_ids": ["future-business-reference"],
        "manager_scope": True,
        "valid_from": "2026-01-01",
        "valid_until": "2028-12-31",
        "verification_status": "valid",
        "sensitivity": "standard",
        "notes": "原件已核验",
        "confirmed": True,
    }
    payload.update(changes)
    return payload


def test_reusable_material_scopes_version_append_and_historical_original(env):
    app, client, ids = env
    login(client)
    first = product(client, ids["a"], "VERSION01")
    second = product(client, ids["a"], "VERSION02")
    uploaded = upload(client, ids["a"])
    assert uploaded["version_no"] == 1
    original_id = uploaded["id"]
    original_hash = uploaded["sha256"]

    saved_response = client.put(
        f"/api/documents/{original_id}/material",
        json=organize(uploaded, [first["id"], second["id"]]),
    )
    assert saved_response.status_code == 200, saved_response.text
    saved = saved_response.json()
    assert saved["canonical_name"] == "管理人营业执照"
    assert saved["verification_status"] == "valid"
    assert saved["manager_scope"] is True
    assert set(saved["logical_product_ids"]) == {first["id"], second["id"]}
    assert saved["business_ids"] == ["future-business-reference"]
    by_logical_name = client.get(
        f"/api/managers/{ids['a']}/documents",
        params={"paginated": "true", "q": "管理人营业执照"},
    ).json()
    assert [item["id"] for item in by_logical_name["items"]] == [original_id]

    detail = client.get(
        f"/api/logical-materials/{saved['logical_material_id']}"
    )
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["versions"]) == 1
    assert {
        (item["scope_type"], item["scope_id"])
        for item in detail.json()["scopes"]
    } == {
        ("manager", ids["a"]),
        ("product", first["id"]),
        ("product", second["id"]),
        ("business", "future-business-reference"),
    }

    replacement = client.post(
        f"/api/logical-materials/{saved['logical_material_id']}/versions",
        data={
            "logical_revision": saved["logical_revision"],
            "valid_from": "2027-01-01",
            "valid_until": "2029-12-31",
            "verification_status": "pending_verification",
            "source_type": "manual_upload",
        },
        files={"file": ("营业执照-2027.pdf", b"replacement-original", "application/pdf")},
    )
    assert replacement.status_code == 201, replacement.text
    replacement_body = replacement.json()
    assert [item["version_no"] for item in replacement_body["versions"]] == [2, 1]
    latest, original = replacement_body["versions"]
    assert latest["supersedes_version_id"] == original["id"]
    assert latest["verification_status"] == "pending_verification"
    assert original["document_id"] == original_id
    assert original["sha256"] == original_hash
    assert client.get(f"/api/documents/{original_id}/download").content == b"one-physical-original"
    assert client.get(f"/api/documents/{latest['document_id']}/download").content == b"replacement-original"

    stale = client.post(
        f"/api/logical-materials/{saved['logical_material_id']}/versions",
        data={"logical_revision": saved["logical_revision"]},
        files={"file": ("stale.pdf", b"stale", "application/pdf")},
    )
    assert stale.status_code == 409

    with app.state.factory() as db:
        versions = list(
            db.scalars(
                select(MaterialVersion)
                .where(MaterialVersion.logical_material_id == saved["logical_material_id"])
                .order_by(MaterialVersion.version_no)
            )
        )
        assert [version.document_id for version in versions] == [original_id, latest["document_id"]]
        actions = set(
            db.scalars(
                select(AuditEvent.action).where(
                    AuditEvent.manager_id == ids["a"],
                    AuditEvent.action.in_([
                        "document.material_organized",
                        "material.version_created",
                    ]),
                )
            )
        )
        assert actions == {"document.material_organized", "material.version_created"}


def test_identical_version_bytes_reuse_storage_and_direct_access_stays_protected(env):
    app, client, ids = env
    login(client)
    p = product(client, ids["a"], "VERSION03")
    content = b"same-content-stored-once"
    uploaded = upload(client, ids["a"], content)
    saved = client.put(
        f"/api/documents/{uploaded['id']}/material",
        json=organize(uploaded, [p["id"]]),
    ).json()
    replacement = client.post(
        f"/api/logical-materials/{saved['logical_material_id']}/versions",
        data={"logical_revision": saved["logical_revision"]},
        files={"file": ("同内容-新文件名.pdf", content, "application/pdf")},
    )
    assert replacement.status_code == 201, replacement.text
    latest, original = replacement.json()["versions"]
    with app.state.factory.begin() as db:
        latest_doc = db.get(Document, latest["document_id"])
        original_doc = db.get(Document, original["document_id"])
        assert latest_doc.id != original_doc.id
        assert latest_doc.storage_key == original_doc.storage_key
        assert len(list(Path(app.state.settings.storage).rglob(original_doc.sha256))) == 1
        db.add(ProductGrant(user_id=ids["fund"], product_id=p["id"]))

    login(client, "fund")
    assert client.get(f"/api/logical-materials/{saved['logical_material_id']}").status_code == 403
    assert client.get(f"/api/documents/{latest['document_id']}/download").status_code == 403

    login(client, "colleague")
    assert client.get(f"/api/logical-materials/{saved['logical_material_id']}").status_code == 200
    assert client.get(f"/api/documents/{latest['document_id']}/download").status_code == 403


def test_version_state_is_revision_protected_and_audited(env):
    app, client, ids = env
    login(client)
    uploaded = upload(client, ids["a"])
    detail = client.get(
        f"/api/logical-materials/{uploaded['logical_material_id']}"
    ).json()
    version = detail["versions"][0]
    changed = client.put(
        f"/api/material-versions/{version['id']}/state",
        json={
            "revision": version["revision"],
            "valid_from": "2026-09-01",
            "valid_until": "2026-09-30",
            "verification_status": "disabled",
            "reason": "历史原件不再适用",
        },
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["versions"][0]["revision"] == version["revision"] + 1
    stale = client.put(
        f"/api/material-versions/{version['id']}/state",
        json={
            "revision": version["revision"],
            "valid_from": None,
            "valid_until": None,
            "verification_status": "valid",
            "reason": "过期并发提交",
        },
    )
    assert stale.status_code == 409
    with app.state.factory() as db:
        state = db.get(MaterialVersionState, version["id"])
        assert state.verification_status == "disabled"
        event = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "material.version_state_updated",
                AuditEvent.object_id == version["id"],
            )
        )
        assert event.details["reason"] == "历史原件不再适用"


def test_material_version_binding_is_database_append_only(env):
    app, client, ids = env
    login(client)
    uploaded = upload(client, ids["a"])
    with pytest.raises(DBAPIError):
        with app.state.engine.begin() as connection:
            connection.execute(
                text("UPDATE material_versions SET version_no=99 WHERE id=:id"),
                {"id": uploaded["material_version_id"]},
            )
    with app.state.factory() as db:
        version = db.get(MaterialVersion, uploaded["material_version_id"])
        assert version.version_no == 1
        assert version.document_id == uploaded["id"]
