import hashlib
import io
import json
import zipfile
from copy import deepcopy
from uuid import uuid4

import pytest
from sqlalchemy import select, func, text
from sqlalchemy.exc import DBAPIError
from app.models import Product, ProductGrant
from app.weekly_reports.models import WeeklyReportDraft, WeeklyReportTemplateVersion
from conftest import login, product
from test_weekly_report_center import add_nav


def layout():
    return {'version': 1, 'width': 1280, 'height': 1810, 'show_source_footer': False, 'nodes': [
        {'id': 'name', 'kind': 'metric', 'binding': 'product_name', 'show_label': False, 'x': 20, 'y': 30, 'width': 1000, 'height': 100},
        {'id': 'nav', 'kind': 'metric', 'binding': 'unit_nav', 'x': 20, 'y': 140, 'width': 500, 'height': 100},
        {'id': 'strategy', 'kind': 'metric', 'binding': 'strategy_text', 'x': 20, 'y': 250, 'width': 1000, 'height': 300},
    ]}


def test_templates_without_product_versioning_ownership_and_strict_schema(env):
    app, client, ids = env; login(client)
    url = f"/api/managers/{ids['a']}/weekly-report-templates"
    saved = client.post(url, json={'name': '共享版式', 'canvas': layout()})
    assert saved.status_code == 201, saved.text
    one = saved.json(); path = f"/api/weekly-report-templates/{one['id']}"
    assert client.get(url).json()['total'] == 1
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(WeeklyReportDraft)) == 0
    changed = deepcopy(layout()); changed['background'] = '#eeeeee'
    two = client.put(path, json={'revision': 1, 'name': '修订版式', 'canvas': changed})
    assert two.status_code == 200 and two.json()['revision'] == 2
    assert client.get(path, params={'revision': 1}).json()['canvas']['background'] == '#ffffff'
    assert client.put(path, json={'revision': 1, 'name': '过期', 'canvas': changed}).status_code == 409
    assert client.post(url, json={'name': '  ', 'canvas': layout()}).status_code == 422
    assert client.post(url, json={'name': '非法', 'canvas': layout(), 'metrics': {'unit_nav': '99'}}).status_code == 422
    with pytest.raises(DBAPIError):
        with app.state.factory.begin() as db:
            db.execute(text("UPDATE weekly_report_template_versions SET name='bad' WHERE template_id=:id"), {'id': one['id']})
    login(client, 'colleague')
    assert client.get(url).json()['total'] == 0
    assert client.get(path).status_code == 404
    assert client.put(path, json={'revision': 2, 'name': 'other', 'canvas': changed}).status_code == 404
    login(client, 'outsider')
    assert client.get(url).status_code == 403
    assert client.post(url, json={'name': 'other', 'canvas': layout()}).status_code == 403
    login(client, 'fund')
    assert client.post(url, json={'name': 'other', 'canvas': layout()}).status_code == 403


def test_product_late_binding_preview_idempotency_and_frozen_copy(env):
    app, client, ids = env; login(client)
    a = product(client, ids['a']); b = product(client, ids['a'], 'F002')
    add_nav(client, ids['a'], a, '2026-11-27', '1.0300')
    add_nav(client, ids['a'], b, '2026-11-27', '1.5000')
    with app.state.factory.begin() as db:
        db.get(Product, a['id']).strategy = '策略甲'
        db.get(Product, b['id']).strategy = '策略乙'
    prefix = f"/api/managers/{ids['a']}"
    template = client.post(prefix + '/weekly-report-templates', json={'name': '通用', 'canvas': layout()}).json()
    data = {'product_id': a['id'], 'share_id': a['shares'][0]['id'], 'report_date': '2026-11-27', 'canvas': template['canvas'], 'request_id': str(uuid4())}
    preview = client.post(prefix + '/weekly-report-preview', json=data)
    assert preview.status_code == 200
    assert preview.json()['strategy_text'] == '策略甲'
    assert client.get(prefix + '/weekly-reports').json()['total'] == 0
    first = client.post(prefix + '/weekly-reports', json=data)
    assert first.status_code == 201, first.text
    assert client.post(prefix + '/weekly-reports', json=data).json()['id'] == first.json()['id']
    assert client.get(prefix + '/weekly-reports').json()['total'] == 1
    assert client.post(prefix + '/weekly-reports', json={**data, 'report_date': '2026-11-26'}).status_code == 409
    second = client.post(prefix + '/weekly-reports', json={**data, 'product_id': b['id'], 'share_id': b['shares'][0]['id'], 'request_id': str(uuid4())}).json()
    assert second['snapshot']['strategy_text'] == '策略乙'
    assert second['snapshot']['metrics']['unit_nav']['display'] == '1.5000'
    assert first.json()['snapshot']['metrics']['unit_nav']['display'] == '1.0300'
    assert first.json()['content']['canvas'] == second['content']['canvas']
    changed = deepcopy(layout()); changed['nodes'] = []
    client.put(f"/api/weekly-report-templates/{template['id']}", json={'name': 'changed', 'canvas': changed, 'revision': 1})
    assert client.get(f"/api/weekly-reports/{first.json()['id']}").json()['content']['canvas'] == template['canvas']
    bad = {**data, 'share_id': b['shares'][0]['id'], 'request_id': str(uuid4())}
    assert client.post(prefix + '/weekly-reports', json=bad).status_code == 422
    assert client.get(prefix + '/weekly-reports').json()['total'] == 2
    login(client, 'outsider')
    assert client.post(prefix + '/weekly-report-preview', json=data).status_code == 403
    assert client.post(prefix + '/weekly-reports', json=data).status_code == 403


def test_bundle_rechecks_access_hashes_and_preserves_each_share(env, monkeypatch):
    app, client, ids = env; login(client)
    a = product(client, ids['a']); b = product(client, ids['a'], 'F002')
    def render(snapshot, directory):
        result = {'files': {}}
        for kind in ('png', 'jpg', 'pdf'):
            blob = json.dumps(snapshot).encode()
            (directory / f'report.{kind}').write_bytes(blob)
            result['files'][kind] = {'sha256': hashlib.sha256(blob).hexdigest()}
        return result
    monkeypatch.setattr('app.weekly_reports.routes.render_export', render)
    exported = []
    for p in (a, b):
        draft = client.post(f"/api/managers/{ids['a']}/weekly-reports", json={'product_id': p['id'], 'share_id': p['shares'][0]['id'], 'report_date': '2026-11-27', 'canvas': layout()}).json()
        exported.append(client.post(f"/api/weekly-reports/{draft['id']}/exports", json={'revision': 1}).json()['id'])
    body = {'export_ids': exported, 'kind': 'pdf'}
    bundle = client.post('/api/weekly-report-bundle', json=body)
    assert bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert len(archive.namelist()) == 2
        assert {json.loads(archive.read(n))['product']['code'] for n in archive.namelist()} == {'F001', 'F002'}
    with app.state.factory.begin() as db:
        db.add(ProductGrant(user_id=ids['fund'], product_id=a['id']))
    login(client, 'fund')
    assert client.post('/api/weekly-report-bundle', json=body).status_code == 403
    assert client.post('/api/weekly-report-bundle', json={'export_ids': exported[:1]}).status_code == 200
    login(client, 'colleague')
    assert client.post('/api/weekly-report-bundle', json=body).status_code == 403
    login(client)
    path = app.state.settings.storage / 'weekly-reports' / exported[0] / 'report.pdf'
    path.write_bytes(b'tampered')
    assert client.post('/api/weekly-report-bundle', json=body).status_code == 409
