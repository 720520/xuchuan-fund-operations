"""An ad hoc period belongs to the report, never to the shared plan or NAV."""

import io
import json
from zipfile import ZipFile

from app.models import ProductGrant
from app.weekly_reports.publication import process_one
from conftest import login, product
from test_publications import APPROVE, DAY, render, setup_plan, submit
from test_weekly_report_center import add_nav

END = "2026-12-11"
START = "2026-11-21"


def test_interval_overview_preview_queue_and_export_agree(env, monkeypatch):
    app, c, ids = env
    base, p, config, data = setup_plan(env)
    add_nav(c, ids["a"], p, "2026-12-04", "1.1110")
    add_nav(c, ids["a"], p, END, "1.0100")
    add_nav(c, ids["a"], p, "2026-12-18", "1.0200")
    index = c.post(
        base + "/publication-indices",
        data={"name": "示例", "source": "模拟"},
        files={"file": ("index.csv", f"日期,点位\n{DAY},100\n2026-12-04,102\n{END},103")},
    ).json()
    config["profiles"][0].update(
        basis="reinvest",
        dividends={DAY: "0.05", END: "0.0101"},
        chart="compare",
        benchmark=[{"index_id": index["id"], "percent": 100}],
    )
    config["short_annual"] = True
    assert c.put(base + "/publication-plan", json={"revision": 1, "config": config}).status_code == 200
    original = c.get(base + "/publication-plan").json()
    dates = {"report_date": END, "start_date": START}
    data.update(dates, revision=2)
    endpoint = base + "/publication-data"
    row = c.get(endpoint, params=dates).json()["items"][0]
    detail = c.get(endpoint, params={**dates, "share_id": data["shares"][0]}).json()["items"][0]
    assert "chart_points" not in row and not row["issues"]
    assert row["actual_start"] == DAY and row["nav_date"] == END
    assert row["metrics"]["since"]["display"] == "1.00%"
    assert row["metrics"]["drawdown_since"]["display"] == "-8.18%"
    assert row["metrics"]["sharpe"]["raw"] and row["metrics"]["annualized"]["raw"]
    assert detail["benchmark"]["display"] == "3.00%" and detail["excess"]["display"] == "-2.00%"
    assert detail["comparison"][0]["date"] == detail["chart_points"][0]["date"] == DAY
    assert detail["comparison"][-1]["date"] == detail["chart_points"][-1]["date"] == END
    fingerprints = set()
    for layout in ("classic", "focus", "summary", "management"):
        snap = c.post(base + "/publication-preview", json={**data, "mode": layout}).json()["publication"]
        assert snap["start_date"] == START and not snap["issues"]
        item = snap["items"][0]
        assert item["actual_start"] == DAY and item["method"]["start"] == DAY
        assert item["profile"]["start"] is None and "ytd" not in item["metrics"] and not item["monthly"]
        for key, metric in row["metrics"].items():
            assert metric["display"] == item["metrics"][key]["display"]
        fingerprints.add(item["fingerprint"])
    assert len(fingerprints) == 1
    monkeypatch.setattr("app.weekly_reports.routes.render_export", render)
    jobs = submit(c, base, {**data, "mode": "batch"})
    assert len(jobs) == 2 and all(j["start_date"] == START for j in jobs)
    assert submit(c, base, data)[0]["id"] == jobs[0]["id"]
    for _ in jobs:
        assert process_one(app.state.factory, app.state.settings)
    for j in jobs:
        path = "/api/publications/" + j["id"]
        saved = c.get(path).json()
        assert not saved["source_changed"]
        assert saved["snapshot"]["publication"]["items"][0]["fingerprint"] in fingerprints
        assert c.post(path + "/review", json=APPROVE).status_code == 200
    bundle = c.post("/api/publication-bundle", json={"ids": [j["id"] for j in jobs], "kind": "pdf"})
    with ZipFile(io.BytesIO(bundle.content)) as z:
        for entry in json.loads(z.read("manifest.json")):
            assert entry["start_date"] == START and entry["shares"][0]["actual_start"] == DAY
    assert submit(c, base, {**data, "start_date": DAY})[0]["id"] != jobs[0]["id"]
    assert c.get(base + "/publication-plan").json() == original
    standard = c.post(base + "/publication-preview", json={**data, "start_date": None}).json()["publication"]
    assert "start_date" not in standard and standard["items"][0]["method"]["start"] == "2026-11-20"
    assert standard["items"][0]["metrics"]["since"]["display"] != "1.00%"


def test_bounds_and_no_pre_interval_fallback(env):
    _, c, ids = env
    base, p, config, data = setup_plan(env)
    invalid = {"report_date": DAY, "start_date": END}
    endpoint = base + "/publication-data"
    assert c.get(endpoint, params=invalid).status_code == 422
    for route in ("/publications", "/publication-preview"):
        assert c.post(base + route, json={**data, **invalid}).status_code == 422
    for start, end, expected in ((DAY, DAY, DAY), ("2026-11-28", "2026-11-29", None)):
        dates = {"report_date": end, "start_date": start}
        row = c.get(endpoint, params={**dates, "share_id": data["shares"][0]}).json()["items"][0]
        assert row["actual_start"] == expected and row["issues"]
        assert row["metrics"]["unit_nav"]["display"] == "1.0100"
        assert row["metrics"]["since"]["raw"] is None and row["metrics"]["drawdown_since"]["raw"] is None
        assert len(row["chart_points"]) == int(expected is not None)
        preview = c.post(base + "/publication-preview", json={**data, **dates}).json()["publication"]
        assert preview["issues"] and preview["items"][0]["chart_points"] == row["chart_points"]
    config["profiles"][0]["start"] = DAY
    c.put(base + "/publication-plan", json={"revision": 1, "config": config})
    add_nav(c, ids["a"], p, "2026-12-04", "1.0201")
    row = c.get(endpoint, params={"report_date": "2026-12-04", "start_date": "2026-11-01"}).json()["items"][0]
    assert row["actual_start"] == DAY and row["metrics"]["since"]["display"] == "1.00%"


def test_overview_scoped_readers_and_unconfigured_shares(env):
    app, c, ids = env
    base, p, _, data = setup_plan(env)
    other = product(c, ids["a"], code="VISIBLE")
    add_nav(c, ids["a"], other, DAY, "1.0333")
    endpoint = base + "/publication-data"
    rows = c.get(endpoint, params={"report_date": DAY}).json()["items"]
    assert len(rows) == 2 and rows[0]["product_id"] == p["id"]
    assert rows[1]["metrics"]["unit_nav"]["display"] == "1.0333"
    assert rows[1]["metrics"]["since"]["raw"] is None and rows[1]["issues"]
    with app.state.factory.begin() as db:
        db.add(ProductGrant(user_id=ids["fund"], product_id=other["id"]))
    login(c, "fund")
    assert c.get(endpoint, params={"report_date": DAY}).json()["items"] == rows[1:]
    assert c.get(endpoint, params={"report_date": DAY, "share_id": data["shares"][0]}).status_code == 404
    login(c, "outsider")
    assert c.get(endpoint, params={"report_date": DAY}).status_code == 403


def test_same_effective_start_keeps_existing_review_decision(env):
    _, client, _ = env
    base, p, _, data = setup_plan(env)
    scope = {"share_id": data["shares"][0], "report_date": DAY}
    endpoint = f"/api/products/{p['id']}/report-metrics"
    metric = client.get(endpoint, params=scope).json()["metrics"]["since"]
    review = client.post(
        endpoint + "/since/review",
        json={
            **scope,
            "revision": metric["cell_revision"],
            "fingerprint": metric["fingerprint"],
            "decision": "rejected",
            "note": "核实收益依据",
        },
    )
    assert review.status_code == 200, review.text
    request = {**data, "start_date": "2026-11-19"}
    pub = client.post(base + "/publication-preview", json=request).json()["publication"]
    assert pub["items"][0]["actual_start"] == "2026-11-20"
    assert pub["items"][0]["metrics"]["since"]["raw"] is None
    assert any("已退回" in message for message in pub["issues"])


def test_interval_metric_review_scopes_and_evidence(env):
    _, c, ids = env
    base, p, _, data = setup_plan(env)
    add_nav(c, ids["a"], p, "2026-12-04", "1.0201")
    endpoint = f"/api/products/{p['id']}/report-metrics"
    standard = {"share_id": data["shares"][0], "report_date": "2026-12-04"}
    scope = {**standard, "start_date": START}
    same = {**standard, "start_date": DAY}

    def values(params):
        result = c.get(endpoint, params=params)
        assert result.status_code == 200, result.text
        return result.json()["metrics"]

    def preview():
        r = c.post(
            base + "/publication-preview", json={**data, "start_date": START, "report_date": "2026-12-04"}
        )
        return r.json()["publication"]["items"][0]["metrics"]

    before = values(standard)
    m = values(scope)["since"]
    assert m["display"] == "1.00%" and m["source"]["start"] == DAY
    assert list(map(float, m["levels"])) == [1.01, 1.0201]
    assert m["fingerprint"] == preview()["since"]["fingerprint"]
    assert m["fingerprint"] != before["since"]["fingerprint"]
    decision = {
        **scope,
        "decision": "verified",
        "note": "对照区间明细",
        "fingerprint": m["fingerprint"],
        "revision": 0,
    }
    assert c.post(endpoint + "/since/review", json={**decision, "start_date": None}).status_code == 409
    assert c.post(endpoint + "/since/review", json=decision).status_code == 200
    assert c.post(endpoint + "/since/review", json=decision).status_code == 409
    assert values(same)["since"]["review_status"] == preview()["since"]["review_status"] == "verified"
    overview = c.get(base + "/publication-data", params=scope).json()["items"][0]["metrics"]["since"]
    assert overview["review_status"] == "verified" and "review" not in overview
    assert values(standard)["since"] == before["since"]
    assert c.get(endpoint + "/since/history", params=standard).json()["total"] == 0
    assert c.get(endpoint + "/since/history", params=same).json()["total"] == 1
    reject = {**decision, "decision": "rejected", "revision": 1}
    assert c.post(endpoint + "/since/review", json=reject).status_code == 200
    assert preview()["since"]["raw"] is None and values(standard)["since"]["raw"] is not None
    assert (
        c.post(
            endpoint + "/unit_nav/review", json={**decision, "fingerprint": before["unit_nav"]["fingerprint"]}
        ).status_code
        == 200
    )
    assert values(standard)["unit_nav"]["review_status"] == "verified"
    assert c.get(endpoint, params={**scope, "start_date": END}).status_code == 422
    login(c, "otherops")
    assert c.post(endpoint + "/since/review", json=decision).status_code == 403
