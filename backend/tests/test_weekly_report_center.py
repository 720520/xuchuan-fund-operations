import hashlib
import json
from copy import deepcopy

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models import ProductGrant, EffectiveNav, NavRecord
from app.weekly_reports.models import WeeklyReportVersion
from conftest import login, product, nav_data


def create(client, manager, p, **changes):
    response = client.post(f"/api/managers/{manager}/weekly-reports", json={
        "product_id": p["id"], "share_id": p["shares"][0]["id"], "report_date": "2026-11-27", **changes,
    })
    assert response.status_code == 201, response.text
    return response.json()


def add_nav(client, manager, p, day, value):
    result = client.post(f"/api/managers/{manager}/nav", json={**nav_data(p, value=value, day=day), "accumulated_nav": value})
    assert result.status_code == 201, result.text
    return result.json()


def test_freezes_sources_keeps_versions_and_rejects_metric_edits(env):
    app, client, ids = env; login(client)
    p = product(client, ids["a"])
    add_nav(client, ids["a"], p, "2026-11-20", "1.0000")
    add_nav(client, ids["a"], p, "2026-11-27", "1.0100")
    draft = create(client, ids["a"], p); path = f"/api/weekly-reports/{draft['id']}"
    assert draft["snapshot"]["metrics"]["unit_nav"]["display"] == "1.0100"
    assert draft["snapshot"]["metrics"]["week"]["raw"] is None
    content = {**draft["content"], "title": "在线修改标题", "strategy_text": "第一段\n第二段"}
    response = client.put(path, json={"revision": 1, "content": content})
    assert response.status_code == 200, response.text
    assert response.json()["revision"] == 2
    assert response.json()["snapshot"]["metrics"] == draft["snapshot"]["metrics"]
    assert client.get(path, params={"revision": 1}).json()["content"]["title"] != content["title"]
    assert client.put(path, json={"revision": 1, "content": content}).status_code == 409
    assert client.put(path, json={"revision": 2, "content": {**content, "metrics": {"week": 999}}}).status_code == 422
    assert client.put(path, json={"revision": 2, "content": {**content, "hidden_sections": ["information"]}}).status_code == 422
    with app.state.factory.begin() as db:
        db.execute(text("UPDATE effective_nav SET reversal=true, revision=revision+1 WHERE share_id=:share AND valuation_date='2026-11-27'"), {"share": p["shares"][0]["id"]})
    assert client.get(path).json()["source_changed"] is True
    refreshed = client.post(path + "/refresh", json={"revision": 2})
    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["revision"] == 3 and body["content"]["title"] == "在线修改标题"
    assert body["snapshot"]["nav_date"] == "2026-11-20"
    assert body["snapshot"]["chart_points"][-1]["value"] is None
    assert client.get(path, params={"revision": 1}).json()["snapshot"]["nav_date"] == "2026-11-27"
    with pytest.raises(DBAPIError):
        with app.state.factory.begin() as db:
            db.execute(text("DELETE FROM weekly_report_versions WHERE draft_id=:id"), {"id": draft["id"]})


def test_empty_missing_dates_and_share_mismatch_do_not_fabricate_data(env):
    _, client, ids = env; login(client)
    p = product(client, ids["a"]); other = product(client, ids["a"], "F002")
    draft = create(client, ids["a"], p)
    assert draft["snapshot"]["nav_date"] is None
    assert draft["snapshot"]["chart_points"] == []
    assert draft["snapshot"]["metrics"]["unit_nav"]["raw"] is None
    response = client.post(f"/api/managers/{ids['a']}/weekly-reports", json={"product_id": p["id"], "share_id": other["shares"][0]["id"], "report_date": "2026-11-27"})
    assert response.status_code == 422
    add_nav(client, ids["a"], p, "2026-11-20", "1.02")
    add_nav(client, ids["a"], p, "2026-11-30", "1.03")
    report = create(client, ids["a"], p)
    assert report["snapshot"]["nav_date"] == "2026-11-20"
    assert len(report["snapshot"]["sources"]) == 1


def test_permissions_listing_export_and_download_rechecked(env, monkeypatch):
    app, client, ids = env; login(client)
    p = product(client, ids["a"]); hidden = product(client, ids["a"], "F002")
    visible = create(client, ids["a"], p); denied = create(client, ids["a"], hidden)
    def render(snapshot, directory):
        result = {"files": {}}
        for kind in ["pdf", "png", "jpg"]:
            data = json.dumps(snapshot).encode()
            (directory / f"report.{kind}").write_bytes(data)
            result["files"][kind] = {"sha256": hashlib.sha256(data).hexdigest()}
        return result
    monkeypatch.setattr("app.weekly_reports.routes.render_export", render)
    with app.state.factory.begin() as db:
        db.add(ProductGrant(user_id=ids["fund"], product_id=p["id"]))
    endpoint = f"/api/weekly-reports/{visible['id']}"
    exported = client.post(endpoint + "/exports", json={"revision": 1})
    assert exported.status_code == 201, exported.text
    url = "/api" + exported.json()["files"]["pdf"]
    login(client, "fund")
    listed = client.get(f"/api/managers/{ids['a']}/weekly-reports").json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == visible["id"]
    assert client.get(f"/api/weekly-reports/{denied['id']}").status_code == 403
    assert client.put(endpoint, json={"revision": 1, "content": visible["content"]}).status_code == 403
    assert client.get(url).status_code == 200
    login(client, "colleague")
    assert client.post(endpoint + "/exports", json={"revision": 1}).status_code == 403
    assert client.get(url).status_code == 403
    login(client, "outsider")
    assert client.get(endpoint).status_code == 403
    assert client.get(url).status_code == 403
    assert client.get(endpoint + "/versions").status_code == 403
    login(client)
    file = app.state.settings.storage / "weekly-reports" / exported.json()["id"] / "report.pdf"
    file.write_bytes(b"changed")
    assert client.get(url).status_code == 409


def test_failed_export_keeps_draft_and_does_not_publish(env, monkeypatch):
    from fastapi import HTTPException
    app, client, ids = env; login(client)
    p = product(client, ids["a"]); draft = create(client, ids["a"], p)
    def fail(snapshot, directory):
        (directory / "partial.pdf").write_bytes(b"partial")
        raise HTTPException(503, "导出失败")
    monkeypatch.setattr("app.weekly_reports.routes.render_export", fail)
    response = client.post(f"/api/weekly-reports/{draft['id']}/exports", json={"revision": 1})
    assert response.status_code == 503
    assert not list((app.state.settings.storage / "weekly-reports").iterdir())
    assert client.get(f"/api/weekly-reports/{draft['id']}").json()["revision"] == 1


@pytest.mark.parametrize('show_label,show_footer', [(None, None), (True, True), (False, False)])
def test_canvas_roundtrip_sources_history_and_invalid_payloads(env, show_label, show_footer):
    app, client, ids = env; login(client)
    p = product(client, ids['a']); add_nav(client, ids['a'], p, '2026-11-27', '1.0300')
    draft = create(client, ids['a'], p); path = f"/api/weekly-reports/{draft['id']}"
    png = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j9xoAAAAASUVORK5CYII='
    canvas = {'version': 1, 'width': 1280, 'height': 1810, 'nodes': [
        {'id': 'title', 'kind': 'text', 'x': 30, 'y': 40, 'width': 900, 'height': 100, 'text': '<script>纯文本</script>', 'font_size': 42},
        {'id': 'metric', 'kind': 'metric', 'x': 30, 'y': 180, 'width': 300, 'height': 120, 'binding': 'unit_nav'},
        {'id': 'logo', 'kind': 'image', 'x': 1000, 'y': 30, 'width': 200, 'height': 100, 'src': png},
        {'id': 'chart', 'kind': 'chart', 'x': 40, 'y': 350, 'width': 1000, 'height': 450},
    ]}
    if show_label is not None:
        canvas['nodes'][1]['show_label'] = show_label
    if show_footer is not None:
        canvas['show_source_footer'] = show_footer
    if show_footer is False:
        canvas['nodes'][1].update(y=1750, height=60)
    content = {**draft['content'], 'layout_mode': 'canvas', 'canvas': canvas}
    result = client.put(path, json={'revision': 1, 'content': content})
    assert result.status_code == 200, result.text
    saved = result.json()
    assert saved['content']['canvas']['nodes'][1]['show_label'] is (show_label is not False)
    assert saved['content']['canvas']['show_source_footer'] is (show_footer is not False)
    assert saved['content']['canvas']['nodes'][2]['src'] == png
    assert saved['snapshot']['editorial']['canvas'] == saved['content']['canvas']
    assert saved['snapshot']['metrics']['unit_nav']['display'] == '1.0300'
    assert client.get(path, params={'revision': 1}).json()['content'].get('canvas') is None
    assert client.get(path).json()['content']['canvas'] == saved['content']['canvas']
    if show_footer is False:
        invalid = deepcopy(content); invalid['canvas']['show_source_footer'] = True
        assert client.put(path, json={'revision': 2, 'content': invalid}).status_code == 422
        invalid = deepcopy(content); invalid['canvas']['nodes'][1]['y'] = 1751
        assert client.put(path, json={'revision': 2, 'content': invalid}).status_code == 422
    for patch in [
        {'x': 1200}, {'y': 1800}, {'width': -1}, {'id': 'metric'},
        {'font_size': 500}, {'color': 'url(https://example.com)'},
        {'binding': 'raw_financial_override'}, {'src': 'https://example.com/a.png'},
    ]:
        invalid = deepcopy(content); invalid['canvas']['nodes'][0].update(patch)
        assert client.put(path, json={'revision': 2, 'content': invalid}).status_code == 422
    for src in ['data:image/svg+xml;base64,PHN2Zy8+', 'data:image/png;base64,AAAA']:
        invalid = deepcopy(content); invalid['canvas']['nodes'][2]['src'] = src
        assert client.put(path, json={'revision': 2, 'content': invalid}).status_code == 422
    invalid = deepcopy(content); invalid['canvas']['nodes'][3]['width'] = 100
    assert client.put(path, json={'revision': 2, 'content': invalid}).status_code == 422
    add_nav(client, ids['a'], p, '2026-11-26', '1.0100')
    refreshed = client.post(path + '/refresh', json={'revision': 2}).json()
    assert refreshed['content']['canvas'] == saved['content']['canvas']
    assert refreshed['snapshot']['editorial']['canvas'] == saved['content']['canvas']


def test_canvas_overflow_export_has_actionable_error(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.weekly_reports.routes import render_export
    monkeypatch.setattr('app.weekly_reports.routes.subprocess.run', lambda *a, **k: SimpleNamespace(returncode=1, stderr='Error: CANVAS_CONTENT_OVERFLOW'))
    with pytest.raises(HTTPException) as exc:
        render_export({}, tmp_path)
    assert exc.value.status_code == 422
    assert '缩小字号' in exc.value.detail
