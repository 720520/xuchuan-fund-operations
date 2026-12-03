"""Candidate provenance must follow each observation, including consolidated sources."""
from sqlalchemy import select

from app.models import ExceptionTask, NavRecord, NavSource
from app.nav_evidence import candidate_evidence
from app.read_batch import TaskReadBatch
from conftest import login, product
from test_read_batch import document, mail, queries


def test_task_candidates_keep_their_own_mail_and_all_field_sources(env):
    app, client, ids = env
    login(client)
    p = product(client, ids['a'])
    with app.state.factory.begin() as db:
        root = document(db, ids['a'])
        original_mail = mail(db, root)
        original_mail.title = '【基金净值】测试产品'
        old_doc = document(db, ids['a'], parent=root.id)
        update_root = document(db, ids['a'])
        update_mail = mail(db, update_root)
        update_mail.title = '【基金净值（有更新）】测试产品'
        update_mail.sender = 'custodian@example.invalid'
        # Nested attachments still resolve the correct ancestor mail.
        nested = document(db, ids['a'], parent=update_root.id)
        new_doc = document(db, ids['a'], parent=nested.id)
        partial_doc = document(db, ids['a'], parent=update_root.id)
        records = []
        for doc, value in [(old_doc, '0.5837'), (new_doc, '0.5838')]:
            record = NavRecord(manager_id=ids['a'], product_id=p['id'], share_id=p['shares'][0]['id'],
                               valuation_date='2026-11-26', unit_nav=value, source='email',
                               document_id=doc.id, row_key='净值表:2')
            db.add(record); db.flush(); records.append(record)
        db.add(NavSource(manager_id=ids['a'], share_id=records[1].share_id,
                         valuation_date=records[1].valuation_date, record_id=records[1].id,
                         document_id=partial_doc.id, row_key='汇总:3', values={'unit_nav': '0.5838'}))
        issue = ExceptionTask(manager_id=ids['a'], product_id=p['id'], share_id=records[0].share_id,
                              kind='conflict', dedup_key='provenance', valuation_date='2026-11-26',
                              payload={'record_ids': [r.id for r in records]})
        db.add(issue); db.flush()
        old_id, new_id, update_mail_id = records[0].id, records[1].id, update_mail.id
        old_doc_id, new_doc_id, partial_doc_id = old_doc.id, new_doc.id, partial_doc.id
        # Individual and batched serializers must preserve identical provenance.
        expected = candidate_evidence(db, records[1])
        assert candidate_evidence(db, records[1], TaskReadBatch(db, [issue])) == expected
    response = client.get(f"/api/managers/{ids['a']}/tasks")
    assert response.status_code == 200
    candidates = {r['id']: r for r in response.json()[0]['candidates']}
    assert candidates[old_id]['evidence'][0]['document_id'] == old_doc_id
    assert candidates[old_id]['evidence'][0]['mail_title'] == '【基金净值】测试产品'
    new = candidates[new_id]
    assert new['share_name'] == 'A'
    assert {e['document_id'] for e in new['evidence']} == {new_doc_id, partial_doc_id}
    assert {e['mail_item_id'] for e in new['evidence']} == {update_mail_id}
    assert all(e['mail_title'] == '【基金净值（有更新）】测试产品' for e in new['evidence'])
    assert all(e['sender'] == 'custodian@example.invalid' for e in new['evidence'])
    login(client, 'outsider')
    assert client.get(f"/api/managers/{ids['a']}/tasks").status_code == 403


def test_candidate_batch_has_bounded_queries_and_manual_record_has_no_fake_source(env):
    app, client, ids = env
    login(client); p = product(client, ids['a'])
    with app.state.factory.begin() as db:
        root = document(db, ids['a']); mail(db, root)
        for i in range(30):
            doc = document(db, ids['a'], parent=root.id)
            record = NavRecord(manager_id=ids['a'], product_id=p['id'], share_id=p['shares'][0]['id'],
                               valuation_date='2026-11-26', unit_nav='1', source='email', document_id=doc.id)
            db.add(record); db.flush()
            db.add(ExceptionTask(manager_id=ids['a'], product_id=p['id'], kind='validation',
                                 dedup_key=f'evidence:{i}', payload={'record_ids': [record.id]}))
        manual = NavRecord(manager_id=ids['a'], product_id=p['id'], share_id=p['shares'][0]['id'],
                           valuation_date='2026-11-25', unit_nav='1', source='manual')
        db.add(manual); db.flush()
        assert candidate_evidence(db, manual) == {'share_name': 'A', 'evidence': []}
    with queries(app.state.engine) as sql:
        response = client.get(f"/api/managers/{ids['a']}/tasks")
    assert response.status_code == 200
    assert len(response.json()) == 30
    assert len(sql) < 25
