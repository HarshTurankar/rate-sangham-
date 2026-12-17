"""Safely copy RateSangam SQLite data into PostgreSQL.

Stop the old RateSangam server before running this migration. By default the
script refuses to overwrite non-empty PostgreSQL tables. Pass --replace only
after taking a PostgreSQL backup and reviewing the target database.
"""
import argparse
import os
import sqlite3
import tempfile
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

def snapshot_sqlite(source_path, snapshot_path):
    source = sqlite3.connect(str(source_path), timeout=30)
    try:
        with sqlite3.connect(str(snapshot_path)) as target:
            source.backup(target)
    finally:
        source.close()

def table_names(conn):
    return [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]

def migrate_one(mode, source_path, replace=False):
    if mode == 'list':
        import list_app as module
        tables = ['targets', 'history', 'jobs', 'job_scope']
    else:
        import state_app as module
        tables = ['states', 'districts', 'prices', 'history', 'jobs']

    if not source_path.exists():
        print(f"SKIP {mode}: source database not found: {source_path}")
        return
    with tempfile.TemporaryDirectory(prefix='ratesangam-migration-') as td:
        snapshot = Path(td) / source_path.name
        snapshot_sqlite(source_path, snapshot)
        src = sqlite3.connect(str(snapshot))
        src.row_factory = sqlite3.Row
        try:
            with module.db() as dst:
                available = set(table_names(src))
                counts = {}
                for table in tables:
                    if table not in available:
                        continue
                    counts[table] = src.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                    current = dst.execute(f'SELECT COUNT(*) AS n FROM "{table}"').fetchone()['n']
                    if current and not replace:
                        raise RuntimeError(f"Target {mode}.{table} already contains {current} rows. Stop and back up PostgreSQL; use --replace only if overwrite is intended.")
                if replace:
                    for table in reversed(tables):
                        if table in available:
                            dst.execute(f'DELETE FROM "{table}"')
                for table in tables:
                    if table not in available:
                        continue
                    columns = [row[1] for row in src.execute(f'PRAGMA table_info("{table}")')]
                    if not columns:
                        continue
                    col_sql = ','.join(f'"{c}"' for c in columns)
                    marks = ','.join(['?'] * len(columns))
                    rows = src.execute(f'SELECT {col_sql} FROM "{table}"').fetchall()
                    if rows:
                        dst.executemany(f'INSERT INTO "{table}" ({col_sql}) VALUES ({marks})',
                                        [tuple(row[c] for c in columns) for row in rows])
                    print(f"Imported {mode}.{table}: {len(rows)} rows")
                for table in tables:
                    if table not in available:
                        continue
                    id_columns = [r for r in src.execute(f'PRAGMA table_info("{table}")') if r[1] == 'id']
                    if not id_columns or str(id_columns[0][2]).upper() != 'INTEGER' or not id_columns[0][5]:
                        continue
                    qualified = ('list_mode' if mode == 'list' else 'state_mode') + '.' + table
                    dst.execute(
                        "SELECT setval(pg_get_serial_sequence(%s, 'id'), GREATEST(COALESCE((SELECT MAX(id) FROM " + table + "), 1), 1), EXISTS(SELECT 1 FROM " + table + "))",
                        (qualified,)
                    )
        finally:
            src.close()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sqlite_data_dir', nargs='?', default=str(Path(__file__).resolve().parent / 'data'),
                        help='Folder containing listed_prices.sqlite3 and prices.sqlite3')
    parser.add_argument('--replace', action='store_true',
                        help='Replace target tables; use only after a PostgreSQL backup')
    args = parser.parse_args()
    if not os.getenv('RATESANGAM_DATABASE_URL'):
        raise SystemExit('Set RATESANGAM_DATABASE_URL in .env before migration.')
    if args.replace:
        print('WARNING: --replace deletes target rows before copying. Confirm you backed up PostgreSQL.')
        confirm = input('Type REPLACE to continue: ')
        if confirm != 'REPLACE':
            raise SystemExit('Cancelled.')
    folder = Path(args.sqlite_data_dir)
    source_files = [folder / 'listed_prices.sqlite3', folder / 'prices.sqlite3']
    missing = [str(path) for path in source_files if not path.exists()]
    if missing:
        raise SystemExit('SQLite source database(s) not found; no data copied. Check the old project data folder: ' + ', '.join(missing))

    # Preflight both target schemas before copying either mode, avoiding a half-migration.
    import list_app as list_module
    import state_app as state_module
    for mode, module, tables in (
        ('list', list_module, ['targets', 'history', 'jobs', 'job_scope']),
        ('state', state_module, ['states', 'districts', 'prices', 'history', 'jobs']),
    ):
        with module.db() as target:
            populated = []
            for table in tables:
                count = target.execute(f'SELECT COUNT(*) AS n FROM "{table}"').fetchone()['n']
                if count:
                    populated.append(f'{table}={count}')
            if populated and not args.replace:
                raise SystemExit(f'Target schema {mode}_mode is not empty ({", ".join(populated)}). No data copied. Back up PostgreSQL and use --replace only if replacement is intended.')
    migrate_one('list', source_files[0], args.replace)
    migrate_one('state', source_files[1], args.replace)
    print('Migration finished. Verify row counts and sample prices in both views before using the system.')

if __name__ == '__main__':
    main()
