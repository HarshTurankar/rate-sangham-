import io,json,re,sqlite3,threading,uuid,time,os
import db_backend
from difflib import SequenceMatcher
from pathlib import Path
from datetime import datetime,timezone,timedelta
from flask import Flask,request,jsonify,render_template,send_file
from openpyxl import Workbook,load_workbook
from openpyxl.styles import Font,PatternFill
from iocl_client import Client,parse_prices,URL
from recovery import retry,wait,Paused
ROOT=Path(__file__).resolve().parent
DATA=ROOT/'data';DATA.mkdir(exist_ok=True)
DB=Path(os.environ.get('RATESANGAM_LIST_DB', str(DATA/'listed_prices.sqlite3')))

app=Flask(__name__,template_folder=str(ROOT/'list/templates'),static_folder=str(ROOT/'list/static'));app.config['MAX_CONTENT_LENGTH']=10*1024*1024
lock=threading.Lock();stop=threading.Event();active=None
ALIASES={'KA':'KARNATAKA','WB':'WEST BENGAL','AS':'ASSAM','OR':'ODISHA','GJ':'GUJARAT','UP':'UTTAR PRADESH','UK':'UTTARAKHAND','BR':'BIHAR','PB':'PUNJAB','HR':'HARYANA','JH':'JHARKHAND','TN':'TAMIL NADU','MP':'MADHYA PRADESH','MH':'MAHARASHTRA','RJ':'RAJASTHAN','AP':'ANDHRA PRADESH','CG':'CHHATTISGARH','HP':'HIMACHAL PRADESH','KL':'KERALA','TL':'TELANGANA','ARUNACHAL':'ARUNACHAL PRADESH','DELHI':'DELHI','GOA':'GOA','MEGHALAYA':'MEGHALAYA','MIZORAM':'MIZORAM','NAGALAND':'NAGALAND','TRIPURA':'TRIPURA','MANIPUR':'MANIPUR'}
# Only explicit spelling aliases. Never choose a fuzzy candidate automatically.
DISTRICT_ALIASES={'BIJAPUR':'VIJAYAPURA','GOLPARA':'GOALPARA','CHHITTORGARH':'CHITTORGARH','ANANTPUR':'ANANTAPUR','BOLANGIR':'BALANGIR','BANGALORE':'BENGALURU','AHILYANAGAR':'AHMADNAGAR','AHMEDNAGAR':'AHMADNAGAR'}
def norm(x):return re.sub(r'[^A-Z0-9]','',str(x or '').upper())
def now():return datetime.now(timezone(timedelta(hours=5,minutes=30))).isoformat(timespec='seconds')
def db():
 return db_backend.connect('list', DB)

def init():
 with db() as c:
  c.executescript('''PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS targets(id INTEGER PRIMARY KEY,state TEXT,district TEXT,name TEXT,baseline14 REAL,baseline19 REAL,source_row INTEGER,source_file TEXT,state_code TEXT,district_code TEXT,distributor_code TEXT,matched_name TEXT,match_status TEXT DEFAULT 'Not matched',p14 REAL,p19 REAL,status TEXT DEFAULT 'Not fetched',checked TEXT,error TEXT DEFAULT '',candidates TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY,target INTEGER,p14 REAL,p19 REAL,status TEXT,checked TEXT);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,status TEXT,done INTEGER,total INTEGER,message TEXT,started TEXT,finished TEXT);
CREATE TABLE IF NOT EXISTS job_scope(job TEXT PRIMARY KEY,ids TEXT);
CREATE INDEX IF NOT EXISTS target_scope ON targets(state,district);\nCREATE INDEX IF NOT EXISTS history_target ON history(target);\nCREATE INDEX IF NOT EXISTS jobs_status_started ON jobs(status,started);
''')
  c.execute("UPDATE jobs SET status='Interrupted',message='Use Resume collection',finished=? WHERE status='Running'",(now(),))
  c.execute("UPDATE jobs SET status='Stopped',message='Paused by user. Use Resume collection.',finished=? WHERE status='Pausing'",(now(),))

def import_excel(path,filename):
 w=load_workbook(path,read_only=True,data_only=True)
 try:
  sheet=w.worksheets[0]
  header=None
  for i,r in enumerate(sheet.iter_rows(values_only=True),1):
   if i>20:break
   if len(r)>=3 and norm(r[0])=='STATE' and norm(r[1])=='DISTRICT' and norm(r[2])=='DISTRIBUTORNAME':
    header=i-1
    break
  if header is None:raise ValueError('Expected STATE, DISTRICT, DISTRIBUTOR NAME as the first three columns')
  records=[]
  for i,r in enumerate(sheet.iter_rows(values_only=True),1):
   if i<=header+1 or not any(v is not None for v in r):continue
   if not r[0] or not r[1]:raise ValueError('State or district missing on row '+str(i))
   def amount(index):
    v=r[index] if len(r)>index else None
    return float(v) if isinstance(v,(int,float)) and v>=0 else None
   records.append((str(r[0]).strip().upper(),str(r[1]).strip(),str(r[2] or '').strip(),amount(5),amount(3),i,filename))
 finally:
  w.close()
 if not records:raise ValueError('No distributor rows found')
 # Validate the entire workbook before replacing any saved list or history.
 with db() as c:
  c.execute('DELETE FROM history');c.execute('DELETE FROM targets')
  c.executemany('INSERT INTO targets(state,district,name,baseline14,baseline19,source_row,source_file) VALUES(?,?,?,?,?,?,?)',records)
 return len(records)

def exact(value,options,kind='name'):
 key=norm(value)
 if not key:return None
 matches=[(code,name) for code,name in options.items() if code and norm(name)==key]
 if len(matches)==1:return matches[0]
 if kind=='district':
  # Strip parenthetical area/state labels only when one unique source match exists.
  base=re.sub(r'\([^)]*\)','',value).strip().upper()
  base=DISTRICT_ALIASES.get(base,base)
  matches=[(code,name) for code,name in options.items() if code and norm(re.sub(r'\([^)]*\)','',name))==norm(base)]
  if len(matches)==1:return matches[0]
 return None

def connect(state=None,district=None):
 c=Client()
 try:
  c.open()
  if state:c.choose('soc2',state,'state');wait(stop,0.25)
  if district:c.choose('soc3',district,'district');wait(stop,0.25)
  return c
 except BaseException:c.session.close();raise

def update(target,**fields):
 with db() as c:c.execute('UPDATE targets SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',[*fields.values(),target])
def jobupdate(jid,**fields):
 with db() as c:c.execute('UPDATE jobs SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',[*fields.values(),jid])
def selected(filters=None):
 args=request.args if filters is None else filters
 state=args.get('state','')
 sql='SELECT * FROM targets WHERE 1=1';params=[]
 if state:sql+=' AND state=?';params.append(state)
 for field in ('district','id'):
  v=args.get('distributor' if field=='id' else field,'')
  if v:sql+=' AND '+field+'=?';params.append(v)
 q=args.get('q','').strip()
 if q:sql+=' AND name LIKE ?';params.append('%'+q+'%')
 with db() as c:rows=[dict(r) for r in c.execute(sql+' ORDER BY district,name',params)]
 for row in rows:
  value=row['district'] if row['match_status']=='District unmatched' else row['name']
  candidates=json.loads(row['candidates'] or '[]')
  # Similarity is only a review aid, never an automatic identity decision.
  candidates.sort(key=lambda item:(-SequenceMatcher(None,norm(value),norm(item['name'])).ratio(),item['name']))
  row['candidates']=json.dumps(candidates)
 return rows

def collect(jid,records,resume):
 global active
 c=None;done=0;issues=False
 try:
  # Group by state/district to reuse their source selections and session.
  groups={}
  for r in records:groups.setdefault((r['state'],r['district']),[]).append(r)
  for (state,district),group in groups.items():
   if stop.is_set():break
   pending=[r for r in group if not(resume and r['status']=='Complete')]
   done+=len(group)-len(pending);jobupdate(jid,done=done)
   if not pending:continue
   def location():
    nonlocal c
    local=c if c is not None else connect()
    try:
     state_name=ALIASES.get(state,state)
     sm=exact(state_name,local.options['soc2'])
     if not sm and state_name=='ODISHA':sm=exact('ORISSA',local.options['soc2'])
     if not sm and state_name=='CHHATTISGARH':sm=exact('CHHATISGARH',local.options['soc2'])
     if not sm and state_name=='DELHI':sm=exact('NEW DELHI',local.options['soc2'])
     dm=None
     if sm:
      local.choose('soc2',sm[0],'state');wait(stop,0.25)
      dm=exact(district,local.options['soc3'],'district')
      if not dm:
       saved={r['district_code'] for r in pending if r['state_code']==sm[0] and r['district_code'] in local.options['soc3']}
       if len(saved)==1:
        code=next(iter(saved));dm=(code,local.options['soc3'][code])
     if sm and dm:local.choose('soc3',dm[0],'district');wait(stop,0.25)
     return local,sm,dm
    except BaseException:
     local.session.close();c=None;raise
   try:
    c,sm,dm=retry(location,stop,lambda message:jobupdate(jid,message=message))
   except Paused:raise
   except Exception as exc:
    for r in pending:
     checked=now();update(r['id'],p14=None,p19=None,status='Unavailable',checked=checked,error=str(exc))
     with db() as conn:conn.execute('INSERT INTO history(target,p14,p19,status,checked) VALUES(?,?,?,?,?)',(r['id'],None,None,'Unavailable',checked))
     done+=1;jobupdate(jid,done=done)
    issues=True;continue
   if not sm or not dm:
    for r in pending:
     update(r['id'],state_code=sm[0] if sm else None,p14=None,p19=None,status='Unavailable',checked=now(),match_status='State unmatched' if not sm else 'District unmatched',error='No unique location match. Review mapping.',candidates=json.dumps([{'code':k,'name':v} for k,v in (c.options['soc2'] if not sm else c.options['soc3']).items() if k]))
     done+=1;jobupdate(jid,done=done)
    issues=True;continue
   opts=dict(c.options['soc1'])
   for r in pending:
    if stop.is_set():break
    jobupdate(jid,message=state+' / '+district+' / '+(r['name'] or 'Missing name'))
    match=None
    if r['state_code']==sm[0] and r['district_code']==dm[0] and r['distributor_code'] in opts:
     match=(r['distributor_code'],opts[r['distributor_code']])
    if not match:match=exact(r['name'],opts)
    update(r['id'],state_code=sm[0],district_code=dm[0])
    if not match:
     update(r['id'],p14=None,p19=None,status='Unavailable',match_status='Missing name' if not r['name'] else 'Distributor unmatched',error='Select the correct source distributor in Review mapping.',candidates=json.dumps([{'code':k,'name':v} for k,v in opts.items() if k]))
     issues=True;done+=1;jobupdate(jid,done=done);continue
    update(r['id'],distributor_code=match[0],matched_name=match[1],match_status='Matched',candidates='[]')
    p14=p19=None;error=''
    def fetch():
     nonlocal c
     try:
      if c is None:c=connect(sm[0],dm[0])
      c.choose('soc1',match[0],'distributor');wait(stop,0.25)
      prices=parse_prices(c.submit(c.button,'search',action=True))
      if not prices:raise RuntimeError('No product rows returned')
      amounts=[]
      for product in ('14.2 kg lpg cylinder - filled','19 kg lpg cylinder - filled'):
       vals={v for label,v in prices if label.casefold()==product}
       amounts.append(float(next(iter(vals))) if len(vals)==1 else None)
      return amounts
     except BaseException:
      if c:c.session.close()
      c=None;raise
    try:
     p14,p19=retry(fetch,stop,lambda message:jobupdate(jid,message=message))
     status='Complete' if p14 is not None and p19 is not None else 'Partial'
     if status!='Complete':error='Standard product missing or conflicting'
    except Paused:raise
    except Exception as exc:status='Unavailable';error=str(exc)
    checked=now()
    update(r['id'],p14=p14,p19=p19,status=status,checked=checked,error=error)
    with db() as conn:conn.execute('INSERT INTO history(target,p14,p19,status,checked) VALUES(?,?,?,?,?)',(r['id'],p14,p19,status,checked))
    done+=1;issues=issues or status!='Complete';jobupdate(jid,done=done)
    if stop.wait(1):break
  jobupdate(jid,status='Stopped' if stop.is_set() else ('Finished with unavailable entries' if issues else 'Finished'),message='Results saved. Review unmatched entries if any.',finished=now())
 except Paused:jobupdate(jid,status='Stopped',message='Paused by user. Resume collection to continue.',finished=now())
 except Exception as exc:jobupdate(jid,status='Failed',message=str(exc),finished=now())
 finally:
  if c:c.session.close()
  with lock:active=None

@app.get('/')
def index():return render_template('index.html')
@app.errorhandler(Exception)
def error(exc):
 from werkzeug.exceptions import HTTPException
 return jsonify(error=str(exc)),exc.code if isinstance(exc,HTTPException) else 500
@app.get('/api/states')
def states():
 with db() as c:return jsonify([{'code':r['state'],'name':ALIASES.get(r['state'],r['state'])} for r in c.execute('SELECT DISTINCT state FROM targets ORDER BY state')])
@app.get('/api/districts')
def districts():
 with db() as c:return jsonify([{'code':r['district'],'name':r['district']} for r in c.execute('SELECT DISTINCT district FROM targets WHERE (?='' OR state=?) ORDER BY district',(request.args.get('state',''),request.args.get('state','')))])
@app.get('/api/prices')
def prices():return jsonify(selected())
@app.get('/api/jobs')
def jobs():
 with db() as c:r=c.execute('SELECT * FROM jobs ORDER BY started DESC,id DESC LIMIT 1').fetchone()
 return jsonify(dict(r) if r else None)
def launch(records,resume):
 global active
 jid=uuid.uuid4().hex;active=jid;stop.clear()
 with db() as c:
  c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?)',(jid,'Running',0,len(records),'Matching listed distributors',now(),None))
  c.execute('INSERT INTO job_scope VALUES(?,?)',(jid,json.dumps([r['id'] for r in records])))
 threading.Thread(target=collect,args=(jid,records,resume),daemon=True).start()
 return jid

@app.post('/api/jobs')
def start():
 global active
 data=request.get_json() or {}
 records=selected(data)
 if not records:return jsonify(error='No master-list entries for this selection'),400
 with lock:
  if active:return jsonify(error='Collection already running'),409
  jid=launch(records,bool(data.get('resume')))
 return jsonify(id=jid)
@app.post('/api/stop')
def cancel():
 stop.set()
 if active:jobupdate(active,status='Pausing',message='User requested pause; waiting for current request')
 return jsonify(ok=True)
@app.post('/api/import')
def upload():
 with lock:
  if active:return jsonify(error='Stop collection before replacing the master list'),409
  file=request.files.get('file')
  if not file or not file.filename.lower().endswith('.xlsx'):return jsonify(error='Select an XLSX file'),400
  count=import_excel(io.BytesIO(file.read()),file.filename)
  with db() as conn: records=[dict(r) for r in conn.execute('SELECT * FROM targets ORDER BY state,district,id')]
  jid=launch(records,False)
 return jsonify(count=count,id=jid)
@app.post('/api/mapping/<int:target>')
def mapping(target):
 with lock:
  if active:return jsonify(error='Stop collection before reviewing mappings'),409
  with db() as c:r=c.execute('SELECT * FROM targets WHERE id=?',(target,)).fetchone()
  if not r:return jsonify(error='Entry missing'),404
  data=request.get_json() or {};code=str(data.get('code',''));items=json.loads(r['candidates'])
  choice=next((x for x in items if x['code']==code),None)
  if not choice:return jsonify(error='Choose a candidate returned by the source'),400
  fields={'p14':None,'p19':None,'status':'Not fetched','error':'','candidates':'[]'}
  if r['match_status']=='Distributor unmatched' or r['match_status']=='Missing name':fields.update(distributor_code=code,matched_name=choice['name'],match_status='Manually matched')
  elif r['match_status']=='District unmatched':fields.update(district_code=code,match_status='District mapped')
  else:return jsonify(error='State mapping requires correcting the master state label and reimporting'),400
  update(target,**fields)
 return jsonify(ok=True)
@app.get('/api/export')
def export():
 rows=selected();wb=Workbook();ws=wb.active;ws.title='Listed Distributor Prices'
 ws.append(['State','District','Master Distributor','Source Distributor','Source Code','14.2 kg INR','19 kg INR','Fetch Status','Match Status','Checked IST','Issue','September 14.2 kg baseline','September 19 kg baseline','Master row','Source'])
 for r in rows:ws.append([ALIASES.get(r['state'],r['state']),r['district'],r['name'] or 'Unavailable',r['matched_name'] or 'Unavailable',r['distributor_code'] or 'Unavailable',r['p14'] if r['p14'] is not None else 'Unavailable',r['p19'] if r['p19'] is not None else 'Unavailable',r['status'],r['match_status'],r['checked'] or 'Unavailable',r['error'],r['baseline14'],r['baseline19'],r['source_row'],URL])
 info=wb.create_sheet('Read Me');info.append(['Scope','Only imported master-list entries; filters apply.']);info.append(['Baseline','September workbook values are historical inputs, not newly fetched prices.']);info.append(['Unavailable','No verified current result. Review match/fetch statuses.']);info.append(['Checked','Collection time, not price effective date.'])
 for s in wb:
  s.freeze_panes='A2';s.auto_filter.ref=s.dimensions
  for cell in s[1]:cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='173F63')
  for row in s:
   for cell in row:
    if isinstance(cell.value,str):cell.data_type='s'
  for col in s.columns:s.column_dimensions[col[0].column_letter].width=min(65,max(18,max(len(str(c.value or '')) for c in col)+2))
 for row in ws.iter_rows(min_row=2):
  for i in (5,6,11,12):row[i].number_format='#,##0.00'
 out=io.BytesIO();wb.save(out);out.seek(0)
 return send_file(out,as_attachment=True,download_name='Listed_Distributor_Prices.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
init()
if __name__=='__main__':
 from waitress import serve
 print('Open http://127.0.0.1:5500 — keep this terminal open')
 serve(app,host='127.0.0.1',port=5500,threads=8)
