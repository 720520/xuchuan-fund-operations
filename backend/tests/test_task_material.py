import pytest
from sqlalchemy import select,func

from app.models import Document,ExceptionTask,NavRecord,ValuationImport
from app.task_material import task_material_kind
from app.read_batch import TaskReadBatch
from conftest import login,product,nav_data


@pytest.mark.parametrize('evidence',['filename','import','explicit'])
def test_valuation_review_cannot_be_closed_by_manual_nav(env,evidence):
    app,client,ids=env
    login(client);p=product(client,ids['a'])
    with app.state.factory.begin() as db:
        doc=Document(manager_id=ids['a'],filename='产品资产估值表.xlsx' if evidence=='filename' else '附件.xlsx',
                     sha256='a'*64,storage_key='test',size=1,media_type='application/octet-stream',source='email')
        db.add(doc);db.flush()
        if evidence=='import':
            db.add(ValuationImport(manager_id=ids['a'],document_id=doc.id,status='needs_review',error='缺少必需汇总项：负债合计'))
        payload={'document_id':doc.id,'errors':[{'reason':'缺少必需汇总项：负债合计'}]}
        if evidence=='explicit':payload['material_kind']='valuation'
        issue=ExceptionTask(manager_id=ids['a'],kind='parse',dedup_key='valuation-review',payload=payload)
        db.add(issue);db.flush();issue_id=issue.id
        assert task_material_kind(db,issue)=='valuation'
        assert task_material_kind(db,issue,TaskReadBatch(db,[issue]))=='valuation'
    task=client.get(f"/api/managers/{ids['a']}/tasks").json()[0]
    assert task['material_kind']=='valuation'
    assert task['source_document']['filename']==('产品资产估值表.xlsx' if evidence=='filename' else '附件.xlsx')
    response=client.post(f'/api/tasks/{issue_id}/complete-material',json={
        'revision':task['revision'],'reason':'补录不能解决缺少负债合计','complete_material':True,'records':[nav_data(p)]})
    assert response.status_code==422,response.text
    assert '补录净值不能补齐' in response.json()['detail']
    with app.state.factory() as db:
        assert db.get(ExceptionTask,issue_id).status=='open'
        assert db.get(ExceptionTask,issue_id).revision==task['revision']
        assert db.scalar(select(func.count()).select_from(NavRecord))==0
