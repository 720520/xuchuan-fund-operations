from email.message import EmailMessage

from sqlalchemy import select, text
from sqlalchemy.exc import DatabaseError

from app.mail_sync import ingest_message
from app.models import (
    BusinessMatter,
    BusinessMatterDocument,
    BusinessMatterMail,
    Document,
    MailAttachmentDecision,
    MailAttachmentRoute,
    MailMatchRule,
    Mailbox,
)
from conftest import login, product


def investor_payload(product_ids, name):
    return {
        "revision": 0, "investor_type": "individual", "display_name": name,
        "status": "confirmed", "source": "manual", "product_ids": product_ids,
        "notes": "",
    }


def create_matter(client, manager_id, product_item, investor, reference, business_type="redemption"):
    response = client.post(f"/api/managers/{manager_id}/business-matters", json={
        "product_id": product_item["id"], "investor_id": investor["id"],
        "share_id": product_item["shares"][0]["id"], "business_type": business_type,
        "open_date": "2026-09-20", "application_date": "2026-09-21",
        "accepted_date": None, "confirmation_date": None, "payment_date": None,
        "requested_amount": "100000", "confirmed_amount": None,
        "confirmed_shares": None, "fee_amount": None,
        "external_business_ref": reference, "exception_explanation": "", "notes": "",
    })
    assert response.status_code == 200, response.text
    return response.json()


def mailbox(session, manager_id):
    box = Mailbox(
        manager_id=manager_id, label="分流测试邮箱", env_prefix="MAIL_ROUTE_TEST",
        since="2026-01-01", enabled=True,
    )
    session.add(box)
    session.flush()
    return box


def routed_message(subject="业务材料", first="赎回确认_REF-A.pdf", second="申购确认_REF-B.pdf", body="请查收"):
    value = EmailMessage()
    value["Subject"] = subject
    value["From"] = "operations@custodian.invalid"
    value.set_content(body)
    value.add_attachment(b"first-confirmation", maintype="application", subtype="pdf", filename=first)
    if second:
        value.add_attachment(b"second-confirmation", maintype="application", subtype="pdf", filename=second)
    return value


def setup_matters(client, ids):
    first_product = product(client, ids["a"], "ROUTE-A")
    second_product = product(client, ids["a"], "ROUTE-B")
    first_investor = client.post(
        f"/api/managers/{ids['a']}/investors",
        json=investor_payload([first_product["id"]], "分流投资者甲"),
    ).json()
    second_investor = client.post(
        f"/api/managers/{ids['a']}/investors",
        json=investor_payload([second_product["id"]], "分流投资者乙"),
    ).json()
    first = create_matter(client, ids["a"], first_product, first_investor, "REF-A")
    second = create_matter(client, ids["a"], second_product, second_investor, "REF-B", "purchase")
    return first, second


def test_listing_backfills_only_missing_attachments_including_legacy_zip(env, monkeypatch):
    from app import mail_routing
    from app.services import archive

    app, client, ids = env
    login(client)
    with app.state.factory.begin() as session:
        box = mailbox(session, ids["a"])
        original = ingest_message(session, app.state.settings, box, "1", "legacy",
                                  routed_message().as_bytes())
    calls = []
    ensure = mail_routing.ensure_attachment_routes

    def track(session, item):
        calls.append(item.document_id)
        return ensure(session, item)

    monkeypatch.setattr(mail_routing, "ensure_attachment_routes", track)
    url = f"/api/managers/{ids['a']}/mail-attachment-routes"
    assert len(client.get(url).json()["items"]) == 2
    assert calls == []  # Existing mail is not rescanned when opening the list.
    with app.state.factory.begin() as session:
        archive(session, app.state.settings, ids["a"], "late.pdf", b"late",
                "email", parent_id=original)
        package = archive(session, app.state.settings, ids["a"], "legacy.zip", b"package",
                          "email", parent_id=original)
        archive(session, app.state.settings, ids["a"], "extracted.pdf", b"extracted",
                "email", parent_id=package.id, metadata={"zip_sha256": package.sha256})
        archive(session, app.state.settings, ids["a"], "legacy-no-parent.pdf", b"legacy-no-parent",
                "email", metadata={"zip_sha256": package.sha256})
        # Uploads unrelated to mail must not become attachment routes.
        archive(session, app.state.settings, ids["a"], "upload.pdf", b"upload", "upload")
    response = client.get(url)
    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == 5
    assert calls == [original]
    calls.clear()
    assert len(client.get(url).json()["items"]) == 5
    assert calls == []


def test_attachment_candidates_batch_confirm_correction_and_unlink(env):
    app, client, ids = env
    login(client)
    first, second = setup_matters(client, ids)
    with app.state.factory.begin() as session:
        box = mailbox(session, ids["a"])
        original_id = ingest_message(
            session, app.state.settings, box, "1", "routes-1", routed_message().as_bytes()
        )

    listing = client.get(f"/api/managers/{ids['a']}/mail-attachment-routes")
    assert listing.status_code == 200, listing.text
    routes = sorted(listing.json()["items"], key=lambda value: value["filename"])
    assert len(routes) == 2
    assert {route["category"] for route in routes} == {"subscription_redemption_confirmation"}
    selected = {}
    for route in routes:
        expected = first if "REF-A" in route["filename"] else second
        assert route["candidates"][0]["business_matter_id"] == expected["id"]
        assert route["candidates"][0]["reasons"][0]["code"] == "external_business_ref"
        selected[route["id"]] = expected

    confirmed = client.post("/api/mail-attachment-routes/confirm-batch", json={
        "items": [
            {
                "route_id": route["id"], "route_revision": route["revision"],
                "business_matter_id": selected[route["id"]]["id"],
                "matter_revision": selected[route["id"]]["revision"],
            }
            for route in routes
        ],
        "reason": "已逐份核对确认单与业务编号", "save_rule": True,
    })
    assert confirmed.status_code == 200, confirmed.text
    confirmed_routes = confirmed.json()["items"]
    assert {route["confirmed_business_matter_id"] for route in confirmed_routes} == {first["id"], second["id"]}

    with app.state.factory() as session:
        assert len(list(session.scalars(select(BusinessMatter).where(
            BusinessMatter.manager_id == ids["a"]
        )))) == 2
        assert len(list(session.scalars(select(BusinessMatterDocument)))) == 2
        assert len(list(session.scalars(select(BusinessMatterMail)))) == 2
        assert len(list(session.scalars(select(MailMatchRule)))) == 2
        decisions = list(session.scalars(select(MailAttachmentDecision)))
        assert [decision.decision for decision in decisions] == ["confirmed", "confirmed"]

    with app.state.factory.begin() as session:
        box = session.scalar(select(Mailbox).where(Mailbox.manager_id == ids["a"]))
        ingest_message(
            session, app.state.settings, box, "1", "routes-rule-followup",
            routed_message(
                subject="后续批次材料", first="赎回确认_后续批次.pdf", second=None,
                body="未包含外部业务编号",
            ).as_bytes(),
        )
    learned = client.get(
        f"/api/managers/{ids['a']}/mail-attachment-routes",
        params={"status": "all", "q": "后续批次"},
    ).json()["items"]
    assert len(learned) == 1
    assert learned[0]["candidates"][0]["business_matter_id"] == first["id"]
    assert "manual_rule" in {
        reason["code"] for reason in learned[0]["candidates"][0]["reasons"]
    }

    route = next(value for value in confirmed_routes if value["confirmed_business_matter_id"] == first["id"])
    latest_second = client.get(f"/api/business-matters/{second['id']}").json()
    corrected = client.post("/api/mail-attachment-routes/confirm-batch", json={
        "items": [{
            "route_id": route["id"], "route_revision": route["revision"],
            "business_matter_id": second["id"], "matter_revision": latest_second["revision"],
        }],
        "reason": "人工复核后改选另一事项", "save_rule": False,
    })
    assert corrected.status_code == 200, corrected.text
    route = corrected.json()["items"][0]
    assert route["confirmed_business_matter_id"] == second["id"]
    latest_second = client.get(f"/api/business-matters/{second['id']}").json()
    unlinked = client.post(f"/api/mail-attachment-routes/{route['id']}/unlink", json={
        "revision": route["revision"], "matter_revision": latest_second["revision"],
        "reason": "收到托管说明，解除误关联",
    })
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json()["confirmed_business_matter_id"] is None
    assert [decision["decision"] for decision in unlinked.json()["decisions"]][-2:] == ["corrected", "unlinked"]

    with app.state.factory() as session:
        route_rows = list(session.scalars(select(MailAttachmentRoute).where(
            MailAttachmentRoute.mail_item_id == routes[0]["mail_item_id"]
        )))
        assert len(route_rows) == 2
        assert all(session.get(Document, row.document_id).parent_id == original_id for row in route_rows)
        remaining_links = list(session.scalars(select(BusinessMatterDocument)))
        assert len(remaining_links) == 1
        assert remaining_links[0].business_matter_id == second["id"]

    latest_second = client.get(f"/api/business-matters/{second['id']}").json()
    reconfirmed = client.post("/api/mail-attachment-routes/confirm-batch", json={
        "items": [{
            "route_id": unlinked.json()["id"],
            "route_revision": unlinked.json()["revision"],
            "business_matter_id": second["id"],
            "matter_revision": latest_second["revision"],
        }],
        "reason": "验证同一邮件多附件共享关系清理", "save_rule": False,
    })
    assert reconfirmed.status_code == 200, reconfirmed.text
    confirmed_same_mail = [value for value in client.get(
        f"/api/managers/{ids['a']}/mail-attachment-routes",
        params={"status": "confirmed"},
    ).json()["items"] if value["mail_item_id"] == routes[0]["mail_item_id"]]
    assert len(confirmed_same_mail) == 2
    creator = next(value for value in confirmed_same_mail if value["id"] != unlinked.json()["id"])
    latest_second = client.get(f"/api/business-matters/{second['id']}").json()
    creator_unlinked = client.post(f"/api/mail-attachment-routes/{creator['id']}/unlink", json={
        "revision": creator["revision"], "matter_revision": latest_second["revision"],
        "reason": "先解除最初创建邮件关系的附件",
    })
    assert creator_unlinked.status_code == 200, creator_unlinked.text
    remaining = reconfirmed.json()["items"][0]
    latest_second = client.get(f"/api/business-matters/{second['id']}").json()
    final_unlinked = client.post(f"/api/mail-attachment-routes/{remaining['id']}/unlink", json={
        "revision": remaining["revision"], "matter_revision": latest_second["revision"],
        "reason": "解除最后一份共享邮件附件",
    })
    assert final_unlinked.status_code == 200, final_unlinked.text
    with app.state.factory() as session:
        assert not list(session.scalars(select(BusinessMatterMail)))
        assert not list(session.scalars(select(BusinessMatterDocument)))


def test_duplicate_sync_duplicate_attachment_permissions_and_immutable_decision(env):
    app, client, ids = env
    login(client)
    first, _ = setup_matters(client, ids)
    raw = routed_message(second=None).as_bytes()
    with app.state.factory.begin() as session:
        box = mailbox(session, ids["a"])
        first_original = ingest_message(session, app.state.settings, box, "1", "same-1", raw)
        repeated_original = ingest_message(session, app.state.settings, box, "2", "same-2", raw)
        changed_original = ingest_message(
            session, app.state.settings, box, "2", "changed",
            routed_message(subject="业务材料重发", second=None).as_bytes(),
        )
    assert first_original == repeated_original
    assert changed_original != first_original
    routes = client.get(f"/api/managers/{ids['a']}/mail-attachment-routes").json()["items"]
    assert len(routes) == 2
    duplicate = next(route for route in routes if route["duplicate_of_document_id"])
    assert duplicate["status"] in {"suggested", "pending"}
    assert len(list({route["mail_item_id"] for route in routes})) == 2

    corrected_classification = client.put(
        f"/api/mail-attachment-routes/{duplicate['id']}/classification",
        json={"revision": duplicate["revision"], "category": "ordinary_notice", "reason": "人工核对为普通通知"},
    )
    assert corrected_classification.status_code == 200, corrected_classification.text
    assert corrected_classification.json()["classification_source"] == "manual"
    assert corrected_classification.json()["decisions"][-1]["decision"] == "classification_corrected"

    target = next(route for route in routes if route["id"] != duplicate["id"])
    current = client.get(f"/api/business-matters/{first['id']}").json()
    response = client.post("/api/mail-attachment-routes/confirm-batch", json={
        "items": [{"route_id": target["id"], "route_revision": target["revision"],
                   "business_matter_id": first["id"], "matter_revision": current["revision"]}],
        "reason": "确认用于不可变证据测试", "save_rule": False,
    })
    assert response.status_code == 200, response.text
    stale = client.post("/api/mail-attachment-routes/confirm-batch", json={
        "items": [{"route_id": target["id"], "route_revision": target["revision"],
                   "business_matter_id": first["id"], "matter_revision": current["revision"]}],
        "reason": "过期页面重复提交", "save_rule": False,
    })
    assert stale.status_code == 409

    with app.state.factory.begin() as session:
        decision = session.scalar(select(MailAttachmentDecision))
        decision_id = decision.id
    try:
        with app.state.engine.begin() as connection:
            connection.execute(text(
                "UPDATE mail_attachment_decisions SET reason='tampered' WHERE id=:id"
            ), {"id": decision_id})
    except DatabaseError:
        pass
    else:
        raise AssertionError("append-only mail decision accepted an update")

    login(client, "fund")
    assert client.get(f"/api/managers/{ids['a']}/mail-attachment-routes").status_code == 403
    assert client.post("/api/mail-attachment-routes/confirm-batch", json={
        "items": [{"route_id": target["id"], "route_revision": 1,
                   "business_matter_id": first["id"], "matter_revision": 1}],
        "reason": "越权尝试", "save_rule": False,
    }).status_code == 403


def test_batch_organized_without_matter_and_reopen_preserve_business_data(env):
    app, client, ids = env
    login(client)
    with app.state.factory.begin() as session:
        box = mailbox(session, ids["a"])
        ingest_message(session, app.state.settings, box, "1", "no-matter", routed_message(
            subject="数据归档", first="净值.xlsx", second="投资者持仓.xlsx",
        ).as_bytes())
    url = f"/api/managers/{ids['a']}/mail-attachment-routes"
    routes = client.get(url, params={"status": "pending"}).json()["items"]
    assert len(routes) == 2
    tables = ["documents", "mail_items", "parse_jobs", "business_matters", "nav_records", "investor_position_snapshots"]
    with app.state.factory() as session:
        before = {table: list(session.execute(text(f"SELECT * FROM {table} ORDER BY id"))) for table in tables}
    payload = {"items": [{"route_id": r["id"], "route_revision": r["revision"]} for r in routes],
               "reason": "已核对为净值及持仓数据附件，无需关联申赎事项"}
    result = client.post("/api/mail-attachment-routes/dismiss-batch", json=payload)
    assert result.status_code == 200, result.text
    organized = result.json()["items"]
    assert all(r["status"] == "dismissed" and r["confirmed_business_matter_id"] is None for r in organized)
    assert all(r["decisions"][-1]["actor_id"] == ids["ops"] for r in organized)
    assert all(r["decisions"][-1]["reason"] == payload["reason"] for r in organized)
    assert client.get(url, params={"status": "pending"}).json()["items"] == []
    assert len(client.get(url, params={"status": "dismissed"}).json()["items"]) == 2
    assert client.post("/api/mail-attachment-routes/dismiss-batch", json=payload).status_code == 409
    with app.state.factory() as session:
        after = {table: list(session.execute(text(f"SELECT * FROM {table} ORDER BY id"))) for table in tables}
        assert after == before
        assert not list(session.scalars(select(BusinessMatterDocument)))
        assert not list(session.scalars(select(BusinessMatterMail)))
        assert len(list(session.scalars(select(MailAttachmentDecision)))) == 2
    route = organized[0]
    restored = client.post(f"/api/mail-attachment-routes/{route['id']}/reopen", json={
        "revision": route["revision"], "reason": "复核后需要补充关联",
    })
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "pending"
    assert [d["decision"] for d in restored.json()["decisions"]] == ["dismissed", "reopened"]
    assert len(client.get(url, params={"status": "pending"}).json()["items"]) == 1
    assert client.post(f"/api/mail-attachment-routes/{route['id']}/reopen", json={
        "revision": route["revision"], "reason": "重复恢复",
    }).status_code == 409
    decision_id = route["decisions"][0]["id"]
    try:
        with app.state.engine.begin() as connection:
            connection.execute(text("DELETE FROM mail_attachment_decisions WHERE id=:id"), {"id": decision_id})
    except DatabaseError:
        pass
    else:
        raise AssertionError("organized decision could be deleted")


def test_batch_organized_permissions_atomicity_and_confirmed_protection(env):
    app, client, ids = env
    login(client)
    first, _ = setup_matters(client, ids)
    with app.state.factory.begin() as session:
        box = mailbox(session, ids["a"])
        ingest_message(session, app.state.settings, box, "1", "guards", routed_message().as_bytes())
    url = f"/api/managers/{ids['a']}/mail-attachment-routes"
    routes = client.get(url).json()["items"]
    items = [{"route_id": r["id"], "route_revision": r["revision"]} for r in routes]
    for role in ["fund", "otherops", "outsider"]:
        login(client, role)
        assert client.post("/api/mail-attachment-routes/dismiss-batch", json={
            "items": items, "reason": "越权尝试",
        }).status_code == 403
        assert client.post(f"/api/mail-attachment-routes/{routes[0]['id']}/reopen", json={
            "revision": routes[0]["revision"], "reason": "越权尝试",
        }).status_code == 403
    login(client)
    stale = [items[0], {**items[1], "route_revision": items[1]["route_revision"] + 1}]
    assert client.post("/api/mail-attachment-routes/dismiss-batch", json={"items": stale, "reason": "并发测试"}).status_code == 409
    for invalid in [[], [items[0], items[0]], [{"route_id": f"id-{i}", "route_revision": 1} for i in range(201)]]:
        assert client.post("/api/mail-attachment-routes/dismiss-batch", json={"items": invalid, "reason": "输入检查"}).status_code == 422
    assert client.post("/api/mail-attachment-routes/dismiss-batch", json={"items": items, "reason": "x" * 2001}).status_code == 422
    with app.state.factory() as session:
        assert not list(session.scalars(select(MailAttachmentDecision)))
    confirmed = client.post("/api/mail-attachment-routes/confirm-batch", json={
        "items": [{**items[1], "business_matter_id": first["id"], "matter_revision": first["revision"]}],
        "reason": "现有业务证据",
    })
    assert confirmed.status_code == 200, confirmed.text
    items[1]["route_revision"] = confirmed.json()["items"][0]["revision"]
    assert client.post("/api/mail-attachment-routes/dismiss-batch", json={"items": items, "reason": "不能清除既有关联"}).status_code == 409
    latest = {r["id"]: r for r in client.get(url).json()["items"]}
    assert latest[routes[0]["id"]]["revision"] == routes[0]["revision"]
    assert latest[routes[0]["id"]]["decisions"] == []
    assert latest[routes[1]["id"]]["confirmed_business_matter_id"] == first["id"]
    done = client.post("/api/mail-attachment-routes/dismiss-batch", json={"items": [items[0]], "reason": "无需关联"})
    assert done.status_code == 200
    dismissed = done.json()["items"][0]
    current = client.get(f"/api/business-matters/{first['id']}").json()
    assert client.post("/api/mail-attachment-routes/confirm-batch", json={
        "items": [{"route_id": dismissed["id"], "route_revision": dismissed["revision"],
                   "business_matter_id": first["id"], "matter_revision": current["revision"]}], "reason": "应先恢复",
    }).status_code == 409


def test_organize_full_visible_batch_of_200(env):
    app, client, ids = env
    login(client)
    message = EmailMessage()
    message["Subject"] = "全选批量整理测试"
    message["From"] = "test@custodian.invalid"
    message.set_content("无需关联业务事项的普通通知")
    for number in range(200):
        message.add_attachment(f"notice-{number}".encode(), maintype="application", subtype="pdf", filename=f"通知-{number}.pdf")
    with app.state.factory.begin() as session:
        box = mailbox(session, ids["a"])
        ingest_message(session, app.state.settings, box, "1", "full-batch", message.as_bytes())
    url = f"/api/managers/{ids['a']}/mail-attachment-routes"
    routes = client.get(url, params={"status": "pending", "limit": 200}).json()["items"]
    assert len(routes) == 200
    response = client.post("/api/mail-attachment-routes/dismiss-batch", json={
        "items": [{"route_id": r["id"], "route_revision": r["revision"]} for r in routes],
        "reason": "已核对当前200份通知，无需关联事项",
    })
    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == 200
    assert client.get(url, params={"status": "pending"}).json()["items"] == []
    assert len(client.get(url, params={"status": "dismissed", "limit": 200}).json()["items"]) == 200
