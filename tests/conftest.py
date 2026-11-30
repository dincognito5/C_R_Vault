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

os.environ.setdefault("SECRET_KEY", "test-" + "x" * 64)
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("UPLOAD_DIR", tempfile.mkdtemp(prefix="crvault-test-uploads-"))
os.environ.setdefault("TRUSTED_PROXIES", "")
