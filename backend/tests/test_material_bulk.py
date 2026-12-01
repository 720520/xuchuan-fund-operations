import csv
import io
import zipfile
from pathlib import Path
from datetime import date, timedelta

from sqlalchemy import select

from app.material_bulk import _csv_safe
from app.models import AuditEvent, Document, MaterialExport, MaterialVersion
from conftest import login, product


def test_manifest_csv_values_neutralize_spreadsheet_formulas():
    assert _csv_safe("=HYPERLINK('x')") == "'=HYPERLINK('x')"
    assert _csv_safe("普通文件.pdf") == "普通文件.pdf"


def test_bulk_upload_isolated_results_duplicate_reuse_and_combined_search(env):
    app, client, ids = env
    login(client)
    linked = product(client, ids["a"], "BULK01")
    response = client.post(
        f"/api/managers/{ids['a']}/documents/bulk",
        data={
            "category": "filing",
            "material_type": "institution_certificate",
            "manager_scope": "true",
            "product_ids": linked["id"],
            "valid_from": (date.today() - timedelta(days=30)).isoformat(),
            "valid_until": (date.today() + timedelta(days=15)).isoformat(),
            "verification_status": "valid",
        },
        files=[
            ("files", ("证照.pdf", b"same-original", "application/pdf")),
            ("files", ("证照.pdf", b"same-original", "application/pdf")),
            ("files", ("空文件.pdf", b"", "application/pdf")),
            ("files", ("证照.pdf", b"different-original", "application/pdf")),
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"] == {
        "created": 1,
        "duplicate_reused": 1,
        "conflict": 1,
        "failed": 1,
    }
    created = [item for item in body["results"] if item["status"] in {"created", "duplicate_reused"}]
    assert created[1]["storage_reused"] is True
    with app.state.factory() as db:
        docs = list(db.scalars(select(Document).where(Document.id.in_([item["document_id"] for item in created]))))
        assert len({document.storage_key for document in docs}) == 1
        assert len(list(Path(app.state.settings.storage).rglob(docs[0].sha256))) == 1

    filtered = client.get(
        f"/api/managers/{ids['a']}/documents",
        params={
            "paginated": "true",
            "product_id": linked["id"],
            "material_type": "institution_certificate",
            "verification_status": "valid",
            "expiry": "expiring_30",
        },
    )
    assert filtered.status_code == 200, filtered.text
    assert {item["id"] for item in filtered.json()["items"]} == {
        item["document_id"] for item in created
    }
    reusable = client.get(
        f"/api/managers/{ids['a']}/documents",
        params={"paginated": "true", "quick_filter": "manager_reusable"},
    )
    assert {item["id"] for item in reusable.json()["items"]} >= {
        item["document_id"] for item in created
    }


def test_basket_preflight_zip_manifest_permissions_and_audit(env):
    app, client, ids = env
    login(client)
    response = client.post(
        f"/api/managers/{ids['a']}/documents/bulk",
        data={"category": "contract", "verification_status": "pending_verification"},
        files=[
            ("files", ("同名合同.pdf", b"same-contract", "application/pdf")),
            ("files", ("同名合同.pdf", b"same-contract", "application/pdf")),
        ],
    )
    assert response.status_code == 200, response.text
    versions = [item["version_id"] for item in response.json()["results"]]
    basket = client.post(
        f"/api/managers/{ids['a']}/material-basket/items",
        json={"version_ids": versions},
    )
    assert basket.status_code == 200, basket.text
    basket_body = basket.json()
    assert len(basket_body["items"]) == 2
    assert {issue["code"] for issue in basket_body["issues"]} == {
        "pending_verification", "duplicate_content", "filename_conflict"
    }
    assert [item["output_filename"] for item in basket_body["items"]] == [
        "同名合同.pdf", "同名合同 (2).pdf"
    ]

    refused = client.post(
        f"/api/managers/{ids['a']}/material-exports",
        json={"revision": basket_body["revision"], "accept_warnings": False},
    )
    assert refused.status_code == 422
    created = client.post(
        f"/api/managers/{ids['a']}/material-exports",
        json={"revision": basket_body["revision"], "accept_warnings": True},
    )
    assert created.status_code == 201, created.text
    export = created.json()
    downloaded = client.get("/api" + export["download_url"])
    assert downloaded.status_code == 200
    with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
        assert archive.namelist() == ["同名合同.pdf", "同名合同 (2).pdf", "资料清单.csv"]
        manifest = list(csv.DictReader(io.StringIO(archive.read("资料清单.csv").decode("utf-8-sig"))))
        assert [row["output_filename"] for row in manifest] == ["同名合同.pdf", "同名合同 (2).pdf"]
        assert all(row["sha256"] for row in manifest)
    with app.state.factory() as db:
        record = db.get(MaterialExport, export["id"])
        assert len(record.manifest_json["items"]) == 2
        actions = set(db.scalars(select(AuditEvent.action).where(
            AuditEvent.object_id.in_([record.id, basket_body["basket_id"]])
        )))
        assert "material.export_created" in actions
        assert "material.export_downloaded" in actions

    login(client, "colleague")
    colleague_basket = client.post(
        f"/api/managers/{ids['a']}/material-basket/items",
        json={"version_ids": [versions[0]]},
    )
    assert colleague_basket.status_code == 200
    assert client.post(
        f"/api/managers/{ids['a']}/material-exports",
        json={"revision": colleague_basket.json()["revision"], "accept_warnings": True},
    ).status_code == 403

    login(client, "outsider")
    assert client.post(
        f"/api/managers/{ids['a']}/material-basket/items",
        json={"version_ids": [versions[0]]},
    ).status_code == 403


def test_expired_item_blocks_export_and_basket_freezes_selected_version(env):
    app, client, ids = env
    login(client)
    uploaded = client.post(
        f"/api/managers/{ids['a']}/documents/bulk",
        data={
            "category": "other",
            "verification_status": "valid",
            "valid_until": "2020-01-01",
        },
        files=[("files", ("过期资料.pdf", b"expired", "application/pdf"))],
    ).json()["results"][0]
    basket = client.post(
        f"/api/managers/{ids['a']}/material-basket/items",
        json={"version_ids": [uploaded["version_id"]]},
    ).json()
    assert basket["items"][0]["version_id"] == uploaded["version_id"]
    assert basket["can_export"] is False
    assert basket["issues"][0]["code"] == "expired"
    blocked = client.post(
        f"/api/managers/{ids['a']}/material-exports",
        json={"revision": basket["revision"], "accept_warnings": True},
    )
    assert blocked.status_code == 422
    with app.state.factory() as db:
        assert db.get(MaterialVersion, uploaded["version_id"]).document_id == uploaded["document_id"]


def test_large_upload_rejected_without_record_and_small_retry_succeeds(env):
    app, client, ids = env
    login(client)
    oversized = b"x" * (app.state.settings.max_upload + 1024 * 1024 + 1)
    rejected = client.post(
        f"/api/managers/{ids['a']}/documents",
        files={"file": ("超限原件.pdf", oversized, "application/pdf")},
    )
    assert rejected.status_code == 413
    with app.state.factory() as session:
        assert not session.scalar(select(Document.id).where(Document.filename == "超限原件.pdf"))
    retried = client.post(
        f"/api/managers/{ids['a']}/documents",
        files={"file": ("重试原件.pdf", b"small-retry", "application/pdf")},
    )
    assert retried.status_code == 201, retried.text


def test_zip_integrity_failure_leaves_no_record_and_can_retry(env):
    app, client, ids = env
    login(client)
    uploaded = client.post(
        f"/api/managers/{ids['a']}/documents/bulk",
        data={"category": "other", "verification_status": "valid"},
        files=[("files", ("恢复测试.pdf", b"verified-original", "application/pdf"))],
    ).json()["results"][0]
    basket = client.post(
        f"/api/managers/{ids['a']}/material-basket/items",
        json={"version_ids": [uploaded["version_id"]]},
    ).json()
    with app.state.factory() as session:
        document = session.get(Document, uploaded["document_id"])
        original_path = app.state.settings.storage / document.storage_key
    original_path.chmod(0o640)
    original_path.write_bytes(b"corrupted")
    original_path.chmod(0o440)
    failed = client.post(
        f"/api/managers/{ids['a']}/material-exports",
        json={"revision": basket["revision"], "accept_warnings": True},
    )
    assert failed.status_code == 503
    with app.state.factory() as session:
        assert not list(session.scalars(select(MaterialExport)))
    export_dir = app.state.settings.storage / ids["a"] / "material-exports"
    assert not list(export_dir.glob("building-*.zip"))

    original_path.chmod(0o640)
    original_path.write_bytes(b"verified-original")
    original_path.chmod(0o440)
    retried = client.post(
        f"/api/managers/{ids['a']}/material-exports",
        json={"revision": basket["revision"], "accept_warnings": True},
    )
    assert retried.status_code == 201, retried.text
