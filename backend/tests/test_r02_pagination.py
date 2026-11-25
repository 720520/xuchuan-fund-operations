"""R02 capacity and authorization regressions; fixtures never use business storage."""

import hashlib
import logging

import pytest
from sqlalchemy import select

from app.models import (
    BusinessMatter, Document, DocumentMaterial, Investor, MailAttachmentCandidate,
    MailAttachmentDecision, MailAttachmentRoute, MailItem, Membership, ProductGrant,
)
from conftest import login, product


@pytest.fixture
def capacity(env):
    app, client, ids = env
    login(client)
    hidden = product(client, ids["a"], "R02-HIDDEN")
    allowed = product(client, ids["a"], "R02-ALLOWED")
    content = b"isolated R02 capacity evidence"
    app.state.settings.storage.mkdir(parents=True, exist_ok=True)
    (app.state.settings.storage / "r02-evidence").write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    stamp = "2026-10-20T00:00:00+00:00"
    with app.state.factory.begin() as session:
        investor = Investor(id="r02-investor", manager_id=ids["a"],
                            display_name="R02 Investor", investor_type="individual",
                            source="manual", status="confirmed", created_by=ids["ops"])
        session.add(investor)
        session.flush()
        session.add(ProductGrant(user_id=ids["colleague"], product_id=allowed["id"]))
        for i in range(120):
            session.add(BusinessMatter(
                id=f"r02-matter-{i:04}", manager_id=ids["a"],
                product_id=hidden["id"] if i < 110 else allowed["id"],
                investor_id=investor.id, business_type="redemption" if i % 2 == 0 else "purchase",
                status="draft", work_status="pending" if i % 2 == 0 else "completed",
                external_business_ref=f"R02-REF-{i:04}",
                created_by=ids["ops"], updated_by=ids["ops"], created_at=stamp, updated_at=stamp,
            ))
        documents = []
        for prefix, count, extension in (("file", 320, "txt"), ("mail", 520, "eml"), ("attachment", 220, "txt")):
            for i in range(count):
                documents.append(Document(
                    id=f"r02-{prefix}-{i:04}", manager_id=ids["a"],
                    filename=f"R02-{prefix}-{i:04}.{extension}", sha256=digest,
                    storage_key="r02-evidence", size=len(content),
                    media_type="message/rfc822" if extension == "eml" else "text/plain",
                    source="upload", received_at=stamp,
                ))
        session.add_all(documents)
        session.flush()
        # Immutable originals are inserted with their final parent relation.
        for i in range(520):
            session.add(MailItem(
                id=f"r02-mail-item-{i:04}", manager_id=ids["a"], document_id=f"r02-mail-{i:04}",
                title=f"R02-message-{i:04}", category="ordinary_notice" if i % 2 == 0 else "investor_redemption",
                handling_mode="receipt", status="received", created_at=stamp, updated_at=stamp,
            ))
        for i in range(320):
            session.add(DocumentMaterial(
                document_id=f"r02-file-{i:04}", manager_id=ids["a"], category="other",
                sensitivity="standard" if i % 2 == 0 else "investor_sensitive",
            ))
        session.flush()
        for i in range(220):
            session.add(MailAttachmentRoute(
                id=f"r02-route-{i:04}", manager_id=ids["a"], document_id=f"r02-attachment-{i:04}",
                mail_item_id=f"r02-mail-item-{i:04}", category="ordinary_notice",
                status="pending" if i % 2 == 0 else "dismissed", created_at=stamp, updated_at=stamp,
            ))
    return app, client, ids, hidden, allowed


def test_business_pages_work_status_search_and_legacy_contract(capacity):
    _, client, ids, _, allowed = capacity
    url = f"/api/managers/{ids['a']}/business-matters"
    assert len(client.get(url).json()) == 100
    pages = [client.get(url, params={"paginated": True, "limit": 50, "offset": offset}).json()
             for offset in (0, 50, 100)]
    assert [len(page["items"]) for page in pages] == [50, 50, 20]
    assert all(page["total"] == 120 and page["limit"] == 50 for page in pages)
    assert [item["id"] for page in pages for item in page["items"]] == [f"r02-matter-{i:04}" for i in range(120)]
    assert client.get(url, params={"paginated": True, "offset": 120}).json() == {
        "items": [], "total": 120, "limit": 100, "offset": 120,
    }
    filtered = client.get(url, params={"paginated": True, "work_status": "completed", "status": "draft", "product_id": allowed["id"]}).json()
    assert filtered["total"] == 5
    assert all(item["status"] == "draft" and item["work_status"] == "completed" for item in filtered["items"])
    assert client.get(url, params={"paginated": True, "q": "R02-ALLOWED"}).json()["total"] == 10
    assert client.get(url, params={"paginated": True, "q": "R02-REF-0118", "business_type": "redemption"}).json()["total"] == 1
    assert client.get(url, params={"paginated": True, "q": "%"}).json()["total"] == 0
    assert client.get(url, params={"work_status": "confirmed"}).status_code == 422
    assert client.get(url, params={"offset": -1}).status_code == 422
    login(client, "otherops")
    assert client.get(url, params={"paginated": True}).status_code == 403


def test_existing_document_mail_pages_reach_tail_and_link_without_copy(capacity):
    app, client, ids, _, _ = capacity
    prefix = f"/api/managers/{ids['a']}"
    files = client.get(prefix + "/documents", params={"paginated": True, "q": "R02-file", "offset": 300, "limit": 20}).json()
    assert files["total"] == 320 and len(files["items"]) == 20
    assert files["items"][-1]["id"] == "r02-file-0000"
    assert client.get(prefix + "/documents", params={"paginated": True, "q": "R02-file-0000"}).json()["total"] == 1
    mails = client.get(prefix + "/mail-items", params={"paginated": True, "offset": 500, "limit": 20}).json()
    assert mails["total"] == 520 and len(mails["items"]) == 20
    assert mails["items"][-1]["id"] == "r02-mail-item-0000"
    assert client.get(prefix + "/mail-items", params={"paginated": True, "q": "R02-message-0000"}).json()["total"] == 1
    assert client.get("/api/documents/r02-file-0000/download").content == b"isolated R02 capacity evidence"
    matter_url = "/api/business-matters/r02-matter-0118"
    linked = client.post(matter_url + "/documents", json={"revision": 1, "document_id": "r02-file-0000", "evidence_role": "other"})
    assert linked.status_code == 200, linked.text
    linked_mail = client.post(matter_url + "/mails", json={"revision": linked.json()["revision"], "mail_item_id": "r02-mail-item-0000"})
    assert linked_mail.status_code == 200, linked_mail.text
    assert linked_mail.json()["documents"][0]["document_id"] == "r02-file-0000"
    assert linked_mail.json()["mails"][0]["mail_item_id"] == "r02-mail-item-0000"
    assert len(list(app.state.settings.storage.iterdir())) == 1
    # A real archive-reading role without sensitive-investor permission.
    with app.state.factory.begin() as session:
        member = session.scalar(select(Membership).where(Membership.user_id == ids["fund"]))
        member.roles = ["manager_head"]
    login(client, "fund")
    safe_files = client.get(prefix + "/documents", params={"paginated": True, "q": "R02-file", "offset": 150, "limit": 20}).json()
    assert safe_files["total"] == 160 and len(safe_files["items"]) == 10
    safe_mails = client.get(prefix + "/mail-items", params={"paginated": True, "offset": 250, "limit": 20}).json()
    assert safe_mails["total"] == 260 and len(safe_mails["items"]) == 10
    assert client.get("/api/documents/r02-file-0001/download").status_code == 403
    assert client.get(prefix + "/mail-attachment-routes", params={"paginated": True}).status_code == 403


def test_attachment_pages_stable_total_filters_and_legacy_contract(capacity, caplog):
    _, client, ids, _, _ = capacity
    url = f"/api/managers/{ids['a']}/mail-attachment-routes"
    with caplog.at_level(logging.INFO, logger="app.mail_routing"):
        pages = [client.get(url, params={"paginated": True, "limit": 100, "offset": offset}).json()
                 for offset in (0, 100, 200)]
    assert [page["count"] for page in pages] == [100, 100, 20]
    assert all(page["total"] == 220 for page in pages)
    assert [item["id"] for page in pages for item in page["items"]] == [f"r02-route-{i:04}" for i in reversed(range(220))]
    assert "scanned=0 created=0 elapsed_ms=" in caplog.text
    legacy = client.get(url, params={"limit": 2}).json()
    assert set(legacy) == {"items", "count"} and legacy["count"] == 2
    filtered = client.get(url, params={"paginated": True, "status": "pending", "category": "ordinary_notice", "offset": 100}).json()
    assert filtered["total"] == 110 and filtered["count"] == 10
    assert client.get(url, params={"paginated": True, "q": "R02-attachment-0000"}).json()["total"] == 1
    assert client.get(url, params={"paginated": True, "offset": 220}).json()["total"] == 220
    assert client.get(url, params={"offset": -1}).status_code == 422
    login(client, "otherops")
    assert client.get(url, params={"paginated": True}).status_code == 403


def test_product_scope_is_applied_before_paging_and_routing_output(capacity, monkeypatch):
    app, client, ids, hidden, allowed = capacity
    import app.business_matters as business
    import app.security as security
    original_rights = security.rights

    def restricted_rights(session, actor, manager_id):
        access = dict(original_rights(session, actor, manager_id))
        if actor.id == ids["colleague"] and manager_id == ids["a"]:
            access["all_products"] = False
        return access

    # Current investor readers have all_products. Simulate a future narrower
    # policy without weakening production role definitions, exercising SQL scope.
    monkeypatch.setattr(security, "rights", restricted_rights)
    monkeypatch.setattr(business, "rights", restricted_rights)
    with app.state.factory.begin() as session:
        for index in (0, 110):
            session.add(MailAttachmentCandidate(
                manager_id=ids["a"], route_id="r02-route-0218", business_matter_id=f"r02-matter-{index:04}",
                score=80, confidence_level="high", reasons=[],
            ))
            session.add(MailAttachmentDecision(
                manager_id=ids["a"], route_id="r02-route-0218", business_matter_id=f"r02-matter-{index:04}",
                decision="corrected", actor_id=ids["ops"], details={"previous_business_matter_id": "r02-matter-0000"},
            ))
        # Even a duplicate warning must not reveal an inaccessible matter.
        hidden_matter = session.get(BusinessMatter, "r02-matter-0000")
        hidden_matter.external_business_ref = "R02-REF-0110"
        route = session.get(MailAttachmentRoute, "r02-route-0219")
        route.confirmed_business_matter_id = "r02-matter-0000"
        route.status = "confirmed"
    login(client, "colleague")
    url = f"/api/managers/{ids['a']}/business-matters"
    page = client.get(url, params={"paginated": True, "limit": 5}).json()
    assert page["total"] == 10 and [item["id"] for item in page["items"]] == [f"r02-matter-{i:04}" for i in range(110, 115)]
    assert len(client.get(url, params={"limit": 5}).json()) == 5
    assert page["items"][0]["warnings"] == []
    assert client.get(url, params={"paginated": True, "product_id": hidden["id"]}).status_code == 403
    assert client.get("/api/business-matters/r02-matter-0000").status_code == 403
    routes = client.get(f"/api/managers/{ids['a']}/mail-attachment-routes", params={"paginated": True, "limit": 1}).json()
    assert routes["total"] == 219 and routes["count"] == 1
    route = routes["items"][0]
    assert route["id"] == "r02-route-0218"
    assert [item["business_matter_id"] for item in route["candidates"]] == ["r02-matter-0110"]
    assert [item["business_matter_id"] for item in route["decisions"]] == ["r02-matter-0110"]
    assert "r02-matter-0000" not in str(routes)
