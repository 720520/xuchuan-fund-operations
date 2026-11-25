"""Phase-seven cross-module trial path using only isolated synthetic fixtures."""

import io
import zipfile
from datetime import timedelta
from email.message import EmailMessage

from sqlalchemy import select

from app.mail_sync import ingest_message
from app.models import Mailbox, OperationWorkItem
from app.operation_rules import local_today
from conftest import login, product


def _rule(effective_from, note):
    return {
        "effective_from": effective_from,
        "share_class_ids": [],
        "custodian_name": "联调托管机构",
        "registrar_name": "联调登记机构",
        "administrator_name": "联调行政服务机构",
        "closed_ended": False,
        "closed_period_end": None,
        "subscription_rule": {
            "mode": "manual", "weekdays": [], "holiday_policy": "skip",
            "same_week_only": False, "cutoff": "15:00",
        },
        "redemption_rule": {
            "mode": "monthly_nth_weekday", "weekdays": [2], "nth": 2,
            "holiday_policy": "postpone", "same_week_only": True, "cutoff": "15:00",
        },
        "subscription_confirm_offset": 1,
        "subscription_confirm_basis": "trading_day",
        "redemption_confirm_offset": 2,
        "redemption_confirm_basis": "trading_day",
        "redemption_payment_offset": 5,
        "redemption_payment_basis": "trading_day",
        "nav_frequency": "daily",
        "disclosure_frequency": "event_driven",
        "disclosure_months": [],
        "disclosure_day": None,
        "term_end": None,
        "source_document_id": None,
        "source_page": None,
        "source_note": note,
    }


def test_two_operator_trial_flow_keeps_frozen_evidence_and_rules(env):
    app, client, ids = env
    login(client)
    first_product = product(client, ids["a"], "TRIAL-A")
    second_product = product(client, ids["a"], "TRIAL-B")

    common = client.post(
        f"/api/managers/{ids['a']}/documents/bulk",
        data={
            "category": "filing",
            "material_type": "institution_certificate",
            "manager_scope": "true",
            "product_ids": [first_product["id"], second_product["id"]],
            "verification_status": "valid",
            "valid_until": "2030-12-31",
        },
        files=[("files", ("管理人证照.pdf", b"common-v1", "application/pdf"))],
    )
    assert common.status_code == 200, common.text
    common_item = common.json()["results"][0]
    assert common_item["status"] == "created"
    for product_item in (first_product, second_product):
        found = client.get(f"/api/managers/{ids['a']}/documents", params={
            "paginated": "true", "product_id": product_item["id"],
            "material_type": "institution_certificate",
        }).json()["items"]
        assert [document["id"] for document in found] == [common_item["document_id"]]

    first_rule = client.post(
        f"/api/products/{first_product['id']}/operation-rules",
        json=_rule("2026-09-01", "联调规则第一版"),
    )
    assert first_rule.status_code == 201, first_rule.text
    first_rule_id = first_rule.json()["id"]
    investor = client.post(f"/api/managers/{ids['a']}/investors", json={
        "revision": 0, "investor_type": "individual", "display_name": "联调投资者",
        "status": "confirmed", "source": "manual", "product_ids": [first_product["id"]],
        "notes": "",
    }).json()
    created = client.post(f"/api/managers/{ids['a']}/business-matters", json={
        "product_id": first_product["id"], "investor_id": investor["id"],
        "share_id": first_product["shares"][0]["id"], "business_type": "redemption",
        "open_date": "2026-10-14", "application_date": "2026-10-14",
        "requested_amount": "100000", "external_business_ref": "FLOW-001",
        "source_document_id": common_item["document_id"], "source_document_role": "application",
        "notes": "阶段七联调赎回",
    })
    assert created.status_code == 200, created.text
    matter = created.json()
    assert matter["operation_rule_version_id"] == first_rule_id

    message = EmailMessage()
    message["Subject"] = "FLOW-001 赎回确认"
    message["From"] = "operations@custodian.invalid"
    message.set_content("请核对赎回确认单")
    message.add_attachment(
        b"confirmation-v1", maintype="application", subtype="pdf",
        filename="赎回确认_FLOW-001.pdf",
    )
    with app.state.factory.begin() as session:
        box = Mailbox(
            manager_id=ids["a"], label="联调只读邮箱", env_prefix="TRIAL_MAIL",
            since="2026-01-01", enabled=True,
        )
        session.add(box)
        session.flush()
        ingest_message(session, app.state.settings, box, "1", "trial-1", message.as_bytes())
    route = client.get(
        f"/api/managers/{ids['a']}/mail-attachment-routes",
        params={"q": "FLOW-001"},
    ).json()["items"][0]
    assert route["candidates"][0]["business_matter_id"] == matter["id"]
    confirmed = client.post("/api/mail-attachment-routes/confirm-batch", json={
        "items": [{
            "route_id": route["id"], "route_revision": route["revision"],
            "business_matter_id": matter["id"], "matter_revision": matter["revision"],
        }],
        "reason": "联调人工核对业务编号和产品", "save_rule": False,
    })
    assert confirmed.status_code == 200, confirmed.text
    matter = client.get(f"/api/business-matters/{matter['id']}").json()

    payment = client.post(
        f"/api/managers/{ids['a']}/documents",
        files={"file": ("付款凭证.pdf", b"payment-v1", "application/pdf")},
    ).json()
    linked = client.post(f"/api/business-matters/{matter['id']}/documents", json={
        "revision": matter["revision"], "document_id": payment["id"], "evidence_role": "payment",
    })
    assert linked.status_code == 200, linked.text
    matter = linked.json()
    evidence_package = client.post(
        f"/api/business-matters/{matter['id']}/evidence-packages",
        json={"revision": matter["revision"], "note": "联调冻结包"},
    )
    assert evidence_package.status_code == 201, evidence_package.text
    package = evidence_package.json()
    package_bytes = client.get("/api" + package["download_url"]).content
    with zipfile.ZipFile(io.BytesIO(package_bytes)) as archive:
        assert {"业务事项.json", "时间线.csv", "文件清单.csv"} <= set(archive.namelist())
        assert any(name.endswith("赎回确认_FLOW-001.pdf") for name in archive.namelist())
        assert any(name.endswith("付款凭证.pdf") for name in archive.namelist())

    custodian = client.post(f"/api/managers/{ids['a']}/custodians", json={
        "name": "联调托管银行", "code": "TRIAL-BANK", "contact_name": "开户窗口",
    }).json()
    template = client.post(f"/api/managers/{ids['a']}/account-opening/templates", json={
        "custodian_id": custodian["id"], "account_type": "托管账户",
        "name": "联调开户清单", "effective_from": "2026-01-01",
        "items": [{
            "item_key": "license", "label": "管理人证照", "required": True,
            "material_type": "institution_certificate", "scope_type": "manager",
            "minimum_valid_days": 30, "allowed_extensions": [".pdf"], "copies": 1,
            "output_filename": "管理人证照.pdf", "directory_path": "01-管理人", "sort_order": 1,
        }],
    })
    assert template.status_code == 201, template.text
    batch = client.post(f"/api/managers/{ids['a']}/account-opening/batches", json={
        "product_id": first_product["id"], "custodian_id": custodian["id"],
        "account_type": "托管账户",
    }).json()
    accepted = client.post(f"/api/account-opening/batches/{batch['id']}/accept", json={
        "revision": batch["revision"], "item_ids": [batch["items"][0]["id"]],
    })
    assert accepted.status_code == 200, accepted.text
    opening_package = client.post(f"/api/account-opening/batches/{batch['id']}/packages", json={
        "revision": accepted.json()["revision"], "package_kind": "initial",
    })
    assert opening_package.status_code == 201, opening_package.text

    missing_template = client.post(f"/api/managers/{ids['a']}/account-opening/templates", json={
        "custodian_id": custodian["id"], "account_type": "缺件账户",
        "name": "缺件联调清单", "effective_from": "2026-01-01",
        "items": [{
            "item_key": "missing", "label": "待补资料", "required": True,
            "material_type": "never_uploaded", "scope_type": "product", "copies": 1,
            "output_filename": "待补资料.pdf", "directory_path": "待补", "sort_order": 1,
        }],
    })
    assert missing_template.status_code == 201, missing_template.text
    client.post(f"/api/managers/{ids['a']}/account-opening/batches", json={
        "product_id": first_product["id"], "custodian_id": custodian["id"],
        "account_type": "缺件账户",
    })
    today = local_today()
    with app.state.factory.begin() as session:
        session.add_all([
            OperationWorkItem(
                manager_id=ids["a"], product_id=first_product["id"], kind="rule_confirmation",
                business_date=today.isoformat(), title="等待托管反馈", status="waiting",
                waiting_on="custodian", uncertain=False, uncertainty_reason="",
                target_type="business", target_id=matter["id"], details={}, dedup_key="trial-waiting",
            ),
            OperationWorkItem(
                manager_id=ids["a"], product_id=first_product["id"], kind="rule_confirmation",
                business_date=(today - timedelta(days=1)).isoformat(), title="逾期联调事项", status="open",
                uncertain=False, uncertainty_reason="", target_type="product",
                target_id=first_product["id"], details={}, dedup_key="trial-overdue",
            ),
        ])
    workbench = client.get(f"/api/managers/{ids['a']}/operations-workbench").json()
    assert workbench["counts"]["waiting_external"] >= 1
    assert workbench["counts"]["missing_materials"] >= 1
    assert workbench["counts"]["overdue"] >= 1

    second_rule = client.post(
        f"/api/products/{first_product['id']}/operation-rules",
        json=_rule("2026-11-01", "联调规则第二版"),
    )
    assert second_rule.status_code == 201, second_rule.text
    replacement = client.post(
        f"/api/logical-materials/{common_item['logical_material_id']}/versions",
        data={"logical_revision": 1},
        files={"file": ("管理人证照.pdf", b"common-v2", "application/pdf")},
    )
    assert replacement.status_code == 201, replacement.text
    historical = client.get(f"/api/business-matters/{matter['id']}").json()
    assert historical["operation_rule_version_id"] == first_rule_id
    assert common_item["document_id"] in {entry["document_id"] for entry in historical["documents"]}
    assert client.get("/api" + package["download_url"]).content == package_bytes
