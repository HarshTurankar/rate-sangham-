"""End-to-end smoke test of a running RateSangam instance (Postgres backend)."""
import re, sys, time, requests

BASE = sys.argv[1]
XLSX = sys.argv[2]
s = requests.Session()

def check(label, cond, extra=''):
    print(('PASS ' if cond else 'FAIL ') + label, extra)
    if not cond:
        global failed
        failed = True

failed = False
r = s.get(BASE + '/login')
tok = re.search(r'name="csrf_token" value="([^"]+)"', r.text).group(1)
r = s.post(BASE + '/login', data={'csrf_token': tok, 'username': 'admin', 'password': 'wrong-password-x'})
check('wrong password rejected', 'Sign in' in r.text and r.url.endswith('/login'))
r = s.post(BASE + '/login', data={'csrf_token': tok, 'username': 'admin', 'password': 'TestPass#2026xy'})
check('login works', r.ok and '/list/' in r.url, r.url)

page = s.get(BASE + '/list/').text
csrf = re.search(r'csrf_token\(\)\|tojson|"([A-Za-z0-9_\-]{30,})"', page)
csrf = re.findall(r'"([A-Za-z0-9_\-]{40,})"', page)[0]
H = {'X-CSRF-Token': csrf}

r = s.post(BASE + '/list/api/import', headers={}, files={'file': ('m.xlsx', open(XLSX, 'rb'))})
check('POST without CSRF refused', r.status_code == 400)
r = s.post(BASE + '/list/api/import', headers=H, files={'file': ('master.xlsx', open(XLSX, 'rb'))})
check('Excel import into Postgres', r.ok, r.text[:200])
time.sleep(3)
r = s.post(BASE + '/list/api/stop', headers=H)
check('pause collection', r.ok, r.text[:120])
time.sleep(2)
p = s.get(BASE + '/list/api/prices').json()
rows = p if isinstance(p, list) else p.get('rows', p)
check('prices list readable', bool(rows), f'{len(rows)} rows')
check('states list', s.get(BASE + '/list/api/states').ok)
check('jobs list', s.get(BASE + '/list/api/jobs').ok, s.get(BASE + '/list/api/jobs').text[:160])
r = s.get(BASE + '/list/api/export')
check('Global View Excel export', r.ok and r.content[:2] == b'PK', f'{len(r.content)} bytes')
r = s.get(BASE + '/state/api/states')
check('State View states', r.ok, r.text[:100])
r = s.get(BASE + '/state/api/export')
check('State View export', r.ok and r.content[:2] == b'PK')
r = s.get(BASE + '/admin/users')
check('admin users page', r.ok)
atok = re.findall(r'name="csrf_token" value="([^"]+)"', r.text)[0]
r = s.post(BASE + '/admin/users/create', data={'csrf_token': atok, 'username': 'emp.one', 'password': 'Employee#2026ab', 'role': 'user'})
check('create employee account', r.ok and 'emp.one' in s.get(BASE + '/admin/users').text)

e = requests.Session()
t2 = re.search(r'name="csrf_token" value="([^"]+)"', e.get(BASE + '/login').text).group(1)
e.post(BASE + '/login', data={'csrf_token': t2, 'username': 'emp.one', 'password': 'Employee#2026ab'})
check('employee can sign in', '/login' not in e.get(BASE + '/list/').url)
check('employee blocked from admin', e.get(BASE + '/admin/users', allow_redirects=False).status_code in (302, 403))
anon = requests.get(BASE + '/list/api/prices', allow_redirects=False)
check('anonymous API blocked', anon.status_code in (302, 401, 403))
print('RESULT', 'FAILED' if failed else 'ALL PASSED')
