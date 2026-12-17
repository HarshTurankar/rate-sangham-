'''RateSangam entry point: login security, CSRF protection, and two collection modes.'''
import os
import threading
import time
import secrets
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from dotenv import load_dotenv
load_dotenv()

from flask import Flask, redirect, jsonify, request, g, session, render_template_string
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.security import check_password_hash, generate_password_hash
from waitress import serve
import auth_store
import list_app
import state_app

root = Flask(__name__)
root.secret_key = os.getenv('RATESANGAM_SECRET_KEY') or 'test-only-not-for-deployment'
cookie_secure = os.getenv('RATESANGAM_COOKIE_SECURE', 'auto').lower()
root.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=(cookie_secure in ('1', 'true', 'yes') or
                           (cookie_secure == 'auto' and bool(os.getenv('RENDER')))),
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
for mode_app in (list_app.app, state_app.app):
    mode_app.secret_key = root.secret_key
    mode_app.config.update(root.config)
    mode_app.permanent_session_lifetime = root.permanent_session_lifetime

_ADMIN_USERNAME = os.getenv('RATESANGAM_ADMIN_USERNAME', '')
_ADMIN_PASSWORD = os.getenv('RATESANGAM_ADMIN_PASSWORD', '')
_ADMIN_PASSWORD_HASH = generate_password_hash(_ADMIN_PASSWORD) if _ADMIN_PASSWORD else None
_attempts = defaultdict(list)
_attempt_lock = threading.Lock()
MAX_ATTEMPTS = 5
WINDOW_SECONDS = 900
IST = timezone(timedelta(hours=5, minutes=30))

def validate_security_config():
    secret = os.getenv('RATESANGAM_SECRET_KEY', '')
    if len(secret) < 32 or 'change_me' in secret.lower():
        raise RuntimeError('Security setup required: set RATESANGAM_SECRET_KEY (at least 32 characters) in .env')
    if not _ADMIN_USERNAME or not _ADMIN_PASSWORD or len(_ADMIN_PASSWORD) < 12 or 'change_me' in _ADMIN_PASSWORD.lower():
        raise RuntimeError('Security setup required: set RATESANGAM_ADMIN_USERNAME and a RATESANGAM_ADMIN_PASSWORD of at least 12 characters in .env')
    if _ADMIN_PASSWORD.lower() in ('changemeplease', 'change-me', 'password123'):
        raise RuntimeError('Choose a unique admin password before starting RateSangam')
    if os.getenv('RENDER') and not os.getenv('RATESANGAM_DATABASE_URL'):
        raise RuntimeError('PostgreSQL is required on Render. Configure RATESANGAM_DATABASE_URL before starting.')

validate_security_config()
auth_store.init_user_store()

def csrf_token():
    token = session.get('_csrf')
    if not token:
        token = secrets.token_urlsafe(32)
        session['_csrf'] = token
    return token

for flask_app in (root, list_app.app, state_app.app):
    flask_app.jinja_env.globals['csrf_token'] = csrf_token

    @flask_app.after_request
    def add_security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'DENY')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        if os.getenv('RENDER') or request.is_secure:
            response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
        return response

LOGIN_HTML = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in · RateSangam</title><style>
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f1f5f9;color:#15283b;font:16px system-ui,-apple-system,"Segoe UI",sans-serif}
.card{width:min(92vw,420px);background:white;border:1px solid #dbe4ed;border-radius:18px;padding:30px;box-shadow:0 16px 48px #10263b12}
.brand{font-size:29px;font-weight:800;letter-spacing:-1px}.brand span{color:#087e8b}.sub{color:#607286;margin:4px 0 24px}
label{display:block;font-weight:650;margin:16px 0 6px}input{width:100%;padding:12px;border:1px solid #b9c7d6;border-radius:9px;font:inherit}button{width:100%;margin-top:22px;padding:12px;border:0;border-radius:9px;background:#173f63;color:white;font:inherit;font-weight:700;cursor:pointer}
.error{background:#fff0f0;color:#9a2525;padding:10px;border-radius:8px}.hint{font-size:12px;color:#687b8e;margin-top:20px}
</style></head><body><main class="card"><div class="brand">Rate<span>Sangam</span></div><p class="sub">Company LPG rate monitoring · Sign in</p>
{% if error %}<p class="error" role="alert">{{ error }}</p>{% endif %}
<form method="post" action="/login"><input type="hidden" name="csrf_token" value="{{ csrf_token }}">
<label for="username">Username</label><input id="username" name="username" autocomplete="username" required autofocus>
<label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password" required>
<button type="submit">Sign in securely</button></form><p class="hint">Access is restricted to authorized users. Contact your system administrator if you need access.</p></main></body></html>'''

@root.get('/healthz')
def healthz():
    return {'ok': True, 'service': 'RateSangam'}, 200

@root.get('/')
def home():
    return redirect('/list/' if session.get('authenticated') else '/login')

@root.route('/login', methods=['GET', 'POST'])
def login():
    if session.get('authenticated'):
        return redirect('/list/')
    error = None
    if request.method == 'POST':
        token = session.get('_csrf')
        if not token or not secrets.compare_digest(token, request.form.get('csrf_token', '')):
            error = 'Your session expired. Refresh the page and try again.'
        else:
            ip = request.remote_addr or 'unknown'
            now = time.time()
            with _attempt_lock:
                _attempts[ip] = [t for t in _attempts[ip] if now - t < WINDOW_SECONDS]
                blocked = len(_attempts[ip]) >= MAX_ATTEMPTS
            username = request.form.get('username', '')
            password = request.form.get('password', '')
            user = None if blocked else auth_store.verify_login(username, password)
            if blocked:
                error = 'Too many sign-in attempts. Wait 15 minutes before trying again.'
            elif user:
                with _attempt_lock:
                    _attempts[ip] = []
                session.clear()
                session['authenticated'] = True
                session['user_id'] = user['id']
                session['username'] = user['username']
                session['role'] = user['role']
                session['can_collect'] = bool(user.get('can_collect', True))
                session['access_global'] = bool(user.get('access_global', True))
                session['access_state'] = bool(user.get('access_state', True))
                session['login_at'] = datetime.now(IST).strftime('%d %b %Y, %I:%M:%S %p IST')
                auth_store.mark_login(user['id'])
                session.permanent = True
                csrf_token()
                target = request.args.get('next', '/list/')
                if not target.startswith('/') or target.startswith('//') or urlparse(target).netloc:
                    target = '/list/'
                return redirect(target)
            else:
                with _attempt_lock:
                    _attempts[ip].append(now)
                error = 'Invalid username or password.'
    return render_template_string(LOGIN_HTML, error=error, csrf_token=csrf_token())

USER_ADMIN_HTML = """<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>RateSangam · User Management</title><style>
*{box-sizing:border-box}body{font:15px system-ui,sans-serif;background:#f3f6fa;color:#1b2b3a;margin:0}.top{background:#143c60;color:white;padding:20px max(18px,calc((100% - 1120px)/2));border-bottom:4px solid #ed8b23}.brand{font-size:25px;font-weight:800}.brand span{color:#ed8b23}.session{margin-top:7px;color:#e3edf5;font-size:13px}.nav{display:flex;gap:8px;flex-wrap:wrap;background:white;padding:12px max(18px,calc((100% - 1120px)/2));border-bottom:1px solid #dce5ee}.nav a{padding:9px 12px;text-decoration:none;color:#184c77;border-radius:7px;font-weight:650}.nav a.active,.nav a:hover{background:#eaf1f7}.wrap{max-width:1120px;margin:26px auto;padding:0 18px}.card{background:white;border:1px solid #dce5ee;border-radius:14px;padding:20px;margin:16px 0}.row{display:flex;gap:12px;flex-wrap:wrap;align-items:end}label{display:block;font-weight:650;margin:8px 0 5px}input,select{padding:10px;border:1px solid #bdcbd8;border-radius:7px;font:inherit}button{background:#173f63;color:white;border:0;border-radius:7px;padding:10px 14px;cursor:pointer}table{width:100%;border-collapse:collapse}th,td{text-align:left;border-bottom:1px solid #e5ebf1;padding:10px;vertical-align:top}small,.muted{color:#637589}.msg{background:#e7f7ed;padding:10px;border-radius:8px}.err{background:#fff0f0;padding:10px;border-radius:8px}.actions form{display:inline-block;margin:2px}.logout{margin-left:auto}.logout button{background:#fff;color:#184c77;border:1px solid #bdcbd8}.nowrap{white-space:nowrap}@media(max-width:650px){.wrap{margin:16px auto}.card{padding:14px}}
</style></head><body><header class=\"top\"><div class=\"brand\">Rate<span>Sangam</span></div><div class=\"session\">Logged in: <b>{{ username }}</b> · Role: <b>Administrator</b> · Login time: <b>{{ login_at }}</b></div></header><nav class=\"nav\"><a href=\"/list/\">Global View</a><a href=\"/state/\">State View</a><a class=\"active\" href=\"/admin/users\">User Management</a><a href=\"/admin/access\">Access & Permissions</a><form class=\"logout\" method=\"post\" action=\"/logout\"><input type=\"hidden\" name=\"csrf_token\" value=\"{{ csrf_token }}\"><button type=\"submit\">Sign out</button></form></nav><main class=\"wrap\"><h1>User Management</h1><p class=\"muted\">Create and maintain individual employee and administrator accounts. Rate data remains shared across authorized users.</p>
{% if message %}<p class=\"msg\">{{ message }}</p>{% endif %}{% if error %}<p class=\"err\">{{ error }}</p>{% endif %}<section class=\"card\"><h2>Create account</h2><form method=\"post\" action=\"/admin/users/create\"><input type=\"hidden\" name=\"csrf_token\" value=\"{{ csrf_token }}\"><div class=\"row\"><div><label>Username</label><input name=\"username\" required minlength=\"3\" maxlength=\"80\" pattern=\"[A-Za-z0-9._-]+\"></div><div><label>Temporary password (12+ characters)</label><input name=\"password\" type=\"password\" required minlength=\"12\" autocomplete=\"new-password\"></div><div><label>Role</label><select name=\"role\"><option value=\"user\">Employee</option><option value=\"admin\">Administrator</option></select></div><button type=\"submit\">Create account</button></div><small>Passwords are stored as secure hashes. Share temporary passwords privately.</small></form></section>
<section class=\"card\"><h2>Existing accounts</h2><div style=\"overflow-x:auto\"><table><thead><tr><th>Username</th><th>Role</th><th>Status</th><th>Created</th><th>Last login (IST)</th><th>Actions</th></tr></thead><tbody>{% for u in users %}<tr><td>{{ u.username }}</td><td>{{ 'Administrator' if u.role == 'admin' else 'Employee' }}</td><td>{{ 'Active' if u.active else 'Disabled' }}</td><td>{{ u.created_at }}</td><td>{{ u.last_login_at or 'Never' }}</td><td class=\"actions\"><form method=\"post\" action=\"/admin/users/password\"><input type=\"hidden\" name=\"csrf_token\" value=\"{{ csrf_token }}\"><input type=\"hidden\" name=\"user_id\" value=\"{{ u.id }}\"><input name=\"password\" type=\"password\" required minlength=\"12\" placeholder=\"New password\" aria-label=\"New password\"><button>Reset password</button></form><form method=\"post\" action=\"/admin/users/status\"><input type=\"hidden\" name=\"csrf_token\" value=\"{{ csrf_token }}\"><input type=\"hidden\" name=\"user_id\" value=\"{{ u.id }}\"><input type=\"hidden\" name=\"active\" value=\"{{ '0' if u.active else '1' }}\"><button>{{ 'Disable' if u.active else 'Enable' }}</button></form></td></tr>{% else %}<tr><td colspan=\"6\">No accounts.</td></tr>{% endfor %}</tbody></table></div></section></main></body></html>"""

ACCESS_HTML = """<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>RateSangam · Access & Permissions</title><style>
*{box-sizing:border-box}body{font:15px system-ui,sans-serif;background:#f3f6fa;color:#1b2b3a;margin:0}.top{background:#143c60;color:white;padding:20px max(18px,calc((100% - 1120px)/2));border-bottom:4px solid #ed8b23}.brand{font-size:25px;font-weight:800}.brand span{color:#ed8b23}.session{margin-top:7px;color:#e3edf5;font-size:13px}.nav{display:flex;gap:8px;flex-wrap:wrap;background:white;padding:12px max(18px,calc((100% - 1120px)/2));border-bottom:1px solid #dce5ee}.nav a{padding:9px 12px;text-decoration:none;color:#184c77;border-radius:7px;font-weight:650}.nav a.active,.nav a:hover{background:#eaf1f7}.wrap{max-width:1120px;margin:26px auto;padding:0 18px}.card{background:white;border:1px solid #dce5ee;border-radius:14px;padding:20px;margin:16px 0}table{width:100%;border-collapse:collapse}th,td{text-align:left;border-bottom:1px solid #e5ebf1;padding:12px;vertical-align:middle}button{background:#173f63;color:white;border:0;border-radius:7px;padding:10px 14px;cursor:pointer}.muted{color:#637589}.msg{background:#e7f7ed;padding:10px;border-radius:8px}.err{background:#fff0f0;padding:10px;border-radius:8px}.perm{white-space:nowrap}.perm input{width:18px;height:18px;vertical-align:middle}.logout{margin-left:auto}.logout button{background:#fff;color:#184c77;border:1px solid #bdcbd8}@media(max-width:650px){.wrap{margin:16px auto}.card{padding:14px}}
</style></head><body><header class=\"top\"><div class=\"brand\">Rate<span>Sangam</span></div><div class=\"session\">Logged in: <b>{{ username }}</b> · Role: <b>Administrator</b> · Login time: <b>{{ login_at }}</b></div></header><nav class=\"nav\"><a href=\"/list/\">Global View</a><a href=\"/state/\">State View</a><a href=\"/admin/users\">User Management</a><a class=\"active\" href=\"/admin/access\">Access & Permissions</a><form class=\"logout\" method=\"post\" action=\"/logout\"><input type=\"hidden\" name=\"csrf_token\" value=\"{{ csrf_token }}\"><button type=\"submit\">Sign out</button></form></nav><main class=\"wrap\"><h1>Access & Permissions</h1><p class=\"muted\">Control each employee's access to Global View, State View, and data-changing actions. Administrators always retain full access.</p>{% if message %}<p class=\"msg\">{{ message }}</p>{% endif %}{% if error %}<p class=\"err\">{{ error }}</p>{% endif %}<section class=\"card\"><div style=\"overflow-x:auto\"><table><thead><tr><th>User</th><th>Role / status</th><th>Global View</th><th>State View</th><th>Collect / modify data</th><th>Save</th></tr></thead><tbody>{% for u in users %}<tr><td><form id=\"perm{{ u.id }}\" method=\"post\" action=\"/admin/access/update\"><input type=\"hidden\" name=\"csrf_token\" value=\"{{ csrf_token }}\"><input type=\"hidden\" name=\"user_id\" value=\"{{ u.id }}\"></form><b>{{ u.username }}</b></td><td>{{ 'Administrator' if u.role == 'admin' else 'Employee' }}<br>{{ 'Active' if u.active else 'Disabled' }}</td>{% if u.role == 'admin' %}<td colspan=\"3\">Full access (administrator)</td><td>Not editable</td>{% else %}<td class=\"perm\"><input form=\"perm{{ u.id }}\" type=\"checkbox\" name=\"access_global\" value=\"1\" {% if u.access_global %}checked{% endif %} aria-label=\"Global View access for {{ u.username }}\"></td><td class=\"perm\"><input form=\"perm{{ u.id }}\" type=\"checkbox\" name=\"access_state\" value=\"1\" {% if u.access_state %}checked{% endif %} aria-label=\"State View access for {{ u.username }}\"></td><td class=\"perm\"><input form=\"perm{{ u.id }}\" type=\"checkbox\" name=\"can_collect\" value=\"1\" {% if u.can_collect %}checked{% endif %} aria-label=\"Collection and data modification for {{ u.username }}\"></td><td><button form=\"perm{{ u.id }}\" type=\"submit\">Save permissions</button></td>{% endif %}</tr>{% else %}<tr><td colspan=\"6\">No accounts.</td></tr>{% endfor %}</tbody></table></div></section></main></body></html>"""

@root.before_request
def refresh_root_session():
    if request.endpoint in ('login', 'healthz') or not session.get('authenticated'):
        return None
    user = auth_store.get_user(session.get('user_id'))
    if not user or not user.get('active'):
        session.clear()
        return redirect('/login')
    session['username'] = user['username']
    session['role'] = user['role']
    session['can_collect'] = bool(user.get('can_collect', True))
    session['access_global'] = bool(user.get('access_global', True))
    session['access_state'] = bool(user.get('access_state', True))
    return None

def admin_required():
    if not session.get('authenticated'):
        return redirect('/login?next=' + request.path)
    user = auth_store.get_user(session.get('user_id'))
    if not user or not user.get('active'):
        session.clear()
        return redirect('/login')
    session['role'] = user['role']
    session['username'] = user['username']
    if user['role'] != 'admin':
        return 'Administrator access required.', 403
    return None

def admin_redirect(kind, message):
    from urllib.parse import urlencode
    return redirect('/admin/users?' + urlencode({kind: message}))

@root.get('/admin/users')
def admin_users():
    denied = admin_required()
    if denied: return denied
    return render_template_string(USER_ADMIN_HTML, username=session.get('username', ''), login_at=session.get('login_at', 'Unknown'), users=auth_store.list_users(), csrf_token=csrf_token(), message=request.args.get('message'), error=request.args.get('error'))

@root.get('/admin/access')
def admin_access():
    denied = admin_required()
    if denied: return denied
    return render_template_string(ACCESS_HTML, username=session.get('username', ''), login_at=session.get('login_at', 'Unknown'), users=auth_store.list_users(), csrf_token=csrf_token(), message=request.args.get('message'), error=request.args.get('error'))

@root.post('/admin/access/update')
def admin_access_update():
    denied = admin_required()
    if denied: return denied
    if not secrets.compare_digest(session.get('_csrf', ''), request.form.get('csrf_token', '')): return 'Invalid or expired security token.', 400
    try:
        uid = int(request.form.get('user_id', ''))
        target = auth_store.get_user(uid)
        if not target: raise ValueError('Account not found.')
        if target['role'] == 'admin': raise ValueError('Administrator permissions are always full access.')
        auth_store.update_permissions(uid, request.form.get('access_global') == '1', request.form.get('access_state') == '1', request.form.get('can_collect') == '1')
    except (ValueError, TypeError) as exc:
        return redirect('/admin/access?error=' + __import__('urllib.parse', fromlist=['quote']).quote(str(exc)))
    return redirect('/admin/access?message=Permissions%20saved.')

@root.post('/admin/users/create')
def admin_create_user():
    denied = admin_required()
    if denied: return denied
    if not secrets.compare_digest(session.get('_csrf', ''), request.form.get('csrf_token', '')): return 'Invalid or expired security token.', 400
    try:
        auth_store.create_user(request.form.get('username', ''), request.form.get('password', ''), request.form.get('role', 'user'))
    except ValueError as exc: return admin_redirect('error', str(exc))
    return admin_redirect('message', 'Account created successfully.')

@root.post('/admin/users/password')
def admin_reset_password():
    denied = admin_required()
    if denied: return denied
    if not secrets.compare_digest(session.get('_csrf', ''), request.form.get('csrf_token', '')): return 'Invalid or expired security token.', 400
    try:
        if not auth_store.set_password(int(request.form.get('user_id', '')), request.form.get('password', '')): raise ValueError('Account not found.')
    except (ValueError, TypeError) as exc: return admin_redirect('error', str(exc))
    return admin_redirect('message', 'Password updated.')

@root.post('/admin/users/status')
def admin_user_status():
    denied = admin_required()
    if denied: return denied
    if not secrets.compare_digest(session.get('_csrf', ''), request.form.get('csrf_token', '')): return 'Invalid or expired security token.', 400
    try:
        uid = int(request.form.get('user_id', ''))
        active = request.form.get('active') == '1'
        target = auth_store.get_user(uid)
        if not target: raise ValueError('Account not found.')
        if not active and uid == session.get('user_id'): raise ValueError('You cannot disable your own account.')
        if not active and target['role'] == 'admin' and target.get('active') and auth_store.active_admin_count() <= 1: raise ValueError('You cannot disable the last active administrator.')
        auth_store.set_active(uid, active)
    except (ValueError, TypeError) as exc: return admin_redirect('error', str(exc))
    return admin_redirect('message', 'Account enabled.' if active else 'Account disabled.')

@root.post('/logout')
def logout():
    token = session.get('_csrf')
    if not token or not secrets.compare_digest(token, request.form.get('csrf_token', '')):
        return 'Invalid or expired session. Please refresh and try again.', 400
    session.clear()
    return redirect('/login')

def auth_guard(flask_app, mode):
    @flask_app.before_request
    def require_login():
        if not session.get('authenticated'):
            if request.path.startswith('/api/'):
                return jsonify(error='Authentication required. Please sign in again.'), 401
            return redirect('/login?next=' + request.path)
        user = auth_store.get_user(session.get('user_id'))
        if not user or not user.get('active'):
            session.clear()
            if request.path.startswith('/api/'):
                return jsonify(error='This account is disabled or no longer exists. Sign in again.'), 401
            return redirect('/login')
        session['username'] = user['username']
        session['role'] = user['role']
        session['can_collect'] = bool(user.get('can_collect', True))
        session['access_global'] = bool(user.get('access_global', True))
        session['access_state'] = bool(user.get('access_state', True))
        if user['role'] != 'admin':
            allowed = user.get('access_global') if mode == 'global' else user.get('access_state')
            if not allowed:
                if request.path.startswith('/api/'):
                    return jsonify(error='Your account does not have permission to access this view.'), 403
                return 'Your account does not have permission to access this view.', 403
            if request.method == 'POST' and not user.get('can_collect'):
                return jsonify(error='Your account can view data but cannot collect or modify it. Contact an administrator.'), 403
        if request.method == 'POST':
            token = session.get('_csrf')
            supplied = request.headers.get('X-CSRF-Token', '')
            if not token or not secrets.compare_digest(token, supplied):
                return jsonify(error='Security token missing or expired. Refresh the page and sign in again.'), 400
        return None

auth_guard(list_app.app, 'global')
auth_guard(state_app.app, 'state')

launch_lock = threading.RLock()
def add_guard(app, other):
    @app.before_request
    def guard():
        if request.method == 'POST' and request.path in ('/api/jobs', '/api/import', '/api/catalog', '/api/districts'):
            launch_lock.acquire()
            g.launch_guard = True
            if other.active:
                return jsonify(error='A collection is running in the other mode. Wait or stop it before starting another.'), 409
    @app.teardown_request
    def release(exc):
        if getattr(g, 'launch_guard', False):
            g.launch_guard = False
            launch_lock.release()

add_guard(list_app.app, state_app)
add_guard(state_app.app, list_app)
application = DispatcherMiddleware(root, {'/list': list_app.app, '/state': state_app.app})

def recover_interrupted():
    import json
    candidates = []
    with list_app.db() as conn:
        job = conn.execute("SELECT * FROM jobs ORDER BY started DESC,id DESC LIMIT 1").fetchone()
        if job and job['status'] == 'Interrupted':
            scope = conn.execute('SELECT ids FROM job_scope WHERE job=?', (job['id'],)).fetchone()
            if scope:
                candidates.append(('list', dict(job), json.loads(scope['ids'])))
    with state_app.db() as conn:
        job = conn.execute("SELECT * FROM jobs ORDER BY started DESC,id DESC LIMIT 1").fetchone()
        if job and job['status'] == 'Interrupted':
            candidates.append(('state', dict(job), None))
    if not candidates:
        return
    mode, job, ids = max(candidates, key=lambda item: item[1]['started'])
    if mode == 'list':
        with list_app.db() as conn:
            wanted = set(ids)
            records = [dict(row) for row in conn.execute('SELECT * FROM targets') if row['id'] in wanted]
        if not records:
            return
        list_app.active = job['id']
        list_app.stop.clear()
        list_app.jobupdate(job['id'], status='Running', finished=None, message='Automatically resuming interrupted collection')
        threading.Thread(target=list_app.collect, args=(job['id'], records, True), daemon=True).start()
    else:
        state_app.active = job['id']
        state_app.stop.clear()
        state_app.update_job(job['id'], status='Running', finished=None, message='Automatically resuming interrupted collection')
        threading.Thread(target=state_app.collect, args=(job['id'], job['state'], job['district'] or '', job['distributor'] or '', True), daemon=True).start()

recover_interrupted()

if __name__ == '__main__':
    validate_security_config()
    print('Open http://127.0.0.1:5500 — sign in with the configured administrator account')
    serve(application, host=os.getenv('HOST', '127.0.0.1'), port=int(os.getenv('PORT', '5500')), threads=8)
