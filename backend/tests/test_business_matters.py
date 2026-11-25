import io
import zipfile

from sqlalchemy import select, text
from sqlalchemy.exc import DatabaseError

from app.models import AuditEvent, BusinessMatterPackage, BusinessMatterTimeline, Document, MailItem
from conftest import login, product


def investor_payload(product_ids):
    return {
        "revision": 0,
        "investor_type": "individual",
        "display_name": "业务事项测试投资者",
        "status": "confirmed",
        "source": "manual",
        "product_ids": product_ids,
        "notes": "",
    }


def matter_payload(product_item, investor, **changes):
    return {
        "product_id": product_item["id"],
        "investor_id": investor["id"],
        "share_id": product_item["shares"][0]["id"],
        "business_type": "redemption",
        "open_date": "2026-09-10",
        "application_date": "2026-09-11",
        "accepted_date": "2026-09-12",
        "confirmation_date": "2026-09-15",
        "payment_date": "2026-09-18",
        "requested_amount": "100000.00",
        "confirmed_amount": "99000.00",
        "confirmed_shares": "10000.000000",
        "fee_amount": "1000.00",
        "external_business_ref": "EXT-202609-001",
        "exception_explanation": "",
        "notes": "赎回测试",
        **changes,
    }


def setup_business(client, ids, code="BM001"):
    owned_product = product(client, ids["a"], code)
    investor = client.post(
        f"/api/managers/{ids['a']}/investors",
        json=investor_payload([owned_product["id"]]),
    ).json()
    return owned_product, investor


def upload(client, manager_id, name, content):
    response = client.post(
        f"/api/managers/{manager_id}/documents",
        files={"file": (name, content, "application/pdf")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_business_matter_full_evidence_timeline_and_completion_guard(env):
    app, client, ids = env
    login(client)
    owned_product, investor = setup_business(client, ids)
    application = upload(client, ids["a"], "application.pdf", b"application")
    confirmation = upload(client, ids["a"], "confirmation.pdf", b"confirmation")

    created = client.post(
        f"/api/managers/{ids['a']}/business-matters",
        json=matter_payload(
            owned_product,
            investor,
            source_document_id=application["id"],
            source_document_role="application",
        ),
    )
    assert created.status_code == 200, created.text
    item = created.json()
    assert item["status"] == "draft"
    assert item["revision"] == 1
    assert [entry["evidence_role"] for entry in item["documents"]] == ["application"]
    searched = client.get(
        f"/api/managers/{ids['a']}/business-matters",
        params={"q": "业务事项测试投资者"},
    )
    assert searched.status_code == 200, searched.text
    assert [record["id"] for record in searched.json()] == [item["id"]]

    identity_change = matter_payload(
        owned_product, investor, business_type="purchase",
    )
    identity_change.update({"revision": item["revision"], "reason": "误选业务类型"})
    blocked_identity = client.put(
        f"/api/business-matters/{item['id']}", json=identity_change
    )
    assert blocked_identity.status_code == 409
    assert "解除关联" in blocked_identity.text

    linked = client.post(
        f"/api/business-matters/{item['id']}/documents",
        json={
            "revision": item["revision"],
            "document_id": confirmation["id"],
            "evidence_role": "confirmation",
        },
    )
    assert linked.status_code == 200, linked.text
    item = linked.json()

    with app.state.factory.begin() as session:
        mail_document = Document(
            manager_id=ids["a"], filename="receipt.eml", sha256="9" * 64,
            storage_key="test/receipt.eml", size=12, media_type="message/rfc822",
            source="email", metadata_json={},
        )
        session.add(mail_document)
        session.flush()
        mail = MailItem(
            manager_id=ids["a"], document_id=mail_document.id,
            category="investor_redemption", title="赎回确认",
            sender="custodian@example.invalid", handling_mode="task",
        )
        session.add(mail)
        session.flush()
        mail_id = mail.id
        # get_document verifies the physical file hash on download only, so no real
        # business content is needed for this linkage test.

    linked_mail = client.post(
        f"/api/business-matters/{item['id']}/mails",
        json={"revision": item["revision"], "mail_item_id": mail_id},
    )
    assert linked_mail.status_code == 200, linked_mail.text
    item = linked_mail.json()
    assert len(item["mails"]) == 1

    share_event = client.post(
        f"/api/investors/{investor['id']}/share-events",
        json={
            "product_id": owned_product["id"],
            "share_id": owned_product["shares"][0]["id"],
            "event_type": "redemption",
            "evidence_stage": "confirmation",
            "confirmation_date": "2026-09-15",
            "units_delta": "-9000.000000",
            "confirmed_amount": "99000.00",
        },
    )
    assert share_event.status_code == 201, share_event.text
    linked_event = client.post(
        f"/api/business-matters/{item['id']}/share-events",
        json={"revision": item["revision"], "share_event_id": share_event.json()["id"]},
    )
    assert linked_event.status_code == 200, linked_event.text
    item = linked_event.json()
    assert {warning["code"] for warning in item["warnings"]} == {
        "amount_mismatch", "shares_mismatch"
    }

    blocked = client.post(
        f"/api/business-matters/{item['id']}/transition",
        json={"revision": item["revision"], "status": "completed", "reason": "不适用节点已核对"},
    )
    assert blocked.status_code == 422
    assert "异常说明" in blocked.text

    update = matter_payload(
        owned_product, investor,
        exception_explanation="确认金额扣除费用，份额差异经托管书面确认",
    )
    update.update({"revision": item["revision"], "reason": "根据托管反馈记录差异"})
    updated = client.put(f"/api/business-matters/{item['id']}", json=update)
    assert updated.status_code == 200, updated.text
    item = updated.json()

    completed = client.post(
        f"/api/business-matters/{item['id']}/transition",
        json={"revision": item["revision"], "status": "completed", "reason": "中间节点不适用，已依确认单完成"},
    )
    assert completed.status_code == 200, completed.text
    item = completed.json()
    status_entry = item["timeline"][-1]
    assert status_entry["event_type"] == "status_changed"
    assert status_entry["details"]["skipped_statuses"] == [
        "applied", "accepted", "confirmed", "payment_pending"
    ]
    assert len(item["documents"]) == 2
    assert len(item["share_events"]) == 1

    export = client.get(f"/api/business-matters/{item['id']}/timeline.csv")
    assert export.status_code == 200
    assert export.content.startswith(b"\xef\xbb\xbf")
    assert "status_changed" in export.content.decode("utf-8-sig")

    with app.state.factory() as session:
        events = list(session.scalars(select(AuditEvent).where(
            AuditEvent.object_id == item["id"]
        )))
        assert {event.action for event in events} >= {
            "business_matter.created", "business_matter.document_linked",
            "business_matter.mail_linked", "business_matter.share_event_linked",
            "business_matter.updated", "business_matter.status_changed",
            "business_matter.timeline_exported",
        }


def test_duplicate_warnings_unlink_revision_and_permissions(env):
    app, client, ids = env
    login(client)
    owned_product, investor = setup_business(client, ids, "BM002")
    confirmation = upload(client, ids["a"], "same-confirmation.pdf", b"same")

    first = client.post(
        f"/api/managers/{ids['a']}/business-matters",
        json=matter_payload(
            owned_product, investor, confirmed_amount="100000.00",
            source_document_id=confirmation["id"], source_document_role="confirmation",
        ),
    ).json()
    second_response = client.post(
        f"/api/managers/{ids['a']}/business-matters",
        json=matter_payload(
            owned_product, investor, confirmed_amount="100000.00",
            source_document_id=confirmation["id"], source_document_role="confirmation",
        ),
    )
    assert second_response.status_code == 200, second_response.text
    second = second_response.json()
    assert {warning["code"] for warning in second["warnings"]} == {
        "duplicate_external_ref", "duplicate_confirmation_document"
    }

    link = second["documents"][0]
    removed = client.post(
        f"/api/business-matters/{second['id']}/documents/{link['id']}/remove",
        json={"revision": second["revision"], "reason": "发现误关联"},
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["documents"] == []
    assert removed.json()["timeline"][-1]["event_type"] == "document_unlinked"
    stale = client.post(
        f"/api/business-matters/{second['id']}/documents",
        json={"revision": second["revision"], "document_id": confirmation["id"], "evidence_role": "other"},
    )
    assert stale.status_code == 409

    login(client, "fund")
    assert client.get(f"/api/business-matters/{first['id']}").status_code == 403
    assert client.get(
        f"/api/business-matters/{first['id']}/timeline.csv"
    ).status_code == 403

    with app.state.factory.begin() as session:
        timeline = session.scalar(select(BusinessMatterTimeline).where(
            BusinessMatterTimeline.business_matter_id == second["id"]
        ))
        timeline_id = timeline.id
    try:
        with app.state.engine.begin() as connection:
            connection.execute(text(
                "UPDATE business_matter_timeline SET event_type='tampered' WHERE id=:id"
            ), {"id": timeline_id})
        assert False, "append-only timeline accepted an update"
    except DatabaseError:
        pass


def test_frozen_evidence_package_permissions_history_and_immutability(env):
    app, client, ids = env
    login(client)
    owned_product, investor = setup_business(client, ids, "BM-PACKAGE")
    application = upload(client, ids["a"], "同名.pdf", b"application-v1")
    confirmation = upload(client, ids["a"], "同名.pdf", b"confirmation-v1")
    matter_response = client.post(
        f"/api/managers/{ids['a']}/business-matters",
        json=matter_payload(
            owned_product, investor, confirmed_amount="100000.00",
            source_document_id=application["id"], source_document_role="application",
        ),
    )
    assert matter_response.status_code == 200, matter_response.text
    item = matter_response.json()
    linked = client.post(f"/api/business-matters/{item['id']}/documents", json={
        "revision": item["revision"], "document_id": confirmation["id"],
        "evidence_role": "confirmation",
    })
    assert linked.status_code == 200, linked.text
    item = linked.json()

    created = client.post(f"/api/business-matters/{item['id']}/evidence-packages", json={
        "revision": item["revision"], "note": "首次完整证据",
    })
    assert created.status_code == 201, created.text
    package = created.json()
    assert package["item_count"] == 2
    downloaded = client.get("/api" + package["download_url"])
    assert downloaded.status_code == 200
    frozen = downloaded.content
    with zipfile.ZipFile(io.BytesIO(frozen)) as archive:
        names = archive.namelist()
        assert names[:2] == ["业务事项.json", "时间线.csv"]
        assert "原件/001-同名.pdf" in names
        assert "原件/002-同名 (2).pdf" in names
        assert archive.read("原件/001-同名.pdf") == b"application-v1"
        assert archive.read("原件/002-同名 (2).pdf") == b"confirmation-v1"
        assert names[-1] == "文件清单.csv"

    # A later material version is a new document and cannot rewrite the frozen ZIP.
    replacement = client.post(
        f"/api/logical-materials/{application['logical_material_id']}/versions",
        data={"logical_revision": application["logical_revision"]},
        files={"file": ("同名.pdf", b"application-v2", "application/pdf")},
    )
    assert replacement.status_code == 201, replacement.text
    assert client.get("/api" + package["download_url"]).content == frozen
    detail = client.get(f"/api/business-matters/{item['id']}").json()
    assert detail["documents"][0]["document_id"] == application["id"]
    assert detail["packages"][0]["matter_revision"] == item["revision"]
    assert detail["timeline"][-1]["event_type"] == "evidence_package_created"

    login(client, "colleague")
    assert client.get("/api" + package["download_url"]).status_code == 403
    login(client, "fund")
    assert client.get("/api" + package["download_url"]).status_code == 403

    with app.state.factory() as session:
        package_id = session.scalar(select(BusinessMatterPackage.id))
    try:
        with app.state.engine.begin() as connection:
            connection.execute(text(
                "UPDATE business_matter_packages SET note='tampered' WHERE id=:id"
            ), {"id": package_id})
    except DatabaseError:
        pass
    else:
        raise AssertionError("append-only business evidence package accepted an update")
