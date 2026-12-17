"""Run RateSangam's own test_dual / test_recovery suites against a real PostgreSQL database
instead of SQLite, to exercise the code path Render will use."""
import os, sys, unittest
SRC, PG_URL = sys.argv[1], sys.argv[2]
sys.path.insert(0, SRC)
os.chdir(SRC)
import test_support  # sets test credentials + SQLite overrides
for k in ('RATESANGAM_LIST_DB', 'RATESANGAM_STATE_DB'):
    os.environ.pop(k, None)          # remove the SQLite-forcing overrides
os.environ['RATESANGAM_DATABASE_URL'] = PG_URL
import psycopg

def reset_db():
    with psycopg.connect(PG_URL, autocommit=True) as c:
        for schema in ('list_mode', 'state_mode'):
            c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    import db_backend
    db_backend._READY_SCHEMAS.clear()

import test_dual, test_recovery
for mod in (test_dual, test_recovery):
    for name in dir(mod):
        cls = getattr(mod, name)
        if isinstance(cls, type) and issubclass(cls, unittest.TestCase):
            orig = cls.setUp
            def setUp(self, _orig=orig):
                reset_db()
                _orig(self)
                import list_app, state_app
                list_app.init(); state_app.init()
            cls.setUp = setUp

suite = unittest.TestSuite()
loader = unittest.defaultTestLoader
for mod in (test_dual, test_recovery):
    suite.addTests(loader.loadTestsFromModule(mod))
res = unittest.TextTestRunner(verbosity=1).run(suite)
sys.exit(0 if res.wasSuccessful() else 1)
