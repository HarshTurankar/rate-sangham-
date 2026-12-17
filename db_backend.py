'''SQLite/PostgreSQL adapter for RateSangam.'''
import os
import re
import sqlite3
import threading

_SCHEMA_LOCK = threading.Lock()
_READY_SCHEMAS = set()

class ClosingSQLiteConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()

class CompatRow(dict):
    '''Row that behaves like sqlite3.Row: access by column name or by position,
    iteration yields values, and dict(row) gives column -> value.'''
    __slots__ = ('_values',)
    def __init__(self, names, values):
        super().__init__(zip(names, values))
        self._values = tuple(values)
    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._values[key]
        return dict.__getitem__(self, key)
    def __iter__(self):
        return iter(self._values)
    def __len__(self):
        return len(self._values)

def compat_row(cursor):
    names = [col.name for col in cursor.description] if cursor.description else []
    return lambda values: CompatRow(names, values)

def _reject_pooled_url(url):
    # The app selects its schema with SET search_path once per connection. Transaction-mode
    # poolers (Neon's "-pooler" hostname, PgBouncer) drop that setting between transactions,
    # which would send queries to the wrong schema. Refuse such URLs with a clear message.
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or '').lower()
    if '-pooler' in host or 'pgbouncer' in host:
        raise RuntimeError(
            'RATESANGAM_DATABASE_URL points to a pooled (transaction-mode) endpoint ('
            + host + '). Use the DIRECT connection string instead: in Neon, open Connect and '
            'turn OFF "Connection pooling" (the hostname must not contain "-pooler").')


class PostgresConnection:
    def __init__(self, url, schema):
        _reject_pooled_url(url)
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError("PostgreSQL support requires psycopg. Run: py -m pip install -r requirements.txt") from exc
        self._conn = psycopg.connect(url, row_factory=compat_row)
        with _SCHEMA_LOCK:
            if (url, schema) not in _READY_SCHEMAS:
                self._conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
                self._conn.commit()
                _READY_SCHEMAS.add((url, schema))
        self._conn.execute(f'SET search_path TO "{schema}", public')

    @staticmethod
    def _sql(sql):
        sql = re.sub(r'\bPRAGMA\s+[^;]+', '', sql, flags=re.I)
        sql = sql.replace('?', '%s')
        sql = re.sub(r'\sLIKE\s', ' ILIKE ', sql, flags=re.I)
        return sql

    def execute(self, sql, params=()):
        cleaned = self._sql(sql)
        if not cleaned.strip():
            return self._conn.cursor()
        return self._conn.execute(cleaned, params)

    def executemany(self, sql, seq):
        return self._conn.cursor().executemany(self._sql(sql), seq)

    def executescript(self, script):
        for statement in script.split(';'):
            statement = statement.strip()
            if not statement or re.match(r'^PRAGMA\b', statement, re.I):
                continue
            statement = re.sub(r'\bINTEGER\s+PRIMARY\s+KEY\b', 'BIGSERIAL PRIMARY KEY', statement, flags=re.I)
            self._conn.execute(self._sql(statement))

    def commit(self): self._conn.commit()
    def rollback(self): self._conn.rollback()
    def close(self): self._conn.close()
    def __enter__(self): return self
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            if exc_type is None: self.commit()
            else: self.rollback()
        finally:
            self.close()
        return False

def connect(mode, sqlite_path):
    env_key = 'RATESANGAM_LIST_DB' if mode == 'list' else 'RATESANGAM_STATE_DB'
    url = os.getenv('RATESANGAM_DATABASE_URL')
    # Explicit per-mode paths are test isolation overrides and force SQLite.
    if url and not os.getenv(env_key):
        schema = 'list_mode' if mode == 'list' else 'state_mode'
        return PostgresConnection(url, schema)
    conn = sqlite3.connect(sqlite_path, timeout=30, factory=ClosingSQLiteConnection)
    conn.row_factory = sqlite3.Row
    if mode == 'state':
        conn.execute('PRAGMA foreign_keys=ON')
    return conn
