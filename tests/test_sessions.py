"""
Session revocation and password-change rules.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import os
import uuid

import pytest

ADMIN_PW = os.environ["ADMIN_PASSWORD"]


def _signed_in(client):
    return client.get("/settings/profile", follow_redirects=False).status_code == 200


@pytest.fixture
def make_user(login):
    """Create a fresh user via the admin UI; return (username, password)."""
    admin = login()

    def _make(role="write"):
        name = "u" + uuid.uuid4().hex[:8]
        pw = "pw-" + uuid.uuid4().hex
        r = admin.post("/settings/users/new", data={"username": name, "password": pw, "role": role},
                       follow_redirects=False)
        assert r.status_code == 302
        return name, pw
    return _make


def _user_id(admin_client, username):
    from app.database import SessionLocal
    from app.models import User
    with SessionLocal() as db:
        return db.query(User).filter(User.username == username).one().id


def test_password_change_requires_current_password(login, make_user):
    name, pw = make_user()
    c = login(name, pw)
    r = c.post("/settings/profile", data={
        "full_name": "Changed Name", "current_password": "wrong",
        "new_password": "new-password-123", "confirm_password": "new-password-123",
    }, follow_redirects=False)
    assert r.status_code == 400
    assert "Current password is incorrect" in r.text
    login(name, pw)  # old password still works
    page = c.get("/settings/profile").text
    assert "Changed Name" not in page  # refused save changed nothing


def test_password_change_signs_out_other_sessions(login, make_user):
    name, pw = make_user()
    this_browser, other_browser = login(name, pw), login(name, pw)
    r = this_browser.post("/settings/profile", data={
        "current_password": pw, "new_password": "brand-new-pass-1",
        "confirm_password": "brand-new-pass-1",
    }, follow_redirects=False)
    assert r.status_code == 302
    this_browser.cookies.update(r.cookies)
    assert _signed_in(this_browser)        # got a fresh cookie
    assert not _signed_in(other_browser)   # old token rejected
    login(name, "brand-new-pass-1")


def test_sign_out_other_sessions(login, make_user):
    name, pw = make_user()
    a, b = login(name, pw), login(name, pw)
    r = a.post("/settings/sessions/revoke", follow_redirects=False)
    a.cookies.update(r.cookies)
    assert _signed_in(a) and not _signed_in(b)


def test_admin_reset_and_role_change_revoke_sessions(login, make_user):
    admin = login()
    name, pw = make_user()
    victim = login(name, pw)
    uid = _user_id(admin, name)
    admin.post(f"/settings/users/{uid}/reset-password",
               data={"new_password": "reset-pass-12345", "confirm_password": "reset-pass-12345"})
    assert not _signed_in(victim)

    victim = login(name, "reset-pass-12345")
    admin.post(f"/settings/users/{uid}/role", data={"role": "read"})
    assert not _signed_in(victim)


def test_logout_keeps_other_sessions(login, make_user):
    name, pw = make_user()
    a, b = login(name, pw), login(name, pw)
    a.get("/logout")
    assert _signed_in(b)
