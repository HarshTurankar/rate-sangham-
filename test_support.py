"""Isolated temporary databases and credentials for tests; never touch saved user data."""
import os
import tempfile
from pathlib import Path

_TEST_ROOT = tempfile.TemporaryDirectory(prefix="ratesangam-test-bootstrap-")
_TEST_PATH = Path(_TEST_ROOT.name)

# Force test-only configuration before importing application modules. Using
# setdefault here would allow a developer's real DB URL/paths to leak into tests.
os.environ["RATESANGAM_LIST_DB"] = str(_TEST_PATH / "bootstrap-list.db")
os.environ["RATESANGAM_STATE_DB"] = str(_TEST_PATH / "bootstrap-state.db")
os.environ["RATESANGAM_DATA_DIR"] = str(_TEST_PATH / "auth-data")
os.environ["RATESANGAM_DATABASE_URL"] = ""
os.environ["RATESANGAM_SECRET_KEY"] = "test-only-secret-key-that-is-long-enough-for-tests-2026"
os.environ["RATESANGAM_ADMIN_USERNAME"] = "testadmin"
os.environ["RATESANGAM_ADMIN_PASSWORD"] = "test-password-for-local-test-only"
os.environ["RATESANGAM_COOKIE_SECURE"] = "false"
