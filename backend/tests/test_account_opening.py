import csv
import io
import zipfile

from sqlalchemy import select

from app.models import AccountOpeningPackage, AuditEvent, CustodianFeedback
from conftest import login, product


def upload_material(client, manager_id, filename, payload, material_type, **fields):
    data = {
        "category": fields.pop("category", "custody_account"),
        "material_type": material_type,
        "verification_status": fields.pop("verification_status", "valid"),
        **fields,
    }
    response = client.post(
        f"/api/managers/{manager_id}/documents/bulk",
        data=data,
        files=[("files", (filename, payload, "application/pdf"))],
    )
    assert response.status_code == 200, response.text
    result = response.json()["results"][0]
    assert result["status"] == "created"
    return result


def create_foundation(env):
    app, client, ids = env
    login(client)
    linked = product(client, ids["a"], "OPEN01")
    ready = upload_material(
        client, ids["a"], "营业执照.pdf", b"manager-ready", "institution_certificate",
        manager_scope="true", valid_until="2030-12-31",
    )
    pending = upload_material(
        client, ids["a"], "产品证明.pdf", b"product-pending", "product_certificate",
        product_ids=linked["id"], verification_status="pending_verification",
    )
    expired = upload_material(
        client, ids["a"], "印鉴.pdf", b"expired-seal", "product_seal",
        product_ids=linked["id"], valid_until="2020-01-01",
    )
    custodian = client.post(f"/api/managers/{ids['a']}/custodians", json={
        "name": "测试托管银行", "code": "TEST-BANK", "contact_name": "运营窗口",
    })
    assert custodian.status_code == 201, custodian.text
    template = client.post(f"/api/managers/{ids['a']}/account-opening/templates", json={
        "custodian_id": custodian.json()["id"],
        "account_type": "托管账户",
        "name": "托管账户开户清单",
        "effective_from": "2020-01-01",
        "items": [
            {
                "item_key": "license", "label": "管理人营业执照", "required": True,
                "material_type": "institution_certificate", "scope_type": "manager",
                "minimum_valid_days": 30, "allowed_extensions": ["pdf"], "copies": 2,
                "output_filename": "通用资料.pdf", "directory_path": "01-管理人", "sort_order": 1,
            },
            {
                "item_key": "product", "label": "产品证明", "required": True,
                "material_type": "product_certificate", "scope_type": "product",
                "allowed_extensions": [".pdf"], "copies": 1,
                "output_filename": "{product_code}-产品证明", "directory_path": "02-产品", "sort_order": 2,
            },
            {
                "item_key": "seal", "label": "产品印鉴", "required": True,
                "material_type": "product_seal", "scope_type": "product",
                "allowed_extensions": [".pdf"], "copies": 1,
                "output_filename": "通用资料.pdf", "directory_path": "02-产品", "sort_order": 3,
            },
            {
                "item_key": "optional", "label": "其他可选资料", "required": False,
                "material_type": "other_optional", "scope_type": "product",
                "copies": 1, "output_filename": "其他资料", "directory_path": "03-其他", "sort_order": 4,
            },
        ],
    })
    assert template.status_code == 201, template.text
    batch = client.post(f"/api/managers/{ids['a']}/account-opening/batches", json={
        "product_id": linked["id"], "custodian_id": custodian.json()["id"],
        "account_type": "托管账户",
    })
    assert batch.status_code == 201, batch.text
    return app, client, ids, linked, custodian.json(), template.json(), batch.json(), ready, pending, expired


def test_matching_accept_replace_frozen_package_feedback_and_audit(env):
    app, client, ids, linked, custodian, template, batch, ready, pending, expired = create_foundation(env)
    assert {item["label"]: item["quality_status"] for item in batch["items"]} == {
        "管理人营业执照": "ready",
        "产品证明": "needs_confirmation",
        "产品印鉴": "expired",
        "其他可选资料": "missing",
    }
    ready_item = next(item for item in batch["items"] if item["label"] == "管理人营业执照")
    pending_item = next(item for item in batch["items"] if item["label"] == "产品证明")
    expired_item = next(item for item in batch["items"] if item["label"] == "产品印鉴")

    refused = client.post(f"/api/account-opening/batches/{batch['id']}/accept", json={
        "revision": batch["revision"], "item_ids": [pending_item["id"]],
    })
    assert refused.status_code == 422
    accepted = client.post(f"/api/account-opening/batches/{batch['id']}/accept", json={
        "revision": batch["revision"], "item_ids": [ready_item["id"], pending_item["id"]],
        "accept_pending_verification": True, "reason": "已向托管窗口核对，允许本批使用",
    })
    assert accepted.status_code == 200, accepted.text
    batch = accepted.json()
    blocked = client.post(f"/api/account-opening/batches/{batch['id']}/packages", json={
        "revision": batch["revision"], "package_kind": "initial",
    })
    assert blocked.status_code == 422

    replacement = upload_material(
        client, ids["a"], "新印鉴.pdf", b"new-seal", "product_seal",
        product_ids=linked["id"], valid_until="2032-01-01",
    )
    replaced = client.post(
        f"/api/account-opening/batches/{batch['id']}/items/{expired_item['id']}/replace",
        json={
            "revision": batch["revision"], "version_id": replacement["version_id"],
            "reason": "替换为已核验的新印鉴",
        },
    )
    assert replaced.status_code == 200, replaced.text
    batch = replaced.json()
    created = client.post(f"/api/account-opening/batches/{batch['id']}/packages", json={
        "revision": batch["revision"], "package_kind": "initial",
    })
    assert created.status_code == 201, created.text
    package = created.json()
    first_download = client.get("/api" + package["download_url"])
    assert first_download.status_code == 200
    frozen_bytes = first_download.content
    with zipfile.ZipFile(io.BytesIO(frozen_bytes)) as archive:
        assert archive.namelist() == [
            "01-管理人/通用资料.pdf", "01-管理人/通用资料-副本2.pdf",
            "02-产品/OPEN01-产品证明.pdf", "02-产品/通用资料.pdf", "文件清单.csv",
        ]
        manifest = list(csv.DictReader(io.StringIO(archive.read("文件清单.csv").decode("utf-8-sig"))))
        assert {row["version_id"] for row in manifest} == {
            ready["version_id"], pending["version_id"], replacement["version_id"]
        }

    # New template/material activity cannot rewrite the package or its manifest.
    second_template = client.post(f"/api/managers/{ids['a']}/account-opening/templates", json={
        "custodian_id": custodian["id"], "account_type": "托管账户",
        "name": "新版清单", "effective_from": "2026-01-01",
        "items": [{
            "item_key": "license", "label": "新版营业执照", "required": True,
            "material_type": "institution_certificate", "scope_type": "manager",
            "copies": 1, "output_filename": "新版资料", "directory_path": "新版",
        }],
    })
    assert second_template.status_code == 201
    assert client.get("/api" + package["download_url"]).content == frozen_bytes

    current = client.get(f"/api/account-opening/batches/{batch['id']}").json()
    requested = next(item for item in current["items"] if item["label"] == "产品印鉴")
    feedback = client.post(f"/api/account-opening/batches/{batch['id']}/feedback", json={
        "revision": current["revision"], "feedback_type": "supplement_required",
        "content": "请补交盖章页", "requested_item_ids": [requested["id"]],
    })
    assert feedback.status_code == 201, feedback.text
    batch = feedback.json()
    supplement = client.post(f"/api/account-opening/batches/{batch['id']}/packages", json={
        "revision": batch["revision"], "package_kind": "supplement",
    })
    assert supplement.status_code == 201, supplement.text
    with zipfile.ZipFile(io.BytesIO(client.get("/api" + supplement.json()["download_url"]).content)) as archive:
        assert archive.namelist() == ["02-产品/通用资料.pdf", "文件清单.csv"]

    with app.state.factory() as db:
        records = list(db.scalars(select(AccountOpeningPackage).where(
            AccountOpeningPackage.batch_id == batch["id"]
        ).order_by(AccountOpeningPackage.round_no)))
        assert [value.package_kind for value in records] == ["initial", "supplement"]
        assert records[0].manifest_json["items"][0]["version_id"] == ready["version_id"]
        assert db.scalar(select(CustodianFeedback.id).where(CustodianFeedback.batch_id == batch["id"]))
        actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.manager_id == ids["a"])))
        assert {
            "custodian.created", "account_opening.template_version_created",
            "account_opening.batch_created", "account_opening.items_accepted",
            "account_opening.item_replaced", "account_opening.package_created",
            "account_opening.package_downloaded", "account_opening.feedback_recorded",
        }.issubset(actions)


def test_opening_permissions_and_template_validation(env):
    _, client, ids, linked, custodian, _, batch, *_ = create_foundation(env)
    login(client, "colleague")
    visible = client.get(f"/api/account-opening/batches/{batch['id']}")
    assert visible.status_code == 200
    # No download permission, and package creation is never allowed through a writable endpoint.
    assert client.post(f"/api/account-opening/batches/{batch['id']}/packages", json={
        "revision": batch["revision"], "package_kind": "initial",
    }).status_code == 403
    login(client, "fund")
    assert client.get(f"/api/account-opening/batches/{batch['id']}").status_code == 403
    login(client, "outsider")
    assert client.get(f"/api/managers/{ids['a']}/custodians").status_code == 403

    login(client)
    investor_template = client.post(f"/api/managers/{ids['a']}/account-opening/templates", json={
        "custodian_id": custodian["id"], "account_type": "投资者账户",
        "name": "投资者资料模板", "effective_from": "2020-01-01",
        "items": [{
            "item_key": "identity", "label": "投资者身份证明", "required": True,
            "material_type": "identity_document", "scope_type": "investor",
            "copies": 1, "output_filename": "投资者证明", "directory_path": "投资者",
        }],
    })
    assert investor_template.status_code == 201
    missing_context = client.post(f"/api/managers/{ids['a']}/account-opening/batches", json={
        "product_id": linked["id"], "custodian_id": custodian["id"],
        "account_type": "投资者账户", "investor_id": None, "account_id": None,
    })
    assert missing_context.status_code == 201, missing_context.text
    assert missing_context.json()["items"][0]["quality_status"] == "missing"

    bad = client.post(f"/api/managers/{ids['a']}/account-opening/templates", json={
        "custodian_id": "not-found", "account_type": "非法", "name": "非法",
        "effective_from": "2020-01-01",
        "items": [{
            "item_key": "bad", "label": "非法路径", "material_type": "other",
            "scope_type": "manager", "output_filename": "../secret.pdf",
        }],
    })
    assert bad.status_code == 422
