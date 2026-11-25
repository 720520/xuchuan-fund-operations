from dataclasses import replace
from pathlib import Path
from tempfile import mkdtemp
from sqlalchemy import select
from conftest import env, login, product
from test_valuations import put_file, run
from app.main import create_app
from app.models import Product, ShareClass
from app.nav import add_nav
from app.services import archive
from openpyxl import Workbook
from io import BytesIO
qa_dir=Path(mkdtemp(prefix='share-basis-',dir='tmp/share-basis-qa'))
fixture=env.__wrapped__(qa_dir)
seed,client,ids=next(fixture)
login(client)
fallback=product(client,ids['a'],'FALLBACK',shares=['总'])
put_file((seed,client,ids),fallback);run((seed,client,ids))
full=product(client,ids['a'],'FULL',shares=['总'])
missing=product(client,ids['a'],'MISSING',shares=['总'])
book=Workbook();book.active.append(['估值日期','单位净值','总份额']);book.active.append(['2026-11-05',1,10000]);out=BytesIO();book.save(out)
with seed.state.factory.begin() as db:
 doc=archive(db,seed.state.settings,ids['a'],'完整净值.xlsx',out.getvalue(),'email')
 add_nav(db,ids['a'],db.get(Product,full['id']),db.get(ShareClass,full['shares'][0]['id']),{'valuation_date':'2026-11-05','unit_nav':'1','total_shares':'10000'},None,doc,'Sheet:2')
 add_nav(db,ids['a'],db.get(Product,missing['id']),db.get(ShareClass,missing['shares'][0]['id']),{'valuation_date':'2026-11-05','unit_nav':'1'},None)
app=create_app(replace(seed.state.settings,origins=('http://127.0.0.1:8123',)))
