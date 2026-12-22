"""Regression tests for automatic reports. All rendering paths use the test archive."""

import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from uuid import uuid4
from zipfile import ZipFile

import pytest
from app.models import Product, ProductGrant, User
from app.weekly_reports.canvas import CanvasLayout
from app.weekly_reports.models import PublicationJob as Job
from app.weekly_reports.models import ReportSchedule
from app.weekly_reports.performance import evaluate
from app.weekly_reports.policy import Plan, parse_series
from app.weekly_reports.publication import (
    claim,
    next_time,
    process_one,
    schedule_due,
    stamp,
)
from conftest import login, product
from fastapi import HTTPException
from openpyxl import Workbook
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from test_weekly_report_center import add_nav, create

DAY = "2026-11-27"
AT = datetime(2026, 11, 27, 10, 30, tzinfo=UTC)
APPROVE = {"decision": "approved", "note": "已核对当期来源及份额口径"}


def setup_plan(env, *, missing=False, **changes):
    app, client, ids = env
    login(client)
    base = f"/api/managers/{ids['a']}"
    p = product(client, ids["a"], shares=["B"])
    sid = p["shares"][0]["id"]
    with app.state.factory.begin() as session:
        session.get(Product, p["id"]).established_on = "2026-11-20"
    add_nav(client, ids["a"], p, "2026-11-20", "1.0000")
    if not missing:
        add_nav(client, ids["a"], p, DAY, "1.0100")
    profile = {
        "product_id": p["id"],
        "share_id": sid,
        "alias": "样本",
        "risk": "R4",
        "lock": "半年",
        "term": "十年",
        "custodian": "示例",
        "strategy": "测试策略",
        "opening": "每周",
        "fees": "详见合同",
        "investor_fees": "无",
        "incentive": "无",
        "universe": "示例",
        "basis": "unit",
        "basis_note": "已核对无分红",
        "analysis": "观察",
        "positioning": "定位",
        "selection": "范围",
    }
    config = dict(profiles=[profile], intro="示例机构", disclaimer="内部测试", **changes)
    response = client.put(base + "/publication-plan", json={"revision": 0, "config": config})
    assert response.status_code == 200, response.text
    data = {"report_date": DAY, "shares": [sid], "revision": 1, "mode": "classic", "request_id": str(uuid4())}
    return base, p, config, data


def submit(client, base, data):
    r = client.post(base + "/publications", json=data)
    assert r.status_code == 202, r.text
    return r.json()["items"]


def render(snapshot, path):
    files = {}
    for kind in ("png", "jpg", "pdf"):
        blob = kind.encode()
        (path / f"report.{kind}").write_bytes(blob)
        files[kind] = {"sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob)}
    return {"files": files}


def test_returns_no_lookahead_dividends_shared_metrics_and_versions(env):
    app, client, ids = env
    base, p, config, data = setup_plan(env)
    add_nav(client, ids["a"], p, "2026-12-04", "1.4000")
    weights = []
    for a, b in [(100, 110), (200, 200)]:
        csv = f"日期,点位\n2026-11-20,{a}\n2026-11-27,{b}\n2026-12-04,999"
        idx = client.post(
            base + "/publication-indices",
            data={"name": "基准", "source": "测试"},
            files={"file": ("price.csv", csv)},
        )
        assert idx.status_code == 201, idx.text
        weights.append({"index_id": idx.json()["id"], "percent": 50})
    config["profiles"][0].update(
        basis="reinvest", dividends={DAY: "0.02"}, benchmark=weights, chart="compare"
    )
    payload = {"revision": 1, "config": config}
    assert client.put(base + "/publication-plan", json=payload).status_code == 200
    assert client.put(base + "/publication-plan", json=payload).status_code == 409
    assert (
        client.get(base + "/publication-plan?revision=1").json()["config"]["profiles"][0]["basis"] == "unit"
    )
    items = []
    for mode in ("focus", "classic", "summary", "management"):
        r = client.post(base + "/publication-preview", json={**data, "mode": mode, "revision": 2})
        assert r.status_code == 200, r.text
        pub = r.json()["publication"]
        assert not pub["issues"] and not pub["waits"]
        items.append(pub["items"][0])
    i = items[0]
    assert len({x["fingerprint"] for x in items}) == 1
    assert i["metrics"]["accumulated_nav"]["display"] == "1.0100"
    assert i["metrics"]["week"]["display"] == "3.00%"
    assert i["metrics"]["sharpe"]["display"] == "未满一年"
    assert i["benchmark"]["week"]["display"] == "5.00%"
    assert i["excess"]["week"]["display"] == "-2.00%"
    assert i["comparison"][-1]["date"] == DAY and D(i["comparison"][-1]["excess"]).quantize(D(".01")) == -2
    assert i["monthly"][0]["months"][10]["display"] == "3.00%"
    assert i["metrics"]["qtd"]["display"] == i["metrics"]["mtd"]["display"] == "3.00%"
    assert i["monthly"][0]["months"][11] is None
    assert "basis_note" not in i["profile"]
    draft = create(client, ids["a"], p)
    assert draft["content"]["strategy_text"] == "测试策略"
    assert draft["snapshot"]["metrics"]["week"]["display"] == "3.00%"
    with pytest.raises(DBAPIError), app.state.factory.begin() as session:
        session.execute(text("DELETE FROM report_plans WHERE revision=1"))


def test_return_windows_risk_and_gaps():
    plan = Plan()
    days = [date(2025, 1, 3) + timedelta(weeks=i) for i in range(54)]
    series = [(d, D(1) if i == 0 else D("0.8") if i == 1 else D("1.1")) for i, d in enumerate(days)]
    v, _, _ = evaluate(series, plan, True)
    assert v["drawdown_since"] == -20 and v["since"] == 10 and v["calmar"] == v["annualized"] / 20
    assert v["volatility"] > 0 and "sharpe" in v
    assert evaluate(series, Plan(risk_free=5), True)[0]["sharpe"] < v["sharpe"]
    assert "sharpe" not in evaluate(series[:1] + series[4:], plan, True)[0]
    assert "sharpe" not in evaluate([(d, D(1)) for d in days], plan, True)[0]
    assert "annualized" not in evaluate(series, plan, False)[0]
    assert evaluate(series[:2], Plan(short_annual=True), True)[0]["annualized"] < 0


def test_import_formats_and_validation():
    book = Workbook()
    book.active.append(["日期", "净值"])
    for day in (20, 27):
        book.active.append([date(2026, 11, day), 100 + day])
    buf = io.BytesIO()
    book.save(buf)
    assert parse_series(buf.getvalue(), "x.xlsx")[DAY] == "127"
    for blob in [b"date,v\n2026-11-27,1\n2026-11-27,2", b"2026-11-27,NaN", b"2026-11-27,0", b"bad"]:
        with pytest.raises(HTTPException):
            parse_series(blob, "x.csv")
    with pytest.raises(ValidationError):
        Plan(enabled=True)
    with pytest.raises(ValidationError):
        Plan(profiles=[{"product_id": "x", "share_id": "y", "benchmark": [{"index_id": "z", "percent": 90}]}])


def test_history_download_integrity_and_review(env, monkeypatch):
    app, c, ids = env
    base, _, _config, data = setup_plan(env)
    monkeypatch.setattr("app.weekly_reports.routes.render_export", render)
    j = submit(c, base, data)[0]
    path = "/api/publications/" + j["id"]
    assert submit(c, base, data)[0]["id"] == j["id"]
    assert c.get(path + "/files/pdf").status_code == 409
    assert process_one(app.state.factory, app.state.settings)
    assert not process_one(app.state.factory, app.state.settings)
    assert c.get(path).json()["source_changed"] is False
    assert c.post(path + "/review", json=APPROVE).json()["state"] == "approved"
    assert c.post(path + "/review", json=APPROVE).status_code == 409
    assert c.post(path + "/retry").status_code == 409
    bundle = c.post("/api/publication-bundle", json={"ids": [j["id"]] * 2, "kind": "pdf"})
    with ZipFile(io.BytesIO(bundle.content)) as archive:
        assert len(archive.namelist()) == 2
        assert DAY.encode() in archive.read("manifest.json")
    assert c.get(path + "/files/pdf").content == b"pdf"
    next((app.state.settings.storage / "publications").glob("*/report.pdf")).write_bytes(b"bad")
    assert c.get(path + "/files/pdf").status_code == 409
    other = product(c, ids["a"], code="VISIBLE")
    with app.state.factory.begin() as db:
        db.add(ProductGrant(user_id=ids["fund"], product_id=other["id"]))
    login(c, "colleague")
    assert c.get(path + "/files/jpg").status_code == 403
    assert c.post(base + "/publications", json={**data, "mode": "management"}).status_code == 403
    login(c, "fund")
    assert c.get(base + "/publications").json()["total"] == 0
    assert c.get(path).status_code == 403
    assert c.get(base + "/publication-plan").status_code == 403
    login(c, "otherops")
    assert c.get(path).status_code == 200  # group read only, following existing license policy
    assert c.get(path + "/files/jpg").status_code == 403
    assert c.post(path + "/review", json=APPROVE).status_code == 403
    login(c, "outsider")
    assert c.get(path).status_code == 403


def test_weekly_catchup_wait_then_generate_and_invalidate(env, monkeypatch):
    app, c, ids = env
    base, p, config, _data = setup_plan(env, missing=True, enabled=True)
    factory = app.state.factory
    monkeypatch.setattr("app.weekly_reports.routes.render_export", render)
    with factory.begin() as session:
        session.get(ReportSchedule, ids["a"]).next_at = stamp(AT)
    assert next_time(Plan(**config), AT) == stamp(AT + timedelta(days=7))
    schedule_due(factory, AT - timedelta(seconds=1))
    assert not claim(factory, AT)
    schedule_due(factory, AT)
    schedule_due(factory, AT)
    entries = c.get(base + "/publications").json()["items"]
    assert len(entries) == 2 and len({x["batch_id"] for x in entries}) == 1
    for _ in entries:
        assert process_one(factory, app.state.settings, AT)
    assert not process_one(factory, app.state.settings, AT)
    assert {j["state"] for j in c.get(base + "/publications").json()["items"]} == {"waiting"}
    add_nav(c, ids["a"], p, DAY, "1.02")
    for _ in entries:
        assert process_one(factory, app.state.settings, AT + timedelta(minutes=5))
    assert {j["state"] for j in c.get(base + "/publications").json()["items"]} == {"ready"}
    path = "/api/publications/" + entries[0]["id"]
    assert (
        c.put(
            base + "/publication-plan", json={"config": {**config, "brand": "新版"}, "revision": 1}
        ).status_code
        == 200
    )
    assert c.get(path).json()["source_changed"]
    assert c.post(path + "/review", json=APPROVE).status_code == 409
    assert c.post(path + "/review", json={**APPROVE, "decision": "rejected"}).json()["state"] == "rejected"


def test_worker_retry_and_lease_recovery(env, monkeypatch):
    app, c, _ids = env
    base, _p, _config, data = setup_plan(env)

    def failed(*args):
        raise HTTPException(503, "render failed")

    monkeypatch.setattr("app.weekly_reports.routes.render_export", failed)
    j = submit(c, base, data)[0]
    path = "/api/publications/" + j["id"]
    t = datetime.now(UTC) + timedelta(minutes=1)
    f = app.state.factory
    assert claim(f, t)
    assert not claim(f, t + timedelta(minutes=4))
    for n in (5, 6, 8):
        assert process_one(f, app.state.settings, t + timedelta(minutes=n))
    assert c.get(path).json()["state"] == "failed"
    assert c.post(path + "/retry").json()["state"] == "queued"
    monkeypatch.setattr("app.weekly_reports.routes.render_export", render)
    assert process_one(f, app.state.settings)
    assert c.get(path).json()["state"] == "ready"


def test_concurrent_schedule_and_claim(env):
    app, _c, ids = env
    if app.state.engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL race")
    setup_plan(env, enabled=True, summary=False)
    f = app.state.factory
    with f.begin() as session:
        session.get(ReportSchedule, ids["a"]).next_at = stamp(AT)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: schedule_due(f, AT), range(2)))
        leases = list(pool.map(lambda _: claim(f, AT), range(2)))
    assert len([x for x in leases if x]) == 1
    with f() as session:
        assert len(session.scalars(select(Job)).all()) == 1


def test_disabled_owner_pauses_schedule(env):
    app, _c, ids = env
    setup_plan(env, enabled=True)
    with app.state.factory.begin() as session:
        session.get(ReportSchedule, ids["a"]).next_at = stamp(AT)
        session.get(User, ids["ops"]).active = False
    schedule_due(app.state.factory, AT)
    with app.state.factory() as session:
        assert session.get(ReportSchedule, ids["a"]).next_at is None
        assert session.scalar(select(Job)) is None


def test_canvas_grid_and_page_validation():
    layout = {
        "height": 3620,
        "paginate": True,
        "nodes": [
            {
                "kind": "table",
                "id": "t",
                "x": 0,
                "y": 1810,
                "width": 900,
                "height": 400,
                "table": {
                    "cells": [[{"colspan": 2}, {}], [{"binding": "sharpe"}, {}]],
                    "widths": [1, 1],
                    "heights": [1, 1],
                },
            }
        ],
    }
    CanvasLayout(**layout)
    with pytest.raises(ValidationError):
        CanvasLayout(**{**layout, "height": 3600})
    layout["nodes"][0]["table"]["cells"][0][1] = {"rowspan": 2}
    with pytest.raises(ValidationError):
        CanvasLayout(**layout)


def test_split_event_and_incomplete_benchmark(env):
    _app, c, _ids = env
    base, _p, config, data = setup_plan(env)
    idx = c.post(
        base + "/publication-indices",
        data={"name": "示例", "source": "测试"},
        files={"file": ("index.csv", "日期,点位\n2026-11-20,100\n2026-11-26,102")},
    )
    profile = config["profiles"][0]
    profile.update(
        basis="reinvest",
        splits={DAY: "0.5"},
        dividends={DAY: "0.495"},
        benchmark=[{"index_id": idx.json()["id"], "percent": 100}],
    )
    assert c.put(base + "/publication-plan", json={"revision": 1, "config": config}).status_code == 200
    entry = c.post(base + "/publication-preview", json={**data, "revision": 2}).json()["publication"]
    assert entry["items"][0]["metrics"]["week"]["display"] == "0.00%"
    assert entry["items"][0]["benchmark"]["week"]["raw"] is None
    assert any("同日点位" in msg for msg in entry["issues"])
    profile["splits"] = {"2026-11-25": "0.5"}
    assert c.put(base + "/publication-plan", json={"revision": 2, "config": config}).status_code == 200
    entry = c.post(base + "/publication-preview", json={**data, "revision": 3}).json()["publication"]
    assert entry["items"][0]["metrics"]["week"]["raw"] is None
    assert any("拆分" in msg for msg in entry["issues"])


def test_missing_fields_and_explicit_date_block_approval(env, monkeypatch):
    app, c, _ids = env
    base, _p, config, data = setup_plan(env)
    config["profiles"][0].update(basis="pending", calendar="exact", fees="  ")
    assert c.put(base + "/publication-plan", json={"revision": 1, "config": config}).status_code == 200
    assert c.post(
        base + "/publication-preview", json={**data, "revision": 2, "report_date": "2026-11-28"}
    ).json()["publication"]["waits"]
    monkeypatch.setattr("app.weekly_reports.routes.render_export", render)
    j = submit(c, base, {**data, "revision": 2})[0]
    assert process_one(app.state.factory, app.state.settings)
    path = "/api/publications/" + j["id"]
    assert "收益口径" in c.get(path).json()["message"]
    assert c.post(path + "/review", json=APPROVE).status_code == 409


def test_mixed_readiness_and_batch_consistency(env, monkeypatch):
    app, c, ids = env
    base, first, config, data = setup_plan(env)
    f = app.state.factory
    monkeypatch.setattr("app.weekly_reports.routes.render_export", render)
    late = product(c, ids["a"], code="LATE", shares=["B"])
    sid = late["shares"][0]["id"]
    with f.begin() as session:
        session.get(Product, late["id"]).established_on = "2026-11-20"
    add_nav(c, ids["a"], late, "2026-11-20", "1")
    config["profiles"].append(
        {
            **config["profiles"][0],
            "share_id": sid,
            "product_id": late["id"],
            "alias": "迟到",
            "layout": "focus",
        }
    )
    response = c.put(base + "/publication-plan", json={"revision": 1, "config": config})
    assert response.status_code == 200, response.text
    request = {**data, "revision": 2, "shares": [*data["shares"], sid], "mode": "batch"}
    jobs = submit(c, base, request)
    assert len(jobs) == 3
    # Use the simulated report week, independent of the machine date and 14-day timeout.
    t = AT
    with f.begin() as session:
        for job in jobs:
            session.get(Job, job["id"]).next_at = stamp(t)
    for _ in jobs:
        assert process_one(f, app.state.settings, t)
    states = {i["layout"]: i["state"] for i in c.get(base + "/publications").json()["items"]}
    assert states == {"classic": "ready", "focus": "waiting", "summary": "waiting"}
    add_nav(c, ids["a"], late, DAY, "1.02")
    # Change a shared input while the summary is waiting. A new batch must freeze all members again.
    with f.begin() as session:
        session.get(Product, first["id"]).name = "更正后的名称"
    for _ in range(2):
        assert process_one(f, app.state.settings, t + timedelta(minutes=5))
    results = {i["layout"]: i for i in c.get(base + "/publications").json()["items"]}
    assert results["focus"]["state"] == "ready"
    assert results["summary"]["state"] == "failed"
    assert "同批次" in results["summary"]["message"]
    assert c.get("/api/publications/" + results["classic"]["id"]).json()["source_changed"]
    new_jobs = submit(c, base, {**request, "request_id": str(uuid4())})
    for _ in new_jobs:
        assert process_one(f, app.state.settings, datetime.now(UTC) + timedelta(minutes=1))
    assert all(c.get("/api/publications/" + j["id"]).json()["state"] == "ready" for j in new_jobs)
