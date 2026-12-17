"""Shared test setup.

Environment is configured before any `app.*` import so the database module
binds to a throwaway directory instead of the live NEXUS data.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

import dotenv
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# Tests must never read the developer's backend/.env (real API keys, Tailscale
# hostnames, NEXUS_COOKIE_SECURE=true, ...). app.main calls load_dotenv() when it
# is imported, so swap in a no-op before any app module loads.
dotenv.load_dotenv = lambda *args, **kwargs: False

_TEST_ROOT = Path(tempfile.mkdtemp(prefix="nexus-tests-"))
os.environ["NEXUS_DB_PATH"] = str(_TEST_ROOT / "nexus.db")
os.environ["NEXUS_BACKUP_DIR"] = str(_TEST_ROOT / "backups")
os.environ["NOTIFICATIONS_ENABLED"] = "false"
os.environ["TRADING_NOTIFICATIONS"] = "false"
os.environ["AUTOMATIONS_ENABLED"] = "false"


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TEST_ROOT, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean_database():
    """Start every test with an empty database and backup folder."""
    from app import db

    for suffix in ("", "-wal", "-shm"):
        Path(f"{db.DB_PATH}{suffix}").unlink(missing_ok=True)

    shutil.rmtree(db.BACKUP_DIR, ignore_errors=True)
    db.BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    yield

    for suffix in ("", "-wal", "-shm"):
        Path(f"{db.DB_PATH}{suffix}").unlink(missing_ok=True)
