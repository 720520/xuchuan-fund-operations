import io
import stat
import subprocess
import tarfile
import zipfile
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import archive_extraction as extraction
from app.mail_sync import ingest_message
from app.models import (ArchiveExtractionJob, AuditEvent, Document, DocumentMaterial,
                        ExceptionTask, InvestorPositionSnapshot, InvestorShareEvent,
                        Mailbox, MailItem, Membership)
from app.services import archive
from conftest import ORIGIN, login, product


def zipped(entries, compression=zipfile.ZIP_STORED):
    target = io.BytesIO()
    with zipfile.ZipFile(target, 'w', compression=compression) as z:
        for name, content in entries:
            z.writestr(name, content)
    return target.getvalue()


def package(env, raw, filename='补发资料.zip', direct=False):
    app, _, ids = env
    with app.state.factory.begin() as db:
        if direct:
            doc = archive(db, app.state.settings, ids['a'], filename, raw, 'upload')
            mail_id = None
        else:
            box = Mailbox(manager_id=ids['a'], label='测试', env_prefix='TEST_'+uuid4().hex, enabled=False, since='2026-01-01')
            db.add(box); db.flush()
            message = EmailMessage()
            message['Subject'] = '交易确认函补发'
            message['From'] = 'test@custodian.invalid'
            message.set_content('测试用附件，不连接真实邮箱')
            message.add_attachment(raw, maintype='application', subtype='octet-stream', filename=filename)
            message.add_attachment(b'%PDF-1.4 direct', maintype='application', subtype='pdf', filename='单独交易确认函.pdf')
            root = ingest_message(db, app.state.settings, box, '1', '1', message.as_bytes())
            mail_id = db.scalar(select(MailItem.id).where(MailItem.document_id==root))
            doc = db.scalar(select(Document).where(Document.parent_id==root, Document.filename==filename))
        job = db.scalar(select(ArchiveExtractionJob).where(ArchiveExtractionJob.document_id==doc.id))
        return job.id, doc.id, mail_id


def run(env):
    return extraction.run_extractions(env[0].state.factory, env[0].state.settings)


def details(env, job_id):
    response = env[1].get('/api/archive-extractions/'+job_id)
    assert response.status_code==200, response.text
    return response.json()


def test_mail_expands_to_files_keeps_sources_and_restarts_idempotently(env):
    app, client, ids = env; login(client)
    product(client, ids['a'], 'TEST123')
    raw = zipped([('目录/TEST123_交易确认函.pdf', b'%PDF-1.4 unique'),
                  ('复制确认函.pdf', b'%PDF-1.4 unique'),
                  ('内部.zip', zipped([('说明.txt', b'nested content')]))])
    job, original, mail = package(env, raw)
    before = client.get('/api/mail-items/'+mail).json()
    assert before['extractions'][0]['status']=='queued'
    assert [d['filename'] for d in before['attachments']]==['单独交易确认函.pdf']
    assert run(env)==1
    result = details(env, job)
    assert result['status']=='succeeded' and result['success_count']==2
    after = client.get('/api/mail-items/'+mail).json()
    assert len(after['attachments'])==3  # Same bytes within a package reuse a document.
    assert all(not extraction.is_package(d['filename']) for d in after['attachments'])
    assert after['extractions'][0]['document_id']==original
    assert client.get('/api/documents/'+original+'/download').content==raw
    listing=client.get(f"/api/managers/{ids['a']}/documents?paginated=true&file_kind=files").json()
    assert len(listing['items'])==3
    organized=next(x for x in listing['items'] if x['filename']=='TEST123_交易确认函.pdf')
    assert organized['category']=='subscription_redemption' and len(organized['product_ids'])==1
    assert not client.get(f"/api/managers/{ids['a']}/tasks").json()
    assert run(env)==0
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(InvestorPositionSnapshot))==0
        assert db.scalar(select(func.count()).select_from(InvestorShareEvent))==0
        assert db.scalar(select(func.count()).select_from(Document))==5


def test_partial_failure_then_password_retry_only_adds_unresolved_member(env,tmp_path):
    app, client, ids=env;login(client)
    # Real ZipCrypto package, produced locally from synthetic test strings only.
    (tmp_path/'protected.txt').write_text('synthetic private file')
    subprocess.run(['zip','-q','-P','test-password',str(tmp_path/'locked.zip'),'protected.txt'],cwd=tmp_path,check=True)
    with zipfile.ZipFile(tmp_path/'locked.zip','a') as z: z.writestr('ready.txt',b'already ready')
    job, original, _=package(env,(tmp_path/'locked.zip').read_bytes(),direct=True)
    run(env)
    first=details(env,job)
    assert first['status']=='needs_review' and first['success_count']==1 and '密码' in first['error']
    tasks=client.get(f"/api/managers/{ids['a']}/tasks").json()
    issue=next(t for t in tasks if t['kind']=='archive_extraction')
    assert client.post(f"/api/tasks/{issue['id']}/mail-disposition",json={'revision':issue['revision'],'disposition':'notification','reason':'skip'}).status_code==422
    retry=client.post(f'/api/archive-extractions/{job}/retry',json={'revision':first['revision'],'password':'test-password'})
    assert retry.status_code==200,retry.text
    assert 'test-password' not in retry.text
    assert client.post(f'/api/archive-extractions/{job}/retry',json={'revision':first['revision']}).status_code==409
    with app.state.factory() as db:
        current=db.get(ArchiveExtractionJob,job)
        assert current.password_ciphertext and 'test-password' not in current.password_ciphertext
        child_ids=set(db.scalars(select(Document.id).where(Document.parent_id==original)))
    run(env)
    final=details(env,job)
    assert final['status']=='succeeded' and final['success_count']==2
    with app.state.factory() as db:
        assert len(set(db.scalars(select(Document.id).where(Document.parent_id==original)))-child_ids)==1
        assert db.get(ArchiveExtractionJob,job).password_ciphertext is None
        assert db.get(ExceptionTask,issue['id']).status=='resolved'
        assert db.scalar(select(func.count()).select_from(ExceptionTask))==1


def test_invalid_paths_symlinks_and_ratio_produce_one_actionable_issue(env):
    app,client,ids=env;login(client)
    link=zipfile.ZipInfo('link');link.create_system=3;link.external_attr=(stat.S_IFLNK|0o777)<<16
    raw=zipped([('../escape.txt',b'no'),('/absolute.txt',b'no'),(link,b'/etc/passwd'),
                ('large.txt',b'x'*600000),('ok.txt',b'ok')],zipfile.ZIP_DEFLATED)
    job,original,_=package(env,raw,direct=True)
    run(env);first=details(env,job)
    assert first['status']=='needs_review' and first['success_count']==1 and len(first['failures'])==4
    for _ in range(2):
        assert client.post(f'/api/archive-extractions/{job}/retry',json={'revision':details(env,job)['revision']}).status_code==200
        run(env)
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(ExceptionTask))==1
        assert db.scalar(select(func.count()).select_from(Document).where(Document.parent_id==original))==1


def test_corrupt_unsupported_and_unknown_material_dont_block_valid_packages(env):
    app,client,ids=env;login(client)
    a=package(env,b'broken',direct=True)[0]
    b=package(env,b'unsupported',filename='资料.7z',direct=True)[0]
    c=package(env,zipped([('未知资料.txt',b'ordinary material')]),direct=True)[0]
    run(env)
    assert details(env,a)['status']==details(env,b)['status']=='needs_review'
    assert details(env,c)['status']=='succeeded'
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(ExceptionTask))==2
        assert db.scalar(select(DocumentMaterial).where(DocumentMaterial.title=='未知资料.txt')).status=='pending'


def test_technical_failure_rolls_back_one_package_preserves_other_files(env,monkeypatch):
    import app.services as services
    app,client,ids=env;login(client)
    first=package(env,zipped([('good.txt',b'good')]),direct=True)[0]
    bad,original,_=package(env,zipped([('wouldrollback.txt',b'first'),('fault.txt',b'second')]),direct=True)
    saved=services.archive
    def fail(db, settings, manager, name, *args, **kwargs):
        if name=='fault.txt': raise OSError('injected storage failure')
        return saved(db,settings,manager,name,*args,**kwargs)
    with monkeypatch.context() as m:
        m.setattr(services,'archive',fail)
        run(env)
    assert details(env,first)['status']=='succeeded'
    assert details(env,bad)['status']=='needs_review'
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Document).where(Document.parent_id==original))==0
    value=details(env,bad)
    assert client.post(f'/api/archive-extractions/{bad}/retry',json={'revision':value['revision']}).status_code==200
    run(env)
    assert details(env,bad)['success_count']==2


def test_permissions_hide_package_tasks_and_sources(env):
    app,client,ids=env;login(client)
    job,original,mail=package(env,zipped([('ok.txt',b'ok'),('../bad',b'bad')]))
    run(env)
    revision=details(env,job)['revision']
    for account in ('otherops','outsider'):
        login(client,account)
        assert client.get('/api/archive-extractions/'+job).status_code==403
        assert client.post('/api/archive-extractions/'+job+'/retry',json={'revision':revision}).status_code==403
    with app.state.factory.begin() as db:
        member=db.scalar(select(Membership).where(Membership.user_id==ids['fund'],Membership.manager_id==ids['a']))
        member.roles=['manager_head']
    login(client,'fund')
    assert client.get('/api/documents/'+original+'/download').status_code==403
    assert client.get('/api/mail-items/'+mail).status_code==403
    assert not client.get(f"/api/managers/{ids['a']}/tasks").json()
    assert client.get(f"/api/managers/{ids['a']}/mail-items?paginated=true").json()['total']==0
    assert client.get(f"/api/managers/{ids['a']}/documents?paginated=true&file_kind=files").json()['total']==0


def test_postgres_workers_and_two_retry_requests_are_idempotent(env):
    app,client,ids=env;login(client)
    assert app.state.engine.dialect.name=='postgresql', 'Concurrency acceptance requires isolated PostgreSQL'
    job,original,_=package(env,b'broken',direct=True)
    run(env);revision=details(env,job)['revision'];barrier=Barrier(2)
    def retry(account):
        with TestClient(app,headers={'origin':ORIGIN}) as c:
            login(c,account);barrier.wait(timeout=10)
            return c.post('/api/archive-extractions/'+job+'/retry',json={'revision':revision}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(retry,['ops','colleague']))==[200,409]
    good,original,_=package(env,zipped([('one.txt',b'one')]),direct=True)
    barrier=Barrier(2)
    def work(_):
        with app.state.factory.begin() as db:
            barrier.wait(timeout=10)
            return extraction.process_extraction(db,app.state.settings,good)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(work,[1,2]))==[False,True]
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Document).where(Document.parent_id==original))==1


def test_tar_and_nested_limits_and_late_discovery(env,monkeypatch):
    app,client,ids=env;login(client)
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode='w:gz') as t:
        member=tarfile.TarInfo('dir/notice.txt');member.size=3;t.addfile(member,io.BytesIO(b'abc'))
    job,_,_=package(env,buf.getvalue(),filename='资料.tar.gz',direct=True)
    run(env);assert details(env,job)['status']=='succeeded'
    raw=zipped([('a.txt',b'hello')])
    for i in range(5): raw=zipped([('nested.zip',raw)])
    deep,_,_=package(env,raw,direct=True)
    run(env);assert details(env,deep)['status']=='needs_review'
    late,_,_=package(env,zipped([('late.txt',b'late')]),direct=True)
    run(env);assert details(env,late)['status']=='succeeded'


def test_more_than_fifty_historical_packages_and_late_old_file_are_discovered(env,monkeypatch):
    app,client,ids=env;login(client)
    with monkeypatch.context() as m:
        m.setattr(extraction,'ensure_extraction',lambda *_:None)
        with app.state.factory.begin() as db:
            for index in range(51):
                archive(db,app.state.settings,ids['a'],f'历史{index}.zip',zipped([('notice.txt',str(index).encode())]),'upload')
    assert run(env)==50
    assert run(env)==1
    with monkeypatch.context() as m:
        m.setattr(extraction,'ensure_extraction',lambda *_:None)
        with app.state.factory.begin() as db:
            late=archive(db,app.state.settings,ids['a'],'晚到旧资料.zip',zipped([('late.txt',b'late')]),'upload',received_at='2020-01-01T00:00:00+00:00').id
    assert run(env)==1
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(ArchiveExtractionJob).where(ArchiveExtractionJob.status=='succeeded'))==52
        assert db.scalar(select(ArchiveExtractionJob).where(ArchiveExtractionJob.document_id==late)).status=='succeeded'


def test_filename_prefill_is_per_file_and_never_overwrites_manual_organization(env):
    app,client,ids=env;login(client)
    p=product(client,ids['a'],'MATCH123')
    person=client.post(f"/api/managers/{ids['a']}/investors",json={
        'revision':0,'investor_type':'individual','display_name':'归档测试人','status':'confirmed',
        'source':'manual','product_ids':[p['id']],'notes':''}).json()
    name=f"投资者交易确认函【赎回】_【MATCH123】{p['name']}_20261030_归档测试人_202610301234.pdf"
    job,_,_=package(env,zipped([(name,b'%PDF synthetic')]))
    run(env)
    found=client.get(f"/api/managers/{ids['a']}/documents",params={'paginated':'true','file_kind':'files','investor_id':person['id']}).json()['items']
    assert len(found)==1 and found[0]['product_ids']==[p['id']]
    assert found[0]['business_date']=='2026-10-30'
    with app.state.factory.begin() as db:
        material=db.get(DocumentMaterial,found[0]['id'])
        material.title='人工核对标题';material.organization_source='manual'
    run(env)
    with app.state.factory() as db:
        assert db.get(DocumentMaterial,found[0]['id']).title=='人工核对标题'


def test_identical_package_resend_reuses_documents_and_keeps_both_mail_sources(env):
    app,client,ids=env;login(client)
    raw=zipped([('notice.txt',b'never duplicate this evidence')])
    first,_,mail1=package(env,raw,filename='原始资料.zip')
    run(env)
    second,_,mail2=package(env,raw,filename='补发资料.zip')
    run(env)
    one=client.get('/api/mail-items/'+mail1).json()
    two=client.get('/api/mail-items/'+mail2).json()
    member1=next(d for d in one['attachments'] if d['filename']=='notice.txt')
    member2=next(d for d in two['attachments'] if d['filename']=='notice.txt')
    assert member1['id']==member2['id']
    with app.state.factory() as db:
        assert db.scalar(select(func.count()).select_from(Document).where(Document.filename=='notice.txt'))==1
        assert details(env,first)['status']==details(env,second)['status']=='succeeded'
    listed=client.get(f"/api/managers/{ids['a']}/documents",params={'paginated':'true','file_kind':'files','mail_item_id':mail2}).json()
    assert member1['id'] in {x['id'] for x in listed['items']}


def test_fund_investor_name_is_not_mistaken_for_receipt_product(env):
    app, client, ids = env; login(client)
    held = product(client, ids['a'], 'HELD123')
    investing = product(client, ids['a'], 'INVEST456')
    response = client.post(f"/api/managers/{ids['a']}/investors", json={
        'revision': 0, 'investor_type': 'institution', 'display_name': investing['name'],
        'status': 'confirmed', 'source': 'manual', 'product_ids': [held['id']], 'notes': ''})
    assert response.status_code == 201, response.text
    investor = response.json()
    name = f"投资者交易确认函【赎回】_【HELD123】{held['name']}_20261102_{investing['name']}_202610301234.pdf"
    package(env, zipped([(name, b'%PDF synthetic fund investor')]))
    run(env)
    found = client.get(f"/api/managers/{ids['a']}/documents", params={
        'paginated': 'true', 'file_kind': 'files', 'investor_id': investor['id']}).json()['items']
    assert len(found) == 1
    assert found[0]['product_ids'] == [held['id']]
    assert found[0]['business_date'] == '2026-11-02'
    with app.state.factory() as db:
        assert db.get(DocumentMaterial, found[0]['id']).status == 'organized'
