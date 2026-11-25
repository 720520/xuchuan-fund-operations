from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from app.models import (
    AccountOpeningPackage,
    BusinessMatter,
    BusinessMatterPackage,
    Document,
    EffectiveNav,
    ExceptionTask,
    MailAttachmentRoute,
    MailItem,
    MaterialVersion,
    NavRecord,
    Product,
    ProductOperationRuleVersion,
    ShareClass,
    User,
)
from app.services import add_nav
from conftest import ORIGIN, login, nav_data, product
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_account_opening import create_foundation, upload_material


def postgres_only(app):
    if app.state.engine.dialect.name != "postgresql":
        pytest.skip("requires PostgreSQL row locks")


def test_concurrent_shared_resolution_only_one_member_wins(env):
    app, client, ids = env
    postgres_only(app)
    login(client)
    p = product(client, ids["a"])
    client.post(f"/api/managers/{ids['a']}/nav", json=nav_data(p, "1.05"))
    record = client.post(
        f"/api/managers/{ids['a']}/nav", json=nav_data(p, "1.10")
    ).json()
    issue = client.get(f"/api/managers/{ids['a']}/tasks").json()[0]
    barrier = Barrier(2)

    def resolve_as(name):
        with TestClient(app, headers={"origin": ORIGIN}) as c:
            login(c, name)
            barrier.wait(timeout=10)
            return c.post(
                f"/api/tasks/{issue['id']}/resolve",
                json={
                    "record_id": record["id"],
                    "revision": issue["revision"],
                    "reason": "并发共享处理测试",
                },
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(resolve_as, ["ops", "colleague"]))
    assert sorted(results) == [200, 409]


def test_concurrent_nav_has_one_effective_and_one_conflict(env):
    app, client, ids = env
    postgres_only(app)
    login(client)
    p = product(client, ids["a"])
    barrier = Barrier(2)

    def receive(value):
        with app.state.factory.begin() as db:
            fund = db.get(Product, p["id"])
            share = db.get(ShareClass, p["shares"][0]["id"])
            actor = db.get(User, ids["ops"])
            barrier.wait(timeout=10)
            add_nav(db, ids["a"], fund, share, nav_data(p, value), actor)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(receive, ["1.1", "1.2"]))
    with app.state.factory() as db:
        assert len(list(db.scalars(select(NavRecord)))) == 2
        assert len(list(db.scalars(select(EffectiveNav)))) == 1
        assert (
            len(
                list(
                    db.scalars(
                        select(ExceptionTask).where(ExceptionTask.kind == "conflict")
                    )
                )
            )
            == 1
        )


def test_concurrent_resend_notes_do_not_overwrite(env):
    from datetime import date
    from app.receipts import check_receipts
    app, client, ids = env
    postgres_only(app)
    login(client)
    p = product(client, ids["a"])
    with app.state.factory.begin() as db:
        check_receipts(db, ids["a"], on_date=date(2026, 8, 28))
    issue = client.get(f"/api/managers/{ids['a']}/tasks").json()[0]
    barrier = Barrier(2)

    def resend_as(name):
        with TestClient(app, headers={"origin": ORIGIN}) as c:
            login(c, name)
            barrier.wait(timeout=10)
            return c.post(f"/api/tasks/{issue['id']}/custodian-resend", json={
                "revision": issue["revision"], "reason": "已在托管平台补发",
            }).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(resend_as, ["ops", "colleague"])) == [200, 409]
    assert client.get(f"/api/managers/{ids['a']}/tasks").json()[0]["status"] == "open"


def test_receipt_scheduler_and_incoming_nav_share_a_lock(env):
    from datetime import date
    from app.receipts import check_receipts
    from app.models import ReceiptExpectation
    app, client, ids = env
    postgres_only(app)
    login(client)
    p = product(client, ids["a"])
    barrier = Barrier(2)

    def work(kind):
        with app.state.factory.begin() as db:
            barrier.wait(timeout=10)
            if kind == "schedule":
                check_receipts(db, ids["a"], on_date=date(2026, 8, 28))
            else:
                add_nav(db, ids["a"], db.get(Product, p["id"]),
                        db.get(ShareClass, p["shares"][0]["id"]), nav_data(p))

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(work, ["schedule", "receive"]))
    with app.state.factory() as db:
        assert len(list(db.scalars(select(ReceiptExpectation)))) == 1
        assert db.scalar(select(ReceiptExpectation)).received_at
        assert not list(db.scalars(select(ExceptionTask).where(ExceptionTask.status != "resolved")))


def test_concurrent_material_version_numbers_do_not_collide_or_overwrite(env):
    app, client, ids = env
    postgres_only(app)
    login(client)
    uploaded = client.post(
        f"/api/managers/{ids['a']}/documents",
        files={"file": ("v1.pdf", b"version-one", "application/pdf")},
    ).json()
    barrier = Barrier(2)

    def replace_as(name):
        with TestClient(app, headers={"origin": ORIGIN}) as concurrent_client:
            login(concurrent_client, name)
            barrier.wait(timeout=10)
            return concurrent_client.post(
                f"/api/logical-materials/{uploaded['logical_material_id']}/versions",
                data={"logical_revision": uploaded["logical_revision"]},
                files={"file": (f"{name}.pdf", name.encode(), "application/pdf")},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(replace_as, ["ops", "colleague"])) == [201, 409]
    with app.state.factory() as db:
        versions = list(
            db.scalars(
                select(MaterialVersion)
                .where(MaterialVersion.logical_material_id == uploaded["logical_material_id"])
                .order_by(MaterialVersion.version_no)
            )
        )
        assert [version.version_no for version in versions] == [1, 2]


def test_concurrent_business_matter_revision_only_one_transition_wins(env):
    app, client, ids = env
    postgres_only(app)
    login(client)
    owned_product = product(client, ids["a"], "CONCURRENT-BM")
    investor = client.post(
        f"/api/managers/{ids['a']}/investors",
        json={
            "revision": 0,
            "investor_type": "individual",
            "display_name": "并发业务事项投资者",
            "status": "confirmed",
            "source": "manual",
            "product_ids": [owned_product["id"]],
            "notes": "",
        },
    ).json()
    matter = client.post(
        f"/api/managers/{ids['a']}/business-matters",
        json={
            "product_id": owned_product["id"],
            "investor_id": investor["id"],
            "share_id": owned_product["shares"][0]["id"],
            "business_type": "purchase",
            "application_date": "2026-09-24",
            "requested_amount": "10000.00",
            "notes": "并发保护测试",
        },
    ).json()
    barrier = Barrier(2)

    def transition_as(name, status):
        with TestClient(app, headers={"origin": ORIGIN}) as concurrent_client:
            login(concurrent_client, name)
            barrier.wait(timeout=10)
            return concurrent_client.post(
                f"/api/business-matters/{matter['id']}/transition",
                json={
                    "revision": matter["revision"],
                    "status": status,
                    "reason": "并发状态变更测试",
                },
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(transition_as, "ops", "applied")
        second = pool.submit(transition_as, "colleague", "accepted")
        assert sorted([first.result(), second.result()]) == [200, 409]


def test_concurrent_business_evidence_package_only_one_revision_wins(env):
    app, client, ids = env
    postgres_only(app)
    login(client)
    owned_product = product(client, ids["a"], "CONCURRENT-PACKAGE")
    investor = client.post(f"/api/managers/{ids['a']}/investors", json={
        "revision": 0, "investor_type": "individual", "display_name": "证据包并发投资者",
        "status": "confirmed", "source": "manual", "product_ids": [owned_product["id"]], "notes": "",
    }).json()
    document = client.post(
        f"/api/managers/{ids['a']}/documents",
        files={"file": ("并发申请单.pdf", b"package-concurrency", "application/pdf")},
    ).json()
    matter = client.post(f"/api/managers/{ids['a']}/business-matters", json={
        "product_id": owned_product["id"], "investor_id": investor["id"],
        "share_id": owned_product["shares"][0]["id"], "business_type": "redemption",
        "application_date": "2026-10-08", "requested_amount": "10000",
        "source_document_id": document["id"], "source_document_role": "application",
        "notes": "证据包并发测试",
    }).json()
    barrier = Barrier(2)

    def generate():
        with TestClient(app, headers={"origin": ORIGIN}) as concurrent_client:
            login(concurrent_client, "ops")
            barrier.wait(timeout=10)
            return concurrent_client.post(
                f"/api/business-matters/{matter['id']}/evidence-packages",
                json={"revision": matter["revision"], "note": "并发生成"},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(generate)
        second = pool.submit(generate)
        assert sorted([first.result(), second.result()]) == [201, 409]
    with app.state.factory() as session:
        assert len(list(session.scalars(select(BusinessMatterPackage).where(
            BusinessMatterPackage.business_matter_id == matter["id"]
        )))) == 1


def test_concurrent_operation_work_item_revision_only_one_update_wins(env, monkeypatch):
    from datetime import date
    monkeypatch.setattr("app.operation_rules.local_today", lambda: date(2026, 9, 14))
    app, client, ids = env
    postgres_only(app)
    login(client)
    owned_product = product(client, ids["a"], "CONCURRENT-OPS-RULE")
    created = client.post(f"/api/products/{owned_product['id']}/operation-rules", json={
        "effective_from": "2026-09-01", "share_class_ids": [],
        "closed_ended": False, "closed_period_end": None,
        "subscription_rule": {"mode": "weekly", "weekdays": [0], "holiday_policy": "skip", "same_week_only": False, "cutoff": "15:00"},
        "redemption_rule": {"mode": "manual", "weekdays": [], "holiday_policy": "skip", "same_week_only": False, "cutoff": "15:00"},
        "subscription_confirm_offset": 1, "subscription_confirm_basis": "trading_day",
        "redemption_confirm_offset": 2, "redemption_confirm_basis": "trading_day",
        "redemption_payment_offset": 5, "redemption_payment_basis": "trading_day",
        "nav_frequency": "daily", "disclosure_frequency": "event_driven",
        "disclosure_months": [], "disclosure_day": None, "term_end": None,
        "source_document_id": None, "source_page": None,
        "source_note": "并发日常事项测试规则",
    })
    assert created.status_code == 201, created.text
    item = client.get(
        f"/api/managers/{ids['a']}/operation-work-items?month=2026-09"
    ).json()[0]
    barrier = Barrier(2)

    def update_as(name, status, waiting_on):
        with TestClient(app, headers={"origin": ORIGIN}) as concurrent_client:
            login(concurrent_client, name)
            barrier.wait(timeout=10)
            return concurrent_client.put(
                f"/api/operation-work-items/{item['id']}",
                json={"revision": item["revision"], "status": status,
                      "waiting_on": waiting_on, "reason": "并发事项状态测试"},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(update_as, "ops", "completed", None)
        second = pool.submit(update_as, "colleague", "waiting", "custodian")
        assert sorted([first.result(), second.result()]) == [200, 409]


def test_concurrent_product_operation_rule_versions_are_serialized(env):
    app, client, ids = env
    postgres_only(app)
    login(client)
    owned_product = product(client, ids["a"], "CONCURRENT-RULE-VERSION")
    barrier = Barrier(2)
    payload = {
        "effective_from": "2026-10-15", "share_class_ids": [],
        "closed_ended": False, "closed_period_end": None,
        "subscription_rule": {"mode": "manual", "weekdays": [], "holiday_policy": "skip", "same_week_only": False, "cutoff": "15:00"},
        "redemption_rule": {"mode": "manual", "weekdays": [], "holiday_policy": "skip", "same_week_only": False, "cutoff": "15:00"},
        "subscription_confirm_offset": 1, "subscription_confirm_basis": "trading_day",
        "redemption_confirm_offset": 2, "redemption_confirm_basis": "trading_day",
        "redemption_payment_offset": 5, "redemption_payment_basis": "trading_day",
        "nav_frequency": "daily", "disclosure_frequency": "event_driven",
        "disclosure_months": [], "disclosure_day": None, "term_end": None,
        "source_document_id": None, "source_page": None,
        "source_note": "并发规则版本测试",
    }

    def create_version():
        with TestClient(app, headers={"origin": ORIGIN}) as concurrent_client:
            login(concurrent_client, "ops")
            barrier.wait(timeout=10)
            return concurrent_client.post(
                f"/api/products/{owned_product['id']}/operation-rules", json=payload
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(create_version)
        second = pool.submit(create_version)
        statuses = sorted([first.result(), second.result()])
    assert statuses == [201, 422]
    with app.state.factory() as db:
        rules = list(db.scalars(select(ProductOperationRuleVersion).where(
            ProductOperationRuleVersion.product_id == owned_product["id"]
        )))
        assert len(rules) == 1 and rules[0].version_no == 1


def test_concurrent_mail_attachment_confirmation_only_one_wins(env):
    app, client, ids = env
    postgres_only(app)
    login(client)
    owned_product = product(client, ids["a"], "CONCURRENT-MAIL")
    investor = client.post(
        f"/api/managers/{ids['a']}/investors",
        json={
            "revision": 0, "investor_type": "individual",
            "display_name": "并发邮件分流投资者", "status": "confirmed",
            "source": "manual", "product_ids": [owned_product["id"]], "notes": "",
        },
    ).json()
    matter = client.post(
        f"/api/managers/{ids['a']}/business-matters",
        json={
            "product_id": owned_product["id"], "investor_id": investor["id"],
            "share_id": owned_product["shares"][0]["id"], "business_type": "redemption",
            "application_date": "2026-09-24", "requested_amount": "10000",
            "external_business_ref": "CONCURRENT-ATTACHMENT", "notes": "",
        },
    ).json()
    with app.state.factory.begin() as session:
        original = Document(
            manager_id=ids["a"], filename="concurrent.eml", sha256="a" * 64,
            storage_key="concurrent/original", size=1, media_type="message/rfc822",
            source="email", metadata_json={},
        )
        session.add(original)
        session.flush()
        attachment = Document(
            manager_id=ids["a"], filename="赎回确认.pdf", sha256="b" * 64,
            storage_key="concurrent/attachment", size=1, media_type="application/pdf",
            source="email", parent_id=original.id, metadata_json={},
        )
        session.add(attachment)
        mail = MailItem(
            manager_id=ids["a"], document_id=original.id, category="investor_redemption",
            title="赎回确认", sender="custodian@test.invalid", handling_mode="task",
        )
        session.add(mail)
        session.flush()
        route = MailAttachmentRoute(
            manager_id=ids["a"], mail_item_id=mail.id, document_id=attachment.id,
            category="subscription_redemption_confirmation", confidence_level="high",
            status="suggested",
        )
        session.add(route)
        session.flush()
        route_id = route.id
    barrier = Barrier(2)

    def confirm_as(name):
        with TestClient(app, headers={"origin": ORIGIN}) as concurrent_client:
            login(concurrent_client, name)
            barrier.wait(timeout=10)
            return concurrent_client.post(
                "/api/mail-attachment-routes/confirm-batch",
                json={
                    "items": [{
                        "route_id": route_id, "route_revision": 1,
                        "business_matter_id": matter["id"],
                        "matter_revision": matter["revision"],
                    }],
                    "reason": "并发附件确认测试", "save_rule": False,
                },
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(confirm_as, ["ops", "colleague"])) == [200, 409]
    with app.state.factory() as session:
        persisted = session.get(MailAttachmentRoute, route_id)
        assert persisted.confirmed_business_matter_id == matter["id"]
        assert session.get(BusinessMatter, matter["id"]).revision == matter["revision"] + 1


def test_concurrent_account_opening_package_only_one_round_is_created(env):
    app, client, ids, linked, _, _, batch, *_ = create_foundation(env)
    postgres_only(app)
    ready = next(item for item in batch["items"] if item["quality_status"] == "ready")
    pending = next(item for item in batch["items"] if item["quality_status"] == "needs_confirmation")
    expired = next(item for item in batch["items"] if item["quality_status"] == "expired")
    accepted = client.post(f"/api/account-opening/batches/{batch['id']}/accept", json={
        "revision": batch["revision"], "item_ids": [ready["id"], pending["id"]],
        "accept_pending_verification": True, "reason": "并发测试前确认",
    }).json()
    replacement = upload_material(
        client, ids["a"], "并发替换印鉴.pdf", b"concurrent-seal", "product_seal",
        product_ids=linked["id"], valid_until="2032-01-01",
    )
    prepared = client.post(
        f"/api/account-opening/batches/{batch['id']}/items/{expired['id']}/replace",
        json={"revision": accepted["revision"], "version_id": replacement["version_id"], "reason": "并发测试替换"},
    ).json()
    barrier = Barrier(2)

    def generate():
        with TestClient(app, headers={"origin": ORIGIN}) as concurrent_client:
            login(concurrent_client, "ops")
            barrier.wait(timeout=10)
            return concurrent_client.post(
                f"/api/account-opening/batches/{batch['id']}/packages",
                json={"revision": prepared["revision"], "package_kind": "initial"},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: generate(), range(2))) == [201, 409]
    with app.state.factory() as session:
        assert len(list(session.scalars(select(AccountOpeningPackage).where(
            AccountOpeningPackage.batch_id == batch["id"]
        )))) == 1
    MailAttachmentRoute,
    MailItem,
