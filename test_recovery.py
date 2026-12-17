import unittest
import test_support  # isolate module import-time initialization from saved user databases
from unittest.mock import patch
from decimal import Decimal
import requests
import list_app as l
import state_app as s
from test_dual import Tests
from recovery import retry, Paused

class Fake:
 def __init__(self, fail=False):
  self.session=self;self.button='search';self.fail=fail
  self.options={'soc2':{'19':'MAHARASHTRA'},'soc3':{'MH017':'NAGPUR','MH022':'PUNE'},'soc1':{'001':'A M INDANE','002':'OTHER AGENCY'}}
 def close(self):pass
 def choose(self,key,value,*args):
  if key=='soc1':self.code=value
 def submit(self,*args,**kwargs):
  if self.fail and self.code=='001':raise RuntimeError('404 test failure')
  return 'xml'
PRODUCTS=[('14.2 kg lpg cylinder - filled',Decimal('993.50')),('19 kg lpg cylinder - filled',Decimal('2925'))]
class RecoveryTests(Tests):
 def setUp(self):
  super().setUp();l.stop.clear();s.stop.clear()
 def seed(self):
  with l.db() as c:
   c.executemany('INSERT INTO targets(state,district,name) VALUES(?,?,?)',[('MH','Nagpur','A M INDANE'),('MH','Pune','OTHER AGENCY')])
   c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?)',('l','Running',0,2,'',l.now(),None))
   return [dict(r) for r in c.execute('SELECT * FROM targets')]
 def test_failed_location_continues_next_group(self):
  records=self.seed()
  with patch.object(l,'connect',side_effect=[RuntimeError('404')]*3+[Fake()]),patch.object(l,'parse_prices',return_value=PRODUCTS),patch.object(l.stop,'wait',return_value=False):l.collect('l',records,False)
  with l.db() as c:
   rows=c.execute('SELECT status,p14 FROM targets ORDER BY id').fetchall()
   self.assertEqual(rows[0]['status'],'Unavailable');self.assertIsNone(rows[0]['p14']);self.assertEqual(rows[1]['status'],'Complete')
   self.assertEqual(c.execute('SELECT done FROM jobs').fetchone()[0],2)
 def test_price_failures_continue_both_modes(self):
  records=self.seed()
  with patch.object(l,'connect',side_effect=lambda *a:Fake(True)),patch.object(l,'parse_prices',return_value=PRODUCTS),patch.object(l.stop,'wait',return_value=False):l.collect('l',records,False)
  with l.db() as c:self.assertEqual([r[0] for r in c.execute('SELECT status FROM targets ORDER BY id')],['Unavailable','Complete'])
  with s.db() as c:c.execute("INSERT INTO jobs(id,state,status,started) VALUES('s','19','Running',?)",(s.now(),))
  with patch.object(s,'connect',side_effect=lambda *a:Fake(True)),patch.object(s,'parse_prices',return_value=PRODUCTS),patch.object(s.stop,'wait',return_value=False):s.collect('s','19','','',False)
  with s.db() as c:
   self.assertEqual(c.execute("SELECT COUNT(*) FROM prices WHERE status='Complete'").fetchone()[0],2)
   self.assertEqual(c.execute("SELECT COUNT(*) FROM prices WHERE status='Unavailable'").fetchone()[0],2)
   self.assertEqual(c.execute('SELECT done FROM jobs').fetchone()[0],4)
 def test_transient_recovery_and_user_pause(self):
  operation=unittest.mock.Mock(side_effect=[RuntimeError('404'),'success'])
  with patch.object(l.stop,'wait',return_value=False):self.assertEqual(retry(operation,l.stop,lambda m:None),'success')
  operation=unittest.mock.Mock(side_effect=RuntimeError('404'))
  with patch.object(l.stop,'wait',return_value=True):
   with self.assertRaises(Paused):retry(operation,l.stop,lambda m:None)
  self.assertEqual(operation.call_count,1)
 def test_pause_keeps_pending_entry(self):
  records=self.seed();l.stop.set();l.collect('l',records,False)
  with l.db() as c:
   self.assertEqual(c.execute('SELECT status FROM jobs').fetchone()[0],'Stopped')
   self.assertEqual(c.execute("SELECT COUNT(*) FROM targets WHERE status='Not fetched'").fetchone()[0],2)
 def test_restart_resumes_saved_scope_but_not_paused(self):
  import app as main
  records=self.seed()
  import json
  with l.db() as c:
   c.execute("UPDATE jobs SET status='Interrupted' WHERE id='l'")
   c.execute('INSERT INTO job_scope VALUES(?,?)',('l',json.dumps([records[0]['id']])))
  with patch.object(main.threading,'Thread') as thread:
   main.recover_interrupted()
   args=thread.call_args.kwargs['args'];self.assertEqual(len(args[1]),1);self.assertTrue(args[2])
  l.active=None
  with l.db() as c:c.execute("UPDATE jobs SET status='Stopped' WHERE id='l'")
  with patch.object(main.threading,'Thread') as thread:
   main.recover_interrupted();thread.assert_not_called()
 def test_state_listing_failure_continues_other_district(self):
  with s.db() as c:c.execute("INSERT INTO jobs(id,state,status,started) VALUES('s','19','Running',?)",(s.now(),))
  calls=iter([Fake(),RuntimeError('404'),RuntimeError('404'),RuntimeError('404'),Fake()])
  def connection(*args):
   result=next(calls)
   if isinstance(result,Exception):raise result
   return result
  with patch.object(s,'connect',side_effect=connection),patch.object(s,'parse_prices',return_value=PRODUCTS),patch.object(s.stop,'wait',return_value=False):s.collect('s','19','','',False)
  with s.db() as c:
   self.assertEqual(c.execute("SELECT status FROM districts WHERE code='MH017'").fetchone()[0],'Unavailable')
   self.assertEqual(c.execute("SELECT COUNT(*) FROM prices WHERE status='Complete'").fetchone()[0],2)
 def test_chhattisgarh_source_spelling(self):
  with l.db() as conn:
   conn.execute("INSERT INTO targets(state,district,name) VALUES('CG','Nagpur','A M INDANE')")
   conn.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?)',('cg','Running',0,1,'',l.now(),None))
   records=[dict(row) for row in conn.execute('SELECT * FROM targets')]
  def connection(*args):
   client=Fake();client.options['soc2']={'33':'Chhatisgarh'};return client
  with patch.object(l,'connect',side_effect=connection),patch.object(l,'parse_prices',return_value=PRODUCTS),patch.object(l.stop,'wait',return_value=False):l.collect('cg',records,False)
  with l.db() as conn:self.assertEqual(conn.execute('SELECT status FROM targets').fetchone()[0],'Complete')
 def test_session_reused_across_global_groups(self):
  records=self.seed()
  with patch.object(l,'connect',side_effect=lambda *a:Fake()) as connect,patch.object(l,'parse_prices',return_value=PRODUCTS),patch.object(l.stop,'wait',return_value=False):l.collect('l',records,False)
  self.assertEqual(connect.call_count,1)
 def test_brand_and_five_kpis(self):
  from bs4 import BeautifulSoup
  for mode in ['list','state']:
   soup=BeautifulSoup(self.web.get('/'+mode+'/').data,'html.parser')
   self.assertEqual(soup.title.text,'RateSangam')
   self.assertIn('Har distributor ka daam, ek jagah',soup.text)
   self.assertEqual(len(soup.select('.stats section')),5)
   self.assertEqual([a.text for a in soup.select('.viewnav a')],['Global View','State View'])
 def test_throttle_has_cooldown(self):
  response=requests.Response();response.status_code=429;response.headers['Retry-After']='90'
  operation=unittest.mock.Mock(side_effect=[requests.HTTPError('Throttled',response=response),'ok'])
  with patch.object(l.stop,'wait',return_value=False) as delay:
   self.assertEqual(retry(operation,l.stop,lambda m:None),'ok');delay.assert_called_once_with(90)
if __name__=='__main__':unittest.main()
