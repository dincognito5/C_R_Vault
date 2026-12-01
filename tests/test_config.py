"""
Configuration safety: placeholder secrets must never be accepted.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

from pathlib import Path

import pytest

from app.auth import is_placeholder


def _example_values():
    values = {}
    for line in Path(".env.example").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            values[k] = v
    return values


@pytest.mark.parametrize("key", ["SECRET_KEY", "ADMIN_PASSWORD", "DB_PASSWORD", "DB_APP_PASSWORD"])
def test_env_example_placeholders_are_rejected(key):
    """Whatever .env.example ships as a placeholder must be refused."""
    assert is_placeholder(_example_values()[key])


@pytest.mark.parametrize("value", [
    None, "", "   ", "change_me", "CHANGE_ME_please", "changeme",
    "dev-secret-key-change-in-production",
])
def test_placeholder_values(value):
    assert is_placeholder(value)


@pytest.mark.parametrize("value", [
    "3f7a9c2e8b4d1f6a0e5c3b8d2f9a7e4c1b6d3f8a2e5c9b4d7f1a3e6c0b8d2f9a",
    "correct horse battery staple",
])
def test_real_values_are_accepted(value):
    assert not is_placeholder(value)
