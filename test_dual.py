import io,tempfile,unittest,re,json,os
import test_support  # isolate module import-time initialization from saved user databases
from pathlib import Path
from unittest.mock import patch
from openpyxl import Workbook,load_workbook
from werkzeug.test import Client
from werkzeug.wrappers import Response
import app as main
import list_app as l
import state_app as s
class AuthenticatedClient(Client):
 def post(self, *args, **kwargs):
  headers=dict(kwargs.pop('headers',{}) or {})
  if getattr(self,'csrf',None):headers.setdefault('X-CSRF-Token',self.csrf)
  kwargs['headers']=headers
  return super().post(*args,**kwargs)

class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();l.DB=Path(self.tmp.name)/'list.db';s.DB=Path(self.tmp.name)/'state.db';l.init();s.init();l.active=s.active=None;self.web=AuthenticatedClient(main.application,Response)
  login_page=self.web.get('/login').get_data(as_text=True)
  token=re.search(r'name="csrf_token" value="([^"]+)"',login_page).group(1)
  self.web.post('/login',data={'csrf_token':token,'username':os.environ['RATESANGAM_ADMIN_USERNAME'],'password':os.environ['RATESANGAM_ADMIN_PASSWORD']})
  page=self.web.get('/list/').get_data(as_text=True)
  self.web.csrf=json.loads(re.search(r'window.CSRF_TOKEN=([^;]+);',page).group(1))
 def tearDown(self):l.active=s.active=None;self.tmp.cleanup()
 def workbook(self,valid=True):
  w=Workbook();w.active.append(['STATE','DISTRICT','DISTRIBUTOR NAME','19 KG','19 KG PER KG','14KG']);w.active.append(['MH' if valid else None,'Nagpur','A M INDANE',2900,None,990]);w.active.append(['KA','Bijapur','Pallavi',2800,None,968]);o=io.BytesIO();w.save(o);o.seek(0);return o
 def test_upload_starts_all_and_modes_isolated(self):
  with patch.object(l.threading,'Thread') as thread:
   r=self.web.post('/list/api/import',data={'file':(self.workbook(),'master.xlsx')});self.assertEqual(r.status_code,200)
   records=thread.call_args.kwargs['args'][1];self.assertEqual({r['state'] for r in records},{'MH','KA'})
   self.assertEqual(len(self.web.get('/list/api/prices').json),2)
   self.assertEqual(self.web.post('/state/api/catalog',json={}).status_code,409)
  l.active=None
  with patch.object(l.threading,'Thread'):
   self.assertEqual(self.web.post('/list/api/jobs',json={'resume':True}).status_code,200)
  l.active=None
  e=self.web.get('/list/api/export');w=load_workbook(io.BytesIO(e.data));self.assertEqual(w.active.max_row,3);self.assertEqual(w.active['F2'].value,'Unavailable')
  self.assertEqual(self.web.post('/state/api/jobs',json={}).status_code,400)
  with s.db() as c:c.execute("INSERT INTO states VALUES('19','Maharashtra')")
  with patch.object(s.threading,'Thread'):
   self.assertEqual(self.web.post('/state/api/jobs',json={'state':'19'}).status_code,200)
   self.assertEqual(self.web.post('/list/api/import',data={'file':(self.workbook(),'x.xlsx')}).status_code,409)
 def test_assets_and_invalid_upload(self):
  for mode in ['list','state']:
   r=self.web.get('/'+mode+'/');self.assertEqual(r.status_code,200);self.assertIn(('/'+mode+'/static/app.js').encode(),r.data)
   asset=self.web.get('/'+mode+'/static/app.js');self.assertEqual(asset.status_code,200);asset.close()
  with patch.object(l.threading,'Thread') as thread:
   r=self.web.post('/list/api/import',data={'file':(self.workbook(False),'bad.xlsx')});self.assertNotEqual(r.status_code,200);thread.assert_not_called()
  self.assertEqual(l.exact('AHILYANAGAR',{'MH001':'AHMADNAGAR'},'district')[0],'MH001')
class WorkerTests(Tests):
 def test_both_collectors(self):
  from decimal import Decimal
  class Fake:
   def __init__(self):
    self.session=self;self.button='search';self.options={'soc2':{'19':'MAHARASHTRA'},'soc3':{'MH017':'NAGPUR'},'soc1':{'001':'A M INDANE','002':'OTHER AGENCY'}}
   def close(self):pass
   def choose(self,*args):pass
   def submit(self,*args,**kwargs):return 'xml'
  products=[('14.2 kg lpg cylinder - filled',Decimal('993.5')),('19 kg lpg cylinder - filled',Decimal('2925'))]
  with l.db() as c:
   c.execute("INSERT INTO targets(state,district,name) VALUES('MH','Nagpur','A M INDANE')")
   c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?)',('l','Running',0,1,'',l.now(),None))
   records=[dict(r) for r in c.execute('SELECT * FROM targets')]
  with patch.object(l,'connect',side_effect=lambda *a:Fake()),patch.object(l,'parse_prices',return_value=products) as parse,patch.object(l.time,'sleep'),patch.object(l.stop,'wait',return_value=False):
   l.collect('l',records,False);self.assertEqual(parse.call_count,1)
  with s.db() as c:c.execute('INSERT INTO jobs(id,state,status,started) VALUES(?,?,?,?)',('s','19','Running',s.now()))
  with patch.object(s,'connect',side_effect=lambda *a:Fake()),patch.object(s,'parse_prices',return_value=products) as parse,patch.object(s.time,'sleep'),patch.object(s.stop,'wait',return_value=False):
   s.collect('s','19','','',False);self.assertEqual(parse.call_count,2)
  self.assertEqual(len(self.web.get('/list/api/prices').json),1)
  self.assertEqual(len(self.web.get('/state/api/prices?state=19').json),2)
if __name__=='__main__':unittest.main()
