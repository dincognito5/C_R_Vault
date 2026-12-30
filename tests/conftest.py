"""
Shared test setup for C&R Vault.

The application reads its configuration from environment variables at import
time (SECRET_KEY is mandatory, the database URL, the upload directory), so
they are set here before any test imports app.main. Tests run from the
project root so the relative "app/static" and "app/templates" paths resolve.

These tests need no database server and no WeasyPrint: they exercise the
security helpers, the report HTML (WeasyPrint's fallback path) and the
Jinja templates directly.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="crvault-test-"))

os.environ.setdefault("SECRET_KEY", "test-" + "x" * 64)
# A file, not ":memory:", so every connection sees the same database.
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(_TMP / 'test.db').as_posix()}")
os.environ.setdefault("UPLOAD_DIR", str(_TMP / "uploads"))
os.environ.setdefault("TRUSTED_PROXIES", "")
os.environ.setdefault("BACKUP_DIR", str(_TMP / "backups"))
os.environ.setdefault("BACKUP_LOCATIONS_DIR", str(_TMP / "locations"))
os.environ["BACKUP_SCHEDULER"] = "off"
os.environ.setdefault("ADMIN_USERNAME", "admin")
os.environ.setdefault("ADMIN_PASSWORD", "test-admin-password-123")

import pytest  # noqa: E402

# Headers a browser sends on a same-site form submission (needed since the
# CSRF Origin check): the request comes from a page on this same server.
BROWSER = {"Origin": "http://testserver"}


@pytest.fixture(scope="session")
def app_client():
    """A TestClient running the real app (lifespan included) on the test DB."""
    from fastapi.testclient import TestClient
    import app.main as main
    with TestClient(main.app, base_url="http://testserver", headers=BROWSER) as client:
        yield client


@pytest.fixture
def login(app_client):
    """Return a function that signs a fresh client in and returns it.

    Depends on app_client so the app has started (tables and admin exist)
    even when a test file runs on its own.
    """
    from fastapi.testclient import TestClient
    import app.main as main

    def _login(username="admin", password=os.environ["ADMIN_PASSWORD"]):
        main._login_attempts.clear()
        c = TestClient(main.app, base_url="http://testserver", headers=BROWSER)
        r = c.post("/login", data={"username": username, "password": password},
                   follow_redirects=False)
        assert r.status_code == 302, (r.status_code, r.text[:200])
        return c
    return _login
