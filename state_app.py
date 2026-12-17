import io
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from flask import Flask, jsonify, request, render_template, send_file
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from iocl_client import Client, parse_prices, URL
from recovery import retry, wait, Paused
import db_backend

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
DATA.mkdir(exist_ok=True)
DB = Path(os.environ.get('RATESANGAM_STATE_DB', str(DATA / 'prices.sqlite3')))

app = Flask(__name__,template_folder=str(ROOT/'state/templates'),static_folder=str(ROOT/'state/static'))
lock = threading.Lock()
stop = threading.Event()
active = None
IST = timezone(timedelta(hours=5, minutes=30))
TARGETS = ('14.2 kg lpg cylinder - filled', '19 kg lpg cylinder - filled')

def now(): return datetime.now(IST).isoformat(timespec='seconds')
def db():
    return db_backend.connect('state', DB)

def init():
    with db() as c:
        c.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS states(code TEXT PRIMARY KEY,name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS districts(state TEXT,code TEXT,name TEXT,status TEXT DEFAULT 'Not fetched',checked TEXT,error TEXT DEFAULT '',PRIMARY KEY(state,code));
        CREATE TABLE IF NOT EXISTS prices(state TEXT,district TEXT,code TEXT,name TEXT,p14 REAL,p19 REAL,status TEXT DEFAULT 'Not fetched',checked TEXT,error TEXT DEFAULT '',listed INTEGER DEFAULT 1,PRIMARY KEY(state,district,code));
        CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY,state TEXT,district TEXT,code TEXT,p14 REAL,p19 REAL,status TEXT,checked TEXT);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,state TEXT,district TEXT,distributor TEXT,status TEXT,done INTEGER DEFAULT 0,total INTEGER DEFAULT 0,message TEXT,started TEXT,finished TEXT);
        CREATE INDEX IF NOT EXISTS price_scope ON prices(state,district,listed);\n        CREATE INDEX IF NOT EXISTS history_scope ON history(state,district,code,checked);\n        CREATE INDEX IF NOT EXISTS jobs_status_started ON jobs(status,started);
        ''')
        c.execute("UPDATE jobs SET status='Interrupted',message='Server stopped. Use Resume collection.',finished=? WHERE status='Running'",(now(),))
        c.execute("UPDATE jobs SET status='Stopped',message='Paused by user. Use Resume collection.',finished=? WHERE status='Pausing'",(now(),))

def options(client,key): return [(k,v) for k,v in client.options[key].items() if k]
def connect(state=None,district=None):
    c = Client()
    try:
        c.open()
        if state:
            c.choose('soc2',state,'state');wait(stop,0.25)
        if district:
            c.choose('soc3',district,'district');wait(stop,0.25)
        return c
    except BaseException:
        c.session.close();raise

def store_states(rows):
    with db() as c: c.executemany('INSERT INTO states VALUES(?,?) ON CONFLICT(code) DO UPDATE SET name=excluded.name',rows)
def store_districts(state,rows):
    with db() as c:
        c.executemany('INSERT INTO districts(state,code,name) VALUES(?,?,?) ON CONFLICT(state,code) DO UPDATE SET name=excluded.name',[(state,k,v) for k,v in rows])
def update_job(jid,**fields):
    with db() as c:
        c.execute('UPDATE jobs SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',[*fields.values(),jid])

def collect(jid,state,district,distributor,resume):
    global active
    client=None;done=0;total=0;issues=False
    try:
        # Discovery must succeed or use a saved listing before distributors are known.
        while True:
            try:
                client=retry(lambda:connect(state),stop,lambda message:update_job(jid,message=message))
                store_states(options(client,'soc2'))
                districts=options(client,'soc3')
                if not districts:raise RuntimeError('No districts returned by source')
                store_districts(state,districts)
                client.session.close();client=None
                break
            except Paused:raise
            except Exception as exc:
                if client:client.session.close()
                client=None
                with db() as conn:districts=[(r['code'],r['name']) for r in conn.execute('SELECT code,name FROM districts WHERE state=?',(state,))]
                if districts:break
                update_job(jid,message='Waiting for source listing; retrying in 60 seconds: '+str(exc))
                wait(stop,60)
        if district:districts=[x for x in districts if x[0]==district]
        for dcode,dname in districts:
            if stop.is_set(): break
            update_job(jid,message='Loading distributors: '+dname)
            try:
                client=retry(lambda:connect(state,dcode),stop,lambda message:update_job(jid,message=message))
                listed=options(client,'soc1')
                if distributor:
                    listed=[x for x in listed if x[0]==distributor]
                    if not listed: raise RuntimeError('Distributor is absent from the current source listing')
                with db() as c:
                    if not distributor: c.execute('UPDATE prices SET listed=0 WHERE state=? AND district=?',(state,dcode))
                    c.executemany('INSERT INTO prices(state,district,code,name) VALUES(?,?,?,?) ON CONFLICT(state,district,code) DO UPDATE SET name=excluded.name,listed=1',[(state,dcode,k,v) for k,v in listed])
                    c.execute('UPDATE districts SET status=?,checked=?,error=? WHERE state=? AND code=?',('Listed' if listed else 'Empty listing',now(),'',state,dcode))
                if not listed: issues=True
                total+=len(listed);update_job(jid,total=total)
                for code,name in listed:
                    if stop.is_set(): break
                    with db() as c: old=c.execute('SELECT * FROM prices WHERE state=? AND district=? AND code=?',(state,dcode,code)).fetchone()
                    if resume and old['status']=='Complete':
                        done+=1;update_job(jid,done=done,message='Reused saved result: '+name);continue
                    update_job(jid,message=dname+' / '+name)
                    p14=p19=None;status='Unavailable';error=''
                    def fetch():
                        nonlocal client
                        try:
                            if client is None:client=connect(state,dcode)
                            client.choose('soc1',code,'distributor');wait(stop,0.25)
                            rows=parse_prices(client.submit(client.button,'search',action=True))
                            if not rows:raise RuntimeError('No product rows returned')
                            values=[]
                            for target in TARGETS:
                                found={amount for label,amount in rows if label.casefold()==target}
                                values.append(float(next(iter(found))) if len(found)==1 else None)
                            return values
                        except BaseException:
                            if client:client.session.close()
                            client=None;raise
                    try:
                        p14,p19=retry(fetch,stop,lambda message:update_job(jid,message=message))
                        status='Complete' if p14 is not None and p19 is not None else 'Partial'
                        error='' if status=='Complete' else 'One or both standard products missing or conflicting'
                    except Paused:raise
                    except Exception as exc:error=str(exc)
                    checked=now()
                    with db() as conn:
                        conn.execute('UPDATE prices SET p14=?,p19=?,status=?,checked=?,error=? WHERE state=? AND district=? AND code=?',(p14,p19,status,checked,error,state,dcode,code))
                        conn.execute('INSERT INTO history(state,district,code,p14,p19,status,checked) VALUES(?,?,?,?,?,?,?)',(state,dcode,code,p14,p19,status,checked))
                    issues=issues or status!='Complete';done+=1;update_job(jid,done=done)
                    wait(stop,1)
            except Paused:raise
            except Exception as exc:
                issues=True
                checked=now()
                with db() as conn:
                    conn.execute("UPDATE districts SET status='Unavailable',checked=?,error=? WHERE state=? AND code=?",(checked,str(exc),state,dcode))
                    # Known distributors remain exportable even if discovery fails.
                    cached=conn.execute('SELECT * FROM prices WHERE state=? AND district=? AND listed=1',(state,dcode)).fetchall()
                    if distributor:cached=[r for r in cached if r['code']==distributor]
                    for row in cached:
                        if resume and row['status']=='Complete':continue
                        conn.execute("UPDATE prices SET p14=NULL,p19=NULL,status='Unavailable',checked=?,error=? WHERE state=? AND district=? AND code=?",(checked,str(exc),state,dcode,row['code']))
                        conn.execute('INSERT INTO history(state,district,code,p14,p19,status,checked) VALUES(?,?,?,?,?,?,?)',(state,dcode,row['code'],None,None,'Unavailable',checked))
                    total+=len(cached);done+=len(cached)
                update_job(jid,total=total,done=done,message='Listing unavailable; continuing to next district: '+dname)
            finally:
                if client: client.session.close()
                client=None
        update_job(jid,status='Stopped' if stop.is_set() else ('Finished with unavailable prices' if issues else 'Finished'),message='Progress saved. Check coverage and price statuses.',finished=now())
    except Paused:update_job(jid,status='Stopped',message='Paused by user. Resume collection to continue.',finished=now())
    except Exception as exc: update_job(jid,status='Failed',message=str(exc),finished=now())
    finally:
        if client: client.session.close()
        with lock: active=None

@app.get('/')
def index(): return render_template('index.html')
@app.errorhandler(Exception)
def error(exc):
    from werkzeug.exceptions import HTTPException
    return jsonify(error=str(exc)), exc.code if isinstance(exc,HTTPException) else 500

@app.get('/api/states')
def states():
    with db() as c: rows=c.execute('SELECT * FROM states ORDER BY name').fetchall()
    return jsonify([dict(r) for r in rows])
@app.post('/api/catalog')
def catalog():
    with lock:
        if active: return jsonify(error='A collection is running. Wait before syncing locations.'),409
        stop.clear()
        client=connect()
        try: store_states(options(client,'soc2'))
        finally: client.session.close()
    return jsonify(ok=True)
@app.get('/api/districts')
def districts():
    state=request.args.get('state','')
    with db() as c: rows=c.execute('SELECT code,name,status,checked,error FROM districts WHERE state=? ORDER BY name',(state,)).fetchall()
    return jsonify([dict(r) for r in rows])
@app.post('/api/districts')
def sync_districts():
    state=(request.get_json() or {}).get('state','')
    if not state:return jsonify(error='Select a state'),400
    with lock:
        if active:return jsonify(error='Collection running; districts will appear as it progresses.'),409
        stop.clear()
        client=connect(state)
        try: store_districts(state,options(client,'soc3'))
        finally:client.session.close()
    return jsonify(ok=True)

def filtered():
    state=request.args.get('state','')
    if not state:
        from werkzeug.exceptions import BadRequest
        raise BadRequest('State is required')
    sql='''SELECT s.name state_name,d.name district_name,p.* FROM prices p JOIN states s ON s.code=p.state JOIN districts d ON d.state=p.state AND d.code=p.district WHERE p.state=? AND p.listed=1'''
    params=[state]
    for field in ('district','code'):
        value=request.args.get('distributor' if field=='code' else field,'')
        if value:sql+=' AND p.'+field+'=?';params.append(value)
    query=request.args.get('q','').strip()
    if query:sql+=' AND (p.name LIKE ? OR p.code LIKE ?)';params.extend(['%'+query+'%']*2)
    with db() as c:return [dict(r) for r in c.execute(sql+' ORDER BY d.name,p.name',params)]
@app.get('/api/prices')
def prices():return jsonify(filtered())
@app.get('/api/coverage')
def coverage():
    state=request.args.get('state','');district=request.args.get('district','')
    with db() as c:
        rows=c.execute('''SELECT d.*,COUNT(p.code) listed,SUM(CASE WHEN p.status='Complete' THEN 1 ELSE 0 END) complete FROM districts d LEFT JOIN prices p ON p.state=d.state AND p.district=d.code AND p.listed=1 WHERE d.state=? AND (?='' OR d.code=?) GROUP BY d.state,d.code ORDER BY d.name''',(state,district,district)).fetchall()
    return jsonify([dict(r) for r in rows])
@app.post('/api/jobs')
def start():
    global active
    data=request.get_json() or {};state=str(data.get('state',''));district=str(data.get('district',''));distributor=str(data.get('distributor',''))
    if not state:return jsonify(error='State is required'),400
    if distributor and not district:
        with db() as c: matches=c.execute('SELECT DISTINCT district FROM prices WHERE state=? AND code=? AND listed=1',(state,distributor)).fetchall()
        if len(matches)!=1:return jsonify(error='Distributor could not be resolved. Select its district or fetch the state first.'),400
        district=matches[0]['district']
    with db() as c:
        if not c.execute('SELECT 1 FROM states WHERE code=?',(state,)).fetchone():return jsonify(error='Sync states and select a valid state'),400
    with lock:
        if active:return jsonify(error='A collection is already running'),409
        jid=uuid.uuid4().hex;active=jid;stop.clear()
        with db() as c:c.execute('INSERT INTO jobs(id,state,district,distributor,status,message,started) VALUES(?,?,?,?,?,?,?)',(jid,state,district,distributor,'Running','Opening fresh source session',now()))
        threading.Thread(target=collect,args=(jid,state,district,distributor,bool(data.get('resume'))),daemon=True).start()
    return jsonify(id=jid)
@app.get('/api/jobs')
def jobs():
    with db() as c:row=c.execute('SELECT * FROM jobs ORDER BY started DESC LIMIT 1').fetchone()
    return jsonify(dict(row) if row else None)
@app.post('/api/stop')
def cancel():
    stop.set()
    if active:update_job(active,status='Pausing',message='User requested pause; waiting for current request')
    return jsonify(ok=True)
@app.get('/api/export')
def export():
    rows=filtered();wb=Workbook();ws=wb.active;ws.title='Cylinder Prices'
    ws.append(['State','District','Distributor','Distributor Code','14.2 kg INR','Standard 19 kg INR','Status','Checked At IST','Error','Source'])
    for r in rows:ws.append([r['state_name'],r['district_name'],r['name'],r['code'],r['p14'] if r['p14'] is not None else 'Unavailable',r['p19'] if r['p19'] is not None else 'Unavailable',r['status'],r['checked'] or 'Unavailable',r['error'],URL])
    cover=wb.create_sheet('District Coverage');cover.append(['District','Listing status','Listed distributors','Complete prices','Listing checked IST','Error'])
    for r in coverage().get_json():cover.append([r['name'],r['status'],r['listed'],r['complete'] or 0,r['checked'] or 'Unavailable',r['error']])
    info=wb.create_sheet('Read Me');info.append(['Prices','Standard filled cylinders. Unavailable means no verified price from the latest attempt.']);info.append(['Time','Checked At is collection time, not source effective date.']);info.append(['Scope','Price sheet follows selected state, district, distributor and search; coverage follows state/district.']);info.append(['Completeness','Check coverage and row statuses. No rows does not mean no distributors exist.'])
    for sheet in wb:
        sheet.freeze_panes='A2';sheet.auto_filter.ref=sheet.dimensions
        for cell in sheet[1]:cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='173F63')
        for row in sheet:
            for cell in row:
                if isinstance(cell.value,str):cell.data_type='s'
        for col in sheet.columns:sheet.column_dimensions[col[0].column_letter].width=min(65,max(18,max(len(str(c.value or '')) for c in col)+2))
    for row in ws.iter_rows(min_row=2):
        for cell in row[4:6]:cell.number_format='#,##0.00'
    out=io.BytesIO();wb.save(out);out.seek(0)
    return send_file(out,as_attachment=True,download_name='Cylinder_Prices_'+datetime.now(IST).strftime('%Y-%m-%d_%H%M')+'.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

init()
if __name__=='__main__':
    from waitress import serve
    print('Open http://127.0.0.1:5500 — keep this window open')
    serve(app,host='127.0.0.1',port=int(os.getenv('PORT','5500')),threads=8)
