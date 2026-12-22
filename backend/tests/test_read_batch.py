"""Regression coverage for SQL fan-out and unchanged source decisions."""
from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.models import Document, DocumentMaterial, ExceptionTask, MailItem, ParseJob
from app.position_imports import source_allowed
from app.read_batch import SourceReadBatch
from app.valuations import processing_allowed
from conftest import login


@contextmanager
def queries(engine):
    statements = []
    def record(_conn, _cursor, sql, _parameters, _context, _many):
        statements.append(sql)
    event.listen(engine, 'before_cursor_execute', record)
    try:
        yield statements
    finally:
        event.remove(engine, 'before_cursor_execute', record)


def document(db, manager, *, parent=None, metadata=None, self_cycle=False, product_id=None):
    key = uuid4().hex
    doc = Document(id=key, manager_id=manager, filename=key + '.xlsx', sha256=key * 2,
                   storage_key=key, size=1, media_type='application/octet-stream',
                   source='email_attachment', parent_id=parent, product_id=product_id,
                   metadata_json={'archive_document_id': key} if self_cycle else metadata or {})
    db.add(doc)
    db.flush()
    return doc


def mail(db, doc, **values):
    item = MailItem(manager_id=doc.manager_id, document_id=doc.id, title='来源邮件',
                    category='nav_valuation', handling_mode='receipt', **values)
    db.add(item)
    db.flush()
    return item


def test_candidate_queries_are_batched_across_parameter_chunks_and_refresh_decisions(env):
    app, client, ids = env
    login(client)
    with app.state.factory.begin() as db:
        root = document(db, ids['a'])
        mail(db, root)
        for _ in range(601):
            doc = document(db, ids['a'], parent=root.id)
            db.add(ParseJob(manager_id=ids['a'], document_id=doc.id, status='review', result={
                'errors': [{'candidate': {'product_code': 'BATCH', 'product_name': '批量测试', 'share_class': '总'}}]}))
        root_id = root.id
    path = f"/api/managers/{ids['a']}/product-candidates"
    with queries(app.state.engine) as sql:
        response = client.get(path)
    assert response.status_code == 200
    assert response.json()['items'][0]['source_count'] == 601
    assert len(sql) < 30  # Bounded batches, rather than one query per source.
    with app.state.factory.begin() as db:
        db.add(DocumentMaterial(manager_id=ids['a'], document_id=root_id,
                                category='other', organization_source='manual'))
    # A later request must see an ancestor's new stop decision, not a global cache.
    assert client.get(path).json()['items'] == []


def test_task_queries_are_batched_without_dropping_unresolved_rows(env):
    app, client, ids = env
    login(client)
    with app.state.factory.begin() as db:
        root = document(db, ids['a'])
        source = mail(db, root)
        source_id = source.id
        for i in range(601):
            doc = document(db, ids['a'], parent=root.id)
            db.add(ExceptionTask(manager_id=ids['a'], kind='parse', dedup_key=f'batch:{i}',
                                 assignee_id=ids['ops'], payload={'document_id': doc.id}))
    with queries(app.state.engine) as sql:
        response = client.get(f"/api/managers/{ids['a']}/tasks")
    assert response.status_code == 200
    assert len(response.json()) == 601
    assert {item['mail_item_id'] for item in response.json()} == {source_id}
    assert all(item['assignee_name'] == 'ops' and item['candidates'] == [] for item in response.json())
    assert len(sql) < 25
    assert not any('nav_records' in statement for statement in sql)


@pytest.mark.parametrize('stop', ['none', 'mail', 'material', 'skip', 'archive_material', 'cycle', 'position_material'])
def test_batched_source_checks_match_live_checks_through_ancestors(env, stop):
    app, _, ids = env
    with app.state.factory.begin() as db:
        root = document(db, ids['a'])
        source = mail(db, root)
        package = document(db, ids['a'])
        child = document(db, ids['a'], parent=root.id, metadata={'archive_document_id': package.id},
                         self_cycle=stop == 'cycle')
        if stop == 'mail':
            source.classification_source = 'manual'
            source.handling_mode = 'archive'
        elif stop in {'material', 'archive_material', 'position_material'}:
            db.add(DocumentMaterial(manager_id=ids['a'],
                document_id=package.id if stop == 'archive_material' else root.id,
                category='subscription_redemption' if stop == 'position_material' else 'other',
                organization_source='manual'))
        elif stop == 'skip':
            db.add(ParseJob(manager_id=ids['a'], document_id=root.id, status='skipped',
                            result={'mail_disposition': 'notification'}))
        db.flush()
        sources = SourceReadBatch(db, [child])
        with queries(app.state.engine) as sql:
            batched_nav = processing_allowed(db, child, check_resume=False, sources=sources)
            batched_position = source_allowed(db, child, sources=sources)
        assert sql == []
        assert batched_nav == processing_allowed(db, child, check_resume=False)
        assert batched_position == source_allowed(db, child)
        assert batched_nav == (stop in {'none', 'cycle'})
        assert batched_position == (stop in {'none', 'skip', 'cycle', 'position_material'})
