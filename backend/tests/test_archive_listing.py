from sqlalchemy import select

from app.models import (DocumentMaterial, MailItem, MaterialScope, MaterialVersionState,
                        Membership, ParseJob)
from app.services import archive
from conftest import login, product
from test_archive_extraction import package, run, zipped


def data_mail(env, category="reconciliation_data"):
    app, client, ids = env
    login(client)
    p = product(client, ids["a"], "DATA1")
    raw = zipped([
        ("内部/流水.DBF", b"dbf"), ("结算明细.txt", b"txt"), ("报送.Xml", b"xml"),
        ("DATA1明细.txt", b"linked"), ("附件.pdf", b"pdf"),
    ])
    _, root_id, mail_id = package(env, raw, filename="每日报送.zip")
    with app.state.factory.begin() as db:
        db.get(MailItem, mail_id).category = category
    assert run(env) == 1
    return p, root_id, raw


def listing(env, **params):
    _, client, ids = env
    response = client.get(f"/api/managers/{ids['a']}/documents", params={
        "paginated": "true", "file_kind": "grouped", **params,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_archive_display_groups_before_pagination_searches_children_and_links_original(env):
    app, client, ids = env
    p, root, raw = data_mail(env)
    base = f"/api/managers/{ids['a']}"
    original = listing(env, file_kind="files")
    assert original["total"] == 6
    page = listing(env)
    assert page["total"] == 4
    assert {d["filename"] for d in page["items"]} == {
        "每日报送.zip", "DATA1明细.txt", "附件.pdf", "单独交易确认函.pdf",
    }
    assert next(d for d in page["items"] if d["id"] == root)["folded_count"] == 3
    pages = [listing(env, limit=1, offset=i) for i in range(5)]
    assert all(one["total"] == 4 for one in pages)
    assert [d["id"] for one in pages for d in one["items"]] == [d["id"] for d in page["items"]]
    assert listing(env, q="每日报送")["items"][0]["folded_count"] == 3
    assert listing(env, product_id=p["id"])["total"] == 1
    children = listing(env, archive_id=root)
    assert {d["filename"] for d in children["items"]} == {"流水.DBF", "结算明细.txt", "报送.Xml"}
    assert listing(env, archive_id=root, offset=2, limit=2)["items"] == children["items"][2:]
    assert listing(env, archive_id="unrelated")["total"] == 0
    child, = listing(env, q="流水.dbf")["items"]
    assert child in children["items"]
    assert client.get(f"/api/documents/{root}/download").content == raw
    assert client.get(f"/api/documents/{child['id']}/download").content == b"dbf"

    scope = {"product_id": p["id"]}
    folder = client.post(base + "/library/folders", json={**scope, "name": "复核资料"}).json()
    link = {**scope, "parent_id": folder["id"], "document_ids": [child["id"]]}
    assert client.post(base + "/library/link", json=link).json() == {"added": 1}
    assert client.post(base + "/library/link", json=link).json() == {"added": 0}
    assert any(d["document_id"] == child["id"] and d["parent_id"] == folder["id"]
               for d in client.get(base + "/library", params=scope).json())
    assert listing(env, file_kind="files") == original
    with app.state.factory.begin() as db:
        db.get(DocumentMaterial, child["id"]).status = "organized"
    assert listing(env)["total"] == 5
    assert listing(env, archive_id=root)["total"] == 2


def test_archive_visibility_and_actionable_mail(env):
    app, client, ids = env
    _, root, _ = data_mail(env, "action_required")
    assert listing(env)["total"] == 6
    assert listing(env, archive_id=root)["total"] == 0
    with app.state.factory.begin() as db:
        db.scalar(select(MailItem)).category = "unknown"
        db.scalar(select(Membership).where(Membership.user_id == ids["fund"])).roles = ["manager_head"]
    assert listing(env, archive_id=root)["total"] == 3
    login(client, "fund")
    assert listing(env, q="流水")["total"] == listing(env, q="每日报送")["total"] == 0
    assert not any(d.get("folded_count") for d in listing(env)["items"])
    params = {"file_kind": "grouped", "paginated": True, "archive_id": root}
    assert client.get(f"/api/managers/{ids['a']}/documents", params=params).status_code == 403
    login(client, "otherops")
    assert client.get(f"/api/managers/{ids['a']}/documents", params=params).status_code == 403
    assert client.get(f"/api/managers/{ids['b']}/documents", params=params).json()["total"] == 0


def test_archive_calendar_and_uploaded_files(env):
    app, client, ids = env
    login(client)
    with app.state.factory.begin() as db:
        for index, stamp in enumerate(["01T15:59:59", "01T16:00:00", "02T15:59:59", "02T16:00:00"]):
            archive(db, app.state.settings, ids["a"], f"上传{index}.txt", b"txt", "upload",
                    received_at=f"2026-01-{stamp}+00:00")
        archive(db, app.state.settings, ids["a"], "保留原包.zip", b"zip", "library")
    assert listing(env)["total"] == 5
    assert listing(env, source="library")["items"][0]["filename"] == "保留原包.zip"
    page = listing(env, source="upload", saved_from="2026-01-02", saved_to="2026-01-02")
    assert [d["filename"] for d in page["items"]] == ["上传2.txt", "上传1.txt"]
    assert client.get(f"/api/managers/{ids['a']}/documents", params={
        "paginated": True, "file_kind": "grouped", "saved_from": "2026-01-03", "saved_to": "2026-01-02",
    }).status_code == 422

def test_keeps_linked_reviewed_and_actionable_files_visible(env):
    app, _, ids = env
    _, root, _ = data_mail(env, "futures_settlement")
    first, second, third = listing(env, archive_id=root)["items"]
    with app.state.factory.begin() as db:
        db.add(MaterialScope(manager_id=ids["a"], logical_material_id=first["logical_material_id"],
                             scope_type="business", scope_id="confirmed"))
        db.get(MaterialVersionState, second["material_version_id"]).verification_status = "valid"
        db.add(ParseJob(manager_id=ids["a"], document_id=third["id"], status="review"))
    assert listing(env, archive_id=root)["total"] == 0
    assert {d["id"] for d in listing(env)["items"]} == {
        d["id"] for d in listing(env, file_kind="files")["items"]
    }


def test_no_group_without_a_visible_mail_package(env):
    app, _, ids = env
    _, root, _ = data_mail(env)
    with app.state.factory.begin() as db:
        db.add(DocumentMaterial(document_id=root, manager_id=ids["a"], category="nav_valuation",
                                organization_source="system_parse", status="organized"))
    assert listing(env, archive_id=root)["total"] == 0
    assert listing(env)["total"] == 6
    package(env, zipped([("直接上传.txt", b"direct")]), direct=True)
    assert run(env) == 1
    assert listing(env, source="upload")["items"][0]["filename"] == "直接上传.txt"
