from dataclasses import replace
from pathlib import Path
from tempfile import mkdtemp
from conftest import env
from test_position_changes import setup,make_change,receipt
from test_confirmation_pdf import table_pdf
from app.main import create_app
qa=Path(mkdtemp(prefix='run-',dir='tmp/side-preview-qa'))
fixture=env.__wrapped__(qa)
seed,client,ids=next(fixture)
s=setup.__wrapped__((seed,client,ids))
c=make_change(s)
for tag,body,suffix in [('测试赎回PDF',table_pdf(product_code='WATCH',investor_name='持仓投资者',share_name='总',business_type='赎回',units='20.00',amount='123.45'),'pdf'),('测试文字依据',b'Original evidence preview test','txt')]:
 did=receipt(s,content=body,suffix=suffix,tag=tag)
 response=client.post(f"/api/position-changes/{c['id']}/documents",json={'revision':c['revision'],'document_id':did})
 assert response.status_code==200,response.text
 c=response.json()
app=create_app(replace(seed.state.settings,origins=('http://127.0.0.1:8124',)))
