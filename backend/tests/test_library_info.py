import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.models import AuditEvent, Membership
from conftest import login, product


def test_info_is_free_form_scoped_and_revision_protected(env):
    app, client, ids = env
    login(client)
    base = f"/api/managers/{ids['a']}/library"
    path = base + "/info"
    first = {"product_id": product(client, ids["a"])["id"]}
    second = {"product_id": product(client, ids["a"], "P002")["id"]}
    for scope in [{}, first, second]:
        assert client.get(path, params=scope).json() == []

    company = client.post(path, json={"name": "  自定义 / 编码  ", "value": "001234"})
    assert company.status_code == 201, company.text
    info = company.json()
    assert info["name"] == "自定义 / 编码" and info["value"] == "001234"
    company_id = info["id"]
    data = {"name": "自定义 / 编码", "value": "地址第一行\n地址第二行"}
    item = client.post(path, params=first, json=data).json()
    edit = f"{path}/{item['id']}"
    assert client.get(path, params=first).json() == [item]
    assert item["value"] == data["value"]
    assert client.get(path, params=second).json() == []
    assert client.get(path).json() == [info]
    assert client.get(base, params=first).json() == []

    update = {"name": "新名称", "value": "021-05678900", "revision": 1}
    assert client.put(edit, params=second, json=update).status_code == 404
    assert client.post(edit + "/delete", json={"revision": 1}).status_code == 404
    changed = client.put(edit, params=first, json=update).json()
    assert changed == {**update, "id": item["id"], "revision": 2}
    assert client.put(edit, params=first, json=update).status_code == 409
    assert client.post(edit + "/delete", params=first, json={"revision": 1}).status_code == 409
    assert client.get(path, params=first).json() == [changed]
    assert client.post(edit + "/delete", params=first, json={"revision": 2}).is_success
    assert client.get(path, params=first).json() == []
    assert client.get(path).json() == [info]
    assert client.post(f"{path}/{company_id}/delete", json={"revision": 1}).is_success
    assert client.get(path).json() == []
    with app.state.factory() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.object_id == item["id"])).all()
        assert {event.action for event in events} == {
            "library.info_added", "library.info_updated", "library.info_deleted",
        }
        assert all(set(event.details) == {"revision", "product_id"} and event.actor_id == ids["ops"]
                   for event in events)


def test_info_permissions_and_validation(env):
    app, client, ids = env
    login(client)
    path = f"/api/managers/{ids['a']}/library/info"
    data = {"name": "字段", "value": "内容"}
    for change in [{"name": " "}, {"value": "\t\n"}, {"name": "A\nB"}, {"name": "x" * 121},
                   {"value": "x" * 5001}, {"value": "x\x00"}, {"value": 123}, {"product_id": "x"}]:
        assert client.post(path, json={**data, **change}).status_code == 422
    assert client.get(path).json() == []
    item = client.post(path, json=data).json()
    edited = {**data, "revision": 1}
    with app.state.factory.begin() as db:
        member = db.scalar(select(Membership).where(Membership.user_id == ids["colleague"]))
        member.roles = ["manager_head"]
    login(client, "colleague")
    assert client.get(path).json() == [item]
    assert client.post(path, json=data).status_code == 403
    order = {"previous_ids": [item["id"]], "ordered_ids": [item["id"]]}
    assert client.post(path + "/reorder", json=order).status_code == 403
    assert client.put(f"{path}/{item['id']}", json=edited).status_code == 403
    assert client.post(f"{path}/{item['id']}/delete", json={"revision": 1}).status_code == 403
    login(client, "fund")
    assert client.get(path).status_code == 403
    login(client, "otherops")
    other_path = f"/api/managers/{ids['b']}/library/info"
    foreign_product = product(client, ids["b"])["id"]
    assert client.get(path).status_code == 403
    assert client.get(other_path).json() == []
    assert client.put(f"{other_path}/{item['id']}", json=edited).status_code == 404
    assert client.post(f"{other_path}/{item['id']}/delete", json={"revision": 1}).status_code == 404
    login(client)
    assert client.get(path, params={"product_id": foreign_product}).status_code == 404
    assert client.post(path, params={"product_id": foreign_product}, json=data).status_code == 404
    assert client.post(path + "/reorder", params={"product_id": foreign_product}, json=order).status_code == 404
    assert client.get(path).json() == [item]


def test_info_order_is_scoped_and_new_entries_append(env):
    app, client, ids = env
    login(client)
    path = f"/api/managers/{ids['a']}/library/info"
    first = {"product_id": product(client, ids["a"])["id"]}
    second = {"product_id": product(client, ids["a"], "P002")["id"]}

    def add(scope, value):
        return client.post(path, params=scope, json={"name": "编码", "value": value}).json()["id"]

    def order(scope):
        return [item["id"] for item in client.get(path, params=scope).json()]

    def reorder(scope, previous, new):
        return client.post(path + "/reorder", params=scope, json={"previous_ids": previous, "ordered_ids": new})

    a, b, c = company = [add({}, value) for value in ("001", "002", "003")]
    x, y = [add(first, value) for value in ("01", "02")]
    z = add(second, "00")
    assert order({}) == company
    for invalid in ([a, b], [a, b, b], [a, b, x], [c, b, a, c]):
        assert reorder({}, company, invalid).status_code == 422
    assert reorder({}, company, [c, a, b]).is_success
    assert reorder({}, company, [b, c, a]).status_code == 409
    assert order(first) == [x, y]
    assert reorder(first, [x, y], [y, z]).status_code == 422
    assert reorder(first, [x, y], [y, x]).is_success
    assert order(first) == [y, x] and order(second) == [z]
    assert order({}) == [c, a, b]
    d = add({}, "004")
    assert reorder({}, [c, a, b], company).status_code == 409
    assert order({}) == [c, a, b, d]
    assert client.put(f"{path}/{c}", json={"name": "新名称", "value": "0003", "revision": 1}).is_success
    assert client.post(f"{path}/{a}/delete", json={"revision": 1}).is_success
    assert order({}) == [c, b, d]
    with app.state.factory() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.action == "library.info_reordered")).all()
        assert len(events) == 2
        assert all(set(event.details) == {"ordered_ids", "product_id"} for event in events)


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="PostgreSQL locking")
def test_concurrent_info_reorders_preserve_the_first_save(env):
    _, client, ids = env
    login(client)
    path = f"/api/managers/{ids['a']}/library/info"
    a, b, c = previous = [client.post(path, json={"name": name, "value": "1"}).json()["id"] for name in "甲乙丙"]

    def reorder(order):
        return client.post(path + "/reorder", json={"previous_ids": previous, "ordered_ids": order})

    orders = [[b, a, c], [c, a, b]]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(reorder, orders))
    statuses = [result.status_code for result in results]
    assert sorted(statuses) == [200, 409]
    assert [item["id"] for item in client.get(path).json()] == orders[statuses.index(200)]


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="PostgreSQL locking")
def test_concurrent_info_edits_preserve_the_first_save(env):
    _, client, ids = env
    login(client)
    path = f"/api/managers/{ids['a']}/library/info"
    item = client.post(path, json={"name": "名称", "value": "原文"}).json()

    def edit(value):
        return client.put(f"{path}/{item['id']}", json={"revision": 1, "name": "名称", "value": value})

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(edit, ["甲", "乙"]))
    assert sorted(result.status_code for result in results) == [200, 409]
    assert client.get(path).json() == [result.json() for result in results if result.is_success]
