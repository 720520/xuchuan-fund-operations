import io
import os
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select

from app.models import Document, DocumentMaterial, Membership, ParseJob
from conftest import login, product


def upload(client, path, filename="公司介绍.txt", data=b"abc", **params):
    response = client.post(path + "/upload", files={"file": (filename, data)}, params=params)
    assert response.status_code == 201, response.text
    return response.json()["added"]


def folder(client, path, name, **params):
    response = client.post(path + "/folders", json={"name": name, **params})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_only_explicit_files_and_non_destructive_edits(env):
    app, client, ids = env
    login(client)
    base = f"/api/managers/{ids['a']}"
    path = base + "/library"
    p = product(client, ids["a"])
    scope = {"product_id": p["id"]}
    archived = client.post(base + "/documents", data={"save_only": True, **scope},
                           files={"file": ("原件.txt", b"archive")}).json()
    assert client.get(path).json() == client.get(path, params=scope).json() == []
    assert upload(client, path) == 1
    assert upload(client, path) == 0
    assert upload(client, path, data=b"another file") == 1
    files = client.get(path).json()
    assert {entry["name"] for entry in files} == {"公司介绍.txt", "公司介绍 (2).txt"}
    assert client.get(path, params=scope).json() == []
    result = client.post(path + "/link", json={**scope, "document_ids": [archived["id"]]})
    assert result.json() == {"added": 1}
    item, = client.get(path, params=scope).json()
    edit = f"{path}/{item['id']}"
    assert client.post(edit + "/rename", json={"revision": 1, "name": "新名称.txt"}).status_code == 200
    assert client.post(edit + "/remove", json={"revision": 1}).status_code == 409
    renamed, = client.get(path, params=scope).json()
    assert renamed["name"] == "新名称.txt" and renamed["filename"] == "原件.txt"
    assert client.post(edit + "/remove", json={"revision": 2}).status_code == 200
    assert client.get(path, params=scope).json() == []
    assert client.get(f"/api/documents/{archived['id']}/download").content == b"archive"
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Document)) == 3
        assert db.scalar(select(func.count()).select_from(ParseJob)) == 0


def test_move_tree_and_download(env):
    _, client, ids = env
    login(client)
    path = f"/api/managers/{ids['a']}/library"
    scope = {"product_id": product(client, ids["a"])["id"]}
    root = folder(client, path, "资料")
    child = folder(client, path, "子目录", parent_id=root)
    assert client.post(path + "/folders", json={"name": "资料"}).status_code == 409
    assert client.post(path + "/folders", json={"name": "../文件"}).status_code == 422
    upload(client, path, parent_id=child)
    upload(client, path, parent_id=root, data=b"def")
    assert client.post(f"{path}/{root}/remove", json={"revision": 1}).status_code == 409
    assert client.post(f"{path}/{root}/move", json={"revision": 1, "parent_id": child}).status_code == 422
    assert client.post(f"{path}/{root}/move", json={"revision": 1, **scope}).status_code == 200
    assert client.get(path).json() == []
    files = client.get(path, params=scope).json()
    assert len(files) == 4 and all(item["revision"] == 2 for item in files)
    assert client.post(path + "/folders", json={"name": "旧位置", "parent_id": root}).status_code == 409
    keys = [item["id"] for item in files if item["document_id"]]
    assert client.post(path + "/folders", json={"name": "非法", "parent_id": keys[0], **scope}).status_code == 409
    result = client.post(path + "/download", json={"entry_ids": keys})
    assert result.status_code == 200
    with zipfile.ZipFile(io.BytesIO(result.content)) as bundle:
        assert set(bundle.namelist()) == {"公司介绍.txt", "公司介绍 (2).txt"}
        assert {bundle.read(name) for name in bundle.namelist()} == {b"abc", b"def"}
    assert client.post(f"{path}/{keys[0]}/move", json={"revision": 2}).status_code == 200
    assert len(client.get(path).json()) == 1


def test_recheck_archive_sensitive_and_manager_access(env):
    app, client, ids = env
    login(client)
    path = f"/api/managers/{ids['a']}/library"
    upload(client, path)
    entry, = client.get(path).json()
    key = entry["id"]
    selection = {"entry_ids": [key]}
    login(client, "colleague")
    assert len(client.get(path).json()) == 1
    assert client.post(path + "/download", json=selection).status_code == 403
    login(client, "fund")
    assert client.get(path).status_code == 403
    assert client.post(path + "/folders", json={"name": "公司"}).status_code == 403
    login(client, "otherops")
    other = f"/api/managers/{ids['b']}/library"
    other_scope = {"product_id": product(client, ids["b"])["id"]}
    assert client.get(path).status_code == 403
    assert client.post(other + "/download", json=selection).status_code == 404
    assert client.post(other + f"/{key}/remove", json={"revision": 1}).status_code == 404
    assert client.post(other + "/link", json={"document_ids": [entry["document_id"]]}).status_code == 403
    login(client)
    assert client.post(path + f"/{key}/move", json={"revision": 1, **other_scope}).status_code == 404
    with app.state.factory.begin() as db:
        member = db.scalar(select(Membership).where(Membership.user_id == ids["colleague"]))
        member.roles = ["manager_head"]
        member.can_download = True
        db.get(DocumentMaterial, entry["document_id"]).sensitivity = "investor_sensitive"
    login(client, "colleague")
    assert client.get(path).json() == []
    assert client.post(path + "/download", json=selection).status_code == 403
    assert client.post(path + "/folders", json={"name": "公司"}).status_code == 403


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="PostgreSQL locking")
def test_concurrent_moves_cannot_make_cycle(env):
    _, client, ids = env
    login(client)
    path = f"/api/managers/{ids['a']}/library"
    a, b = folder(client, path, "一"), folder(client, path, "二")

    def move(pair):
        entry_id, parent_id = pair
        return client.post(f"{path}/{entry_id}/move", json={"revision": 1, "parent_id": parent_id}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(move, [(a, b), (b, a)])) == [200, 422]


def test_library_upload_preserves_filenames_and_does_not_expand_packages(env):
    from app.archive_extraction import discover_extractions
    from app.models import ArchiveExtractionJob

    app, client, ids = env
    login(client)
    base = f"/api/managers/{ids['a']}"
    path = base + "/library"
    upload(client, path, "公司介绍.txt", b"one")
    upload(client, path, "年会资料.txt", b"one")
    upload(client, path, "备忘.eml", b"Subject: QA\r\n\r\nexample")
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as bundle:
        bundle.writestr("文件.txt", b"contents")
    upload(client, path, "资料.zip", raw.getvalue())
    entries = client.get(path).json()
    assert len(entries) == 4
    with app.state.factory.begin() as db:
        assert not discover_extractions(db)
        assert db.scalar(select(func.count()).select_from(ArchiveExtractionJob)) == 0
    for entry in entries:
        assert client.post(f"{path}/{entry['id']}/remove", json={"revision": 1}).is_success
    assert not client.get(path).json()
    params = {"paginated": "true", "file_kind": "files"}
    original = client.get(base + "/documents", params=params).json()["items"]
    assert {item["filename"] for item in original} == {"资料.zip", "公司介绍.txt", "年会资料.txt", "备忘.eml"}
    with app.state.factory.begin() as db:
        member = db.scalar(select(Membership).where(Membership.user_id == ids["colleague"]))
        member.roles = ["manager_head"]
        member.can_download = True
    login(client, "colleague")
    visible = client.get(base + "/documents", params=params).json()["items"]
    assert {item["filename"] for item in visible} == {"公司介绍.txt", "年会资料.txt"}
