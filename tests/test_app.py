"""
Smoke tests that drive the real FastAPI app through its HTTP routes.

They run on SQLite, so they cover the framework wiring (startup/lifespan,
template rendering, login and session cookies) rather than Postgres-specific
queries, which are checked on the dev instance.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import app.main as main


def test_login_page_renders(app_client):
    r = app_client.get("/login")
    assert r.status_code == 200
    assert "<form" in r.text


def test_wrong_password_is_rejected(app_client):
    main._login_attempts.clear()
    r = app_client.post("/login", data={"username": "admin", "password": "nope"},
                        follow_redirects=False)
    assert r.status_code == 401
    main._login_attempts.clear()


def test_unauthenticated_dashboard_redirects_to_login(app_client):
    r = app_client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"].endswith("/login")


def test_admin_can_sign_in_and_load_pages(app_client, login):
    c = login()
    for path in ("/", "/firearms/new", "/ffls", "/individuals", "/reports",
                 "/settings", "/settings/profile", "/settings/users", "/settings/audit"):
        r = c.get(path)
        assert r.status_code == 200, (path, r.status_code)
    assert "v" + open("VERSION").read().strip() in c.get("/").text
