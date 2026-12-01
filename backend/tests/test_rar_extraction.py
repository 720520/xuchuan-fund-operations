"""Real RAR3/RAR5 decoding; all fixtures are synthetic public test files."""
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import archive_extraction as extraction
from app.models import ArchiveExtractionJob, Document, ExceptionTask, ParseJob
from conftest import login
from test_archive_extraction import package, run, details, zipped

FIXTURES = Path(__file__).parent / 'fixtures/rar'


@pytest.mark.parametrize('name', ['rar3-solid.rar', 'rar5-solid.rar', 'rar3-subdirs.rar', 'rar5-subdirs.rar'])
def test_real_rar_generations_paths_and_content_reuse(env, name):
    app, client, ids = env
    login(client)
    raw = (FIXTURES / name).read_bytes()
    job, root, mail = package(env, raw, filename=name)
    run(env)
    result = details(env, job)
    assert result['status'] == 'succeeded', result
    assert result['success_count'] > 0
    with app.state.factory() as db:
        original = db.get(ArchiveExtractionJob, job)
        children = {r['document_id'] for r in original.results.values() if r['status'] == 'succeeded'}
        assert all(db.get(Document, i).metadata_json['archive_document_id'] == root for i in children)
    second, _, _ = package(env, raw, filename='同内容补发.rar')
    run(env)
    with app.state.factory() as db:
        repeated = db.get(ArchiveExtractionJob, second)
        assert {r['document_id'] for r in repeated.results.values() if r['status'] == 'succeeded'} == children
    assert client.get(f'/api/documents/{root}/download').content == raw
    assert run(env) == 0


@pytest.mark.parametrize('name', ['rar5-hpsw.rar', 'rar5-psw.rar'])
def test_password_retry_resolves_same_issue_and_erases_password(env, name):
    app, client, ids = env
    login(client)
    job, _, _ = package(env, (FIXTURES/name).read_bytes(), filename=name, direct=True)
    run(env)
    first = details(env, job)
    assert first['status'] == 'needs_review' and '密码' in first['error']
    for password in ['wrong', 'password']:
        current = details(env, job)
        response = client.post(f'/api/archive-extractions/{job}/retry', json={
            'revision': current['revision'], 'password': password})
        assert response.status_code == 200
        run(env)
        assert details(env, job)['status'] == ('succeeded' if password == 'password' else 'needs_review')
    with app.state.factory() as db:
        assert db.get(ArchiveExtractionJob, job).password_ciphertext is None
        issues = list(db.scalars(select(ExceptionTask)))
        assert len(issues) == 1 and issues[0].status == 'resolved'


def test_zip_disguised_as_rar_empty_members_and_parse_dedup(env):
    app, client, _ = env
    login(client)
    raw = zipped([('净值表.csv', b'code,nav\nTEST,1'), ('空明细.txt', b'')])
    job, _, _ = package(env, raw, filename='托管日包.rar')
    run(env)
    result = details(env, job)
    assert result['status'] == 'succeeded' and result['empty_count'] == 1
    assert result['success_count'] == 1 and not result['failures']
    # A different package with the same inner bytes must not queue another parser.
    other, _, _ = package(env, zipped([('净值表.csv', b'code,nav\nTEST,1')]), filename='另一日包.rar')
    run(env)
    assert details(env, other)['status'] == 'succeeded'
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(ParseJob).join(Document).where(Document.filename == '净值表.csv')) == 1
    empty, _, _ = package(env, zipped([('空明细.txt', b'')]), filename='全空.rar', direct=True)
    run(env)
    assert details(env, empty)['status'] == 'needs_review'


def test_real_rar_limits_stop_before_unbounded_extraction(env, monkeypatch):
    _, client, _ = env
    login(client)
    raw = (FIXTURES/'rar5-solid.rar').read_bytes()
    with monkeypatch.context() as m:
        m.setattr(extraction, 'MAX_TOTAL', 1)
        limited, _, _ = package(env, raw, filename='大小限制.rar', direct=True)
        run(env)
        assert details(env, limited)['status'] == 'needs_review'
        assert details(env, limited)['success_count'] == 0
    with monkeypatch.context() as m:
        m.setattr(extraction, 'MAX_ENTRIES', 1)
        limited, _, _ = package(env, raw, filename='数量限制.rar', direct=True)
        run(env)
        assert details(env, limited)['status'] == 'needs_review'
        assert details(env, limited)['success_count'] == 0
    with monkeypatch.context() as m:
        m.setattr(extraction, 'MAX_DEPTH', 0)
        nested, _, _ = package(env, zipped([('nested.rar', raw)]), direct=True)
        run(env)
        assert details(env, nested)['status'] == 'needs_review'
        assert details(env, nested)['success_count'] == 0


def test_bad_rar_and_unsafe_paths_do_not_prevent_next_package(env):
    _, client, _ = env
    login(client)
    bad, _, _ = package(env, b'Rar!\x1a\x07\x01\0bad', filename='损坏.rar', direct=True)
    unsafe, _, _ = package(env, zipped([('../escape.txt', b'bad'), ('valid.txt', b'ok')]), filename='路径.rar', direct=True)
    good, _, _ = package(env, (FIXTURES/'rar3-solid.rar').read_bytes(), filename='正常.rar', direct=True)
    run(env)
    assert details(env, bad)['status'] == 'needs_review'
    assert details(env, unsafe)['status'] == 'needs_review'
    assert details(env, unsafe)['success_count'] == 1
    assert details(env, good)['status'] == 'succeeded'


def test_total_budget_counts_nested_members_and_retains_completed_files(env, monkeypatch):
    _, client, _ = env
    login(client)
    with monkeypatch.context() as m:
        m.setattr(extraction, 'MAX_TOTAL', 5)
        job, _, _ = package(env, zipped([('one.txt', b'abc'), ('two.txt', b'def')]), filename='累计限制.rar', direct=True)
        run(env)
        result = details(env, job)
        assert result['status'] == 'needs_review' and result['success_count'] == 1
        assert '累计' in result['error']
    nested = zipped([('nested.rar', (FIXTURES/'rar5-solid.rar').read_bytes())])
    with monkeypatch.context() as m:
        m.setattr(extraction, 'MAX_ENTRIES', 2)
        job, _, _ = package(env, nested, direct=True)
        run(env)
        result = details(env, job)
        assert result['status'] == 'needs_review' and result['success_count'] == 1
        assert '总数' in result['error']
    with monkeypatch.context() as m:
        m.setattr(extraction, 'MAX_MEMBER', 2)
        job, _, _ = package(env, zipped([('large.txt', b'abc')]), filename='单文件限制.rar', direct=True)
        run(env)
        result = details(env, job)
        assert result['status'] == 'needs_review' and result['success_count'] == 0
