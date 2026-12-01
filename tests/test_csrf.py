"""
Cross-site request forgery protection (Origin / Referer check).
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import os

import pytest
from fastapi.testclient import TestClient

import app.main as main

CREDS = {"username": "admin", "password": os.environ["ADMIN_PASSWORD"]}


@pytest.fixture
def bare(app_client):
    """A client that sends no Origin header (like a script or another site)."""
    main._login_attempts.clear()
    return TestClient(main.app, base_url="http://testserver")


@pytest.mark.parametrize("headers", [
    {},                                                    # no Origin, no Referer
    {"Origin": "null"},                                    # sandboxed/opaque origin
    {"Origin": "http://evil.example"},                     # another website
    {"Origin": "http://testserver:9999"},                  # same host, other port
    {"Origin": "https://testserver.evil.example"},         # lookalike host
    {"Referer": "http://evil.example/page"},               # foreign referer
])
def test_cross_site_post_is_refused(bare, headers):
    r = bare.post("/login", data=CREDS, headers=headers, follow_redirects=False)
    assert r.status_code == 403
    assert "did not come from a C&R Vault page" in r.text


def test_same_origin_post_is_allowed(bare):
    r = bare.post("/login", data=CREDS, headers={"Origin": "http://testserver"},
                  follow_redirects=False)
    assert r.status_code == 302


def test_same_origin_referer_is_allowed_without_origin(bare):
    r = bare.post("/login", data=CREDS, headers={"Referer": "http://testserver/login"},
                  follow_redirects=False)
    assert r.status_code == 302


def test_signed_in_cross_site_post_cannot_change_data(login):
    c = login()
    r = c.post("/settings/users/new",
               data={"username": "csrf-made", "password": "x" * 12, "role": "admin"},
               headers={"Origin": "http://evil.example"}, follow_redirects=False)
    assert r.status_code == 403
    assert "csrf-made" not in c.get("/settings/users").text


def test_get_requests_are_not_affected(bare):
    assert bare.get("/login").status_code == 200
