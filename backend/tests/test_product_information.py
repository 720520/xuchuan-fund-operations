from sqlalchemy import select

from app.models import AuditEvent, DocumentMaterial
from conftest import login, product
from test_material_organization import upload_material, organization
from test_material_versions import organize


def information(revision=1, **changes):
    return {"revision": revision, "established_on": "2026-01-15", "filing_code": "ABC123",
            "product_notes": "开放业务以公告为准\n联系人：运营", "reason": "核对产品文件", **changes}


def test_information_persists_audit_and_preserves_custody(env):
    app, client, ids = env
    login(client)
    p = product(client, ids["a"])
    endpoint = f"/api/products/{p['id']}/information"
    custody = client.put(f"/api/products/{p['id']}/operations", json={
        "revision": 1, "custodian_name": "托管机构", "custodian_url": "https://example.com", "reason": "核对",
    })
    assert custody.status_code == 200
    response = client.put(endpoint, json=information(2))
    assert response.status_code == 200, response.text
    assert response.json()["custodian_name"] == "托管机构"
    assert response.json()["operations_revision"] == 3
    listed = client.get(f"/api/managers/{ids['a']}/products").json()[0]
    assert listed["product_notes"] == information()["product_notes"]
    assert listed["established_on"] == "2026-01-15"
    assert listed["filing_code"] == "ABC123"
    assert client.put(endpoint, json=information(2)).status_code == 409
    with app.state.factory() as db:
        events = list(db.scalars(select(AuditEvent).where(AuditEvent.action == "product.information_updated")))
        assert len(events) == 1
        assert events[0].details["before"]["product_notes"] is None
        assert events[0].details["after"]["filing_code"] == "ABC123"
    cleared = client.put(endpoint, json=information(3, established_on=None, filing_code="", product_notes=" "))
    assert cleared.status_code == 200
    assert cleared.json()["product_notes"] is None
    assert cleared.json()["filing_code"] is None


def test_information_permissions_and_validation(env):
    _, client, ids = env
    login(client)
    p = product(client, ids["a"])
    endpoint = f"/api/products/{p['id']}/information"
    for account in ["colleague", "fund", "otherops", "outsider"]:
        login(client, account)
        assert client.put(endpoint, json=information()).status_code == 403
    login(client)
    for changes in [{"established_on": "2026-02-30"}, {"filing_code": "x" * 81},
                    {"product_notes": "x" * 5001}, {"reason": " "}]:
        assert client.put(endpoint, json=information(**changes)).status_code == 422


def test_product_collections_scope_search_pagination_and_data_evidence(env):
    app, client, ids = env
    login(client)
    first = product(client, ids["a"], "INFO1")
    second = product(client, ids["a"], "INFO2")
    endpoint = f"/api/managers/{ids['a']}/documents"
    documents = []
    for index, category in enumerate(["contract", "filing", "custody_account", "periodic_report", "nav_valuation"]):
        doc = upload_material(client, ids["a"], first["id"], filename=f"材料{index}.pdf", content=f"file{index}".encode())
        saved = client.put(f"/api/documents/{doc['id']}/material", json=organization(0, [first["id"]], category=category, title=f"材料{index}"))
        assert saved.status_code == 200, saved.text
        documents.append(doc)
    with app.state.factory.begin() as db:
        db.get(DocumentMaterial, documents[-1]["id"]).organization_source = "system_parse"
    extra = upload_material(client, ids["a"], second["id"], content=b"other-product")
    params = {"paginated": "true", "product_id": first["id"], "product_collection": "common", "file_kind": "files", "limit": 2}
    first_page = client.get(endpoint, params=params).json()
    assert first_page["total"] == 3
    assert len(first_page["items"]) == 2
    second_page = client.get(endpoint, params={**params, "offset": 2}).json()
    assert len(second_page["items"]) == 1
    assert {d["id"] for d in first_page["items"] + second_page["items"]} == {d["id"] for d in documents[:3]}
    search = client.get(endpoint, params={**params, "q": "材料1"}).json()
    assert search["total"] == 1
    assert search["items"][0]["id"] == documents[1]["id"]
    for collection, expected in [("contracts", 2), ("accounts", 1), ("reports", 1), ("all", 4)]:
        payload = client.get(endpoint, params={**params, "product_collection": collection, "limit": 100}).json()
        assert payload["total"] == expected
        assert extra["id"] not in {d["id"] for d in payload["items"]}
    # A moved file must follow its current organization, not its upload-time product.
    moved = client.put(f"/api/documents/{documents[0]['id']}/material", json=organization(1, [second["id"]]))
    assert moved.status_code == 200
    assert client.get(endpoint, params=params).json()["total"] == 2
    assert client.get(endpoint, params={**params, "product_id": second["id"]}).json()["total"] == 1
    assert client.get(endpoint, params={**params, "product_id": ""}).status_code == 422
    assert client.get(endpoint, params={**params, "paginated": "false"}).status_code == 422
    login(client, "outsider")
    assert client.get(endpoint, params=params).status_code == 403


def test_common_shows_latest_version_and_all_preserves_history(env):
    _, client, ids = env
    login(client)
    p = product(client, ids["a"])
    doc = upload_material(client, ids["a"], p["id"])
    saved = client.put(f"/api/documents/{doc['id']}/material", json=organize(doc, [p["id"]])).json()
    replacement = client.post(f"/api/logical-materials/{saved['logical_material_id']}/versions",
        data={"logical_revision": saved["logical_revision"], "verification_status": "pending_verification"},
        files={"file": ("新版.pdf", b"new-version", "application/pdf")})
    assert replacement.status_code == 201, replacement.text
    endpoint = f"/api/managers/{ids['a']}/documents"
    params = {"paginated": "true", "product_id": p["id"], "product_collection": "common"}
    common = client.get(endpoint, params=params).json()
    assert common["total"] == 1
    assert common["items"][0]["version_no"] == 2
    assert common["items"][0]["verification_status"] == "pending_verification"
    assert client.get(endpoint, params={**params, "product_collection": "all"}).json()["total"] == 2


def test_product_files_hide_nav_mail_direct_and_zip_attachments_without_deleting(env):
    from app.models import DocumentMaterialProduct, MailAttachmentRoute, MailItem
    from app.services import archive

    app, client, ids = env
    login(client)
    p = product(client, ids["a"])
    with app.state.factory.begin() as db:
        root = archive(db, app.state.settings, ids["a"], "nav.eml", b"Subject: NAV\n\nbody", "email")
        mail = MailItem(manager_id=ids["a"], document_id=root.id, category="nav_valuation", title="净值与估值", handling_mode="receipt")
        db.add(mail)
        db.flush()
        package = archive(db, app.state.settings, ids["a"], "attachments.zip", b"package", "email", parent_id=root.id)
        hidden = [
            archive(db, app.state.settings, ids["a"], "日报.pdf", b"nav-direct", "email", parent_id=root.id),
            archive(db, app.state.settings, ids["a"], "附件.pdf", b"nav-zip", "email", parent_id=package.id),
            archive(db, app.state.settings, ids["a"], "旧附件.pdf", b"nav-legacy", "email", metadata={"zip_sha256": package.sha256}),
            archive(db, app.state.settings, ids["a"], "每日估值表.xlsx", b"nav-unparsed", "upload"),
            archive(db, app.state.settings, ids["a"], "未知.pdf", b"nav-routed", "email"),
            archive(db, app.state.settings, ids["a"], "参考.pdf", b"nav-classified", "upload"),
        ]
        visible = archive(db, app.state.settings, ids["a"], "季度报告.pdf", b"quarterly", "upload")
        for doc in [*hidden, visible]:
            db.add(DocumentMaterial(document_id=doc.id, manager_id=ids["a"], category="periodic_report", status="pending"))
            db.add(DocumentMaterialProduct(document_id=doc.id, manager_id=ids["a"], product_id=p["id"]))
        db.flush()
        db.get(DocumentMaterial, hidden[-1].id).category = "nav_valuation"
        db.add(MailAttachmentRoute(manager_id=ids["a"], mail_item_id=mail.id, document_id=hidden[-2].id, category="nav"))
        hidden_ids, visible_id, mail_id = [d.id for d in hidden], visible.id, mail.id
    endpoint = f"/api/managers/{ids['a']}/documents"
    params = {"paginated": "true", "product_id": p["id"], "product_collection": "all", "limit": 1}
    for collection in ["all", "reports"]:
        result = client.get(endpoint, params={**params, "product_collection": collection})
        assert result.status_code == 200, result.text
        assert result.json()["total"] == 1
        assert result.json()["items"][0]["id"] == visible_id
    assert client.get(endpoint, params={**params, "q": "估值"}).json()["total"] == 0
    assert client.get(endpoint, params={**params, "offset": 1}).json()["items"] == []
    # Only product collections change: source browsing and downloads remain intact.
    source = client.get(endpoint, params={"paginated": "true", "mail_item_id": mail_id}).json()
    assert hidden_ids[0] in {doc["id"] for doc in source["items"]}
    assert client.get(f"/api/documents/{hidden_ids[0]}/download").content == b"nav-direct"


def test_investor_shares_group_uses_product_evidence_and_permissions(env):
    from app.models import DocumentMaterialProduct, Investor, InvestorPositionSnapshot, Membership
    from app.services import archive

    app, client, ids = env
    login(client)
    first = product(client, ids["a"], "SHARE1")
    second = product(client, ids["a"], "SHARE2")
    with app.state.factory.begin() as db:
        investor = Investor(manager_id=ids["a"], display_name="测试投资者", investor_type="individual", source="manual", status="confirmed", created_by=ids["ops"])
        db.add(investor)
        db.flush()
        statement = archive(db, app.state.settings, ids["a"], "汇总附件.xlsx", b"share-statement", "email")
        confirmation = archive(db, app.state.settings, ids["a"], "投资者交易确认函.pdf", b"share-confirmation", "upload")
        contract = archive(db, app.state.settings, ids["a"], "基金合同.pdf", b"contract", "upload")
        for doc, kind in [(statement, "position_statement"), (confirmation, "share_confirmation"), (contract, "contract")]:
            db.add(DocumentMaterial(document_id=doc.id, manager_id=ids["a"], category="contract" if kind == "contract" else "subscription_redemption", material_type=kind, sensitivity="standard"))
        for doc in [confirmation, contract]:
            db.add(DocumentMaterialProduct(manager_id=ids["a"], document_id=doc.id, product_id=first["id"]))
        db.add(InvestorPositionSnapshot(manager_id=ids["a"], investor_id=investor.id, product_id=first["id"], share_id=first["shares"][0]["id"], as_of_date="2026-12-10", units=100, source_document_id=statement.id, created_by=ids["ops"]))
        # Archive access without the investor permission must not reveal even
        # legacy share documents that were incorrectly marked standard.
        member = db.scalar(select(Membership).where(Membership.user_id == ids["fund"], Membership.manager_id == ids["a"]))
        member.roles = ["manager_head"]
        statement_id, confirmation_id, contract_id = statement.id, confirmation.id, contract.id
    endpoint = f"/api/managers/{ids['a']}/documents"
    params = {"paginated": "true", "product_id": first["id"], "product_collection": "investor_shares", "limit": 1}
    pages = [client.get(endpoint, params={**params, "offset": offset}).json() for offset in [0, 1]]
    assert all(page["total"] == 2 for page in pages)
    assert {doc["id"] for page in pages for doc in page["items"]} == {statement_id, confirmation_id}
    assert client.get(endpoint, params={**params, "product_id": second["id"]}).json()["total"] == 0
    assert client.get(endpoint, params={**params, "product_collection": "all"}).json()["total"] == 3
    assert client.get(endpoint, params={**params, "product_collection": "common"}).json()["items"][0]["id"] == contract_id
    with app.state.factory() as db:
        assert not db.scalar(select(DocumentMaterialProduct.id).where(DocumentMaterialProduct.document_id == statement_id))
    login(client, "fund")
    assert client.get(endpoint, params=params).status_code == 403
    allowed = client.get(endpoint, params={**params, "product_collection": "all"}).json()
    assert allowed["total"] == 1
    assert allowed["items"][0]["id"] == contract_id
