"""User account storage for RateSangam (local SQLite or PostgreSQL)."""
import os
import sqlite3
from pathlib import Path
from datetime import datetime, timezone, timedelta
from werkzeug.security import check_password_hash, generate_password_hash

BASE = Path(__file__).resolve().parent

def _connect():
    url = os.getenv('RATESANGAM_DATABASE_URL', '').strip()
    if url:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError('PostgreSQL support requires psycopg. Install requirements.txt first.') from exc
        conn = psycopg.connect(url, row_factory=dict_row)
        conn.execute('CREATE SCHEMA IF NOT EXISTS auth_mode')
        conn.execute('SET search_path TO auth_mode, public')
        return conn, True
    data_dir = Path(os.getenv('RATESANGAM_DATA_DIR', str(BASE / 'data')))
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(data_dir / 'users.sqlite3'), timeout=30)
    conn.row_factory = sqlite3.Row
    return conn, False

def _sql(sql, pg):
    return sql.replace('?', '%s') if pg else sql

def init_user_store():
    conn, pg = _connect()
    try:
        if pg:
            conn.execute('''CREATE TABLE IF NOT EXISTS users (
                id BIGSERIAL PRIMARY KEY, username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','user')),
                active BOOLEAN NOT NULL DEFAULT TRUE,
                access_global BOOLEAN NOT NULL DEFAULT TRUE,
                access_state BOOLEAN NOT NULL DEFAULT TRUE,
                can_collect BOOLEAN NOT NULL DEFAULT TRUE,
                last_login_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        else:
            conn.execute('''CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','user')),
                active INTEGER NOT NULL DEFAULT 1,
                access_global INTEGER NOT NULL DEFAULT 1,
                access_state INTEGER NOT NULL DEFAULT 1,
                can_collect INTEGER NOT NULL DEFAULT 1,
                last_login_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        # Upgrade account databases created by earlier versions without deleting any rows.
        if pg:
            conn.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS access_global BOOLEAN NOT NULL DEFAULT TRUE')
            conn.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS access_state BOOLEAN NOT NULL DEFAULT TRUE')
            conn.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS can_collect BOOLEAN NOT NULL DEFAULT TRUE')
            conn.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ')
        else:
            existing = {row['name'] for row in conn.execute('PRAGMA table_info(users)').fetchall()}
            for name, definition in [('access_global', 'INTEGER NOT NULL DEFAULT 1'), ('access_state', 'INTEGER NOT NULL DEFAULT 1'), ('can_collect', 'INTEGER NOT NULL DEFAULT 1'), ('last_login_at', 'TEXT')]:
                if name not in existing:
                    conn.execute(f'ALTER TABLE users ADD COLUMN {name} {definition}')
        conn.commit()
    finally:
        conn.close()
    # Bootstrap the configured administrator only when the username is not already present.
    username = os.getenv('RATESANGAM_ADMIN_USERNAME', '').strip()
    password = os.getenv('RATESANGAM_ADMIN_PASSWORD', '')
    if username and password and get_user_by_username(username) is None:
        create_user(username, password, 'admin')

def get_user_by_username(username):
    conn, pg = _connect()
    try:
        row = conn.execute(_sql('SELECT * FROM users WHERE username = ?', pg), (username,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def get_user(user_id):
    conn, pg = _connect()
    try:
        row = conn.execute(_sql('SELECT * FROM users WHERE id = ?', pg), (user_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def list_users():
    conn, pg = _connect()
    try:
        rows = conn.execute('SELECT id, username, role, active, access_global, access_state, can_collect, last_login_at, created_at, updated_at FROM users ORDER BY username').fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()

def create_user(username, password, role='user'):
    username = username.strip()
    if len(username) < 3 or len(username) > 80:
        raise ValueError('Username must be between 3 and 80 characters.')
    if not all(c.isalnum() or c in '._-' for c in username):
        raise ValueError('Username may contain letters, numbers, dots, underscores, and hyphens only.')
    if len(password) < 12:
        raise ValueError('Password must be at least 12 characters.')
    if role not in ('admin', 'user'):
        raise ValueError('Choose a valid role.')
    conn, pg = _connect()
    try:
        conn.execute(_sql('INSERT INTO users (username, password_hash, role, active) VALUES (?, ?, ?, ?)', pg),
                     (username, generate_password_hash(password), role, True if pg else 1))
        conn.commit()
    except Exception as exc:
        conn.rollback()
        if 'unique' in str(exc).lower() or 'duplicate' in str(exc).lower():
            raise ValueError('That username already exists.') from exc
        raise
    finally:
        conn.close()

def verify_login(username, password):
    user = get_user_by_username(username.strip())
    if not user or not user.get('active') or not check_password_hash(user['password_hash'], password):
        return None
    return user

def set_password(user_id, password):
    if len(password) < 12:
        raise ValueError('Password must be at least 12 characters.')
    conn, pg = _connect()
    try:
        cur = conn.execute(_sql("UPDATE users SET password_hash = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", pg),
                           (generate_password_hash(password), user_id))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()

def set_active(user_id, active):
    conn, pg = _connect()
    try:
        cur = conn.execute(_sql('UPDATE users SET active = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?', pg),
                           (bool(active) if pg else int(bool(active)), user_id))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()

def mark_login(user_id):
    """Record the most recent successful login in India Standard Time."""
    conn, pg = _connect()
    try:
        now_ist = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        cur = conn.execute(_sql('UPDATE users SET last_login_at = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND active = ?', pg),
                           (now_ist, user_id, True if pg else 1))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()

def update_permissions(user_id, access_global, access_state, can_collect):
    conn, pg = _connect()
    try:
        vals = (bool(access_global) if pg else int(bool(access_global)),
                bool(access_state) if pg else int(bool(access_state)),
                bool(can_collect) if pg else int(bool(can_collect)), user_id)
        cur = conn.execute(_sql('UPDATE users SET access_global = ?, access_state = ?, can_collect = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?', pg), vals)
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()

def active_admin_count():
    conn, pg = _connect()
    try:
        row = conn.execute("SELECT COUNT(*) AS n FROM users WHERE role='admin' AND active = ?", (True if pg else 1,)).fetchone()
        return int(row['n'])
    finally:
        conn.close()
