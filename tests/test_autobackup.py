"""
Automatic backups: schedule, retention, failure handling and settings page.

pg_dump needs Postgres, so it is replaced here; real dumps and restores are
checked on the dev instance.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import json
import uuid
import zipfile
from collections import namedtuple
from datetime import datetime, timedelta, timezone

import pytest

import app.main as main
from app import autobackup as ab
from app.database import SessionLocal
from app.models import AuditLog

DUMP = b"-- data\n--\n-- PostgreSQL database dump complete\n--\n"
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
ON = dict(ab.DEFAULTS)


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    """Temporary backup and upload folders, a fake pg_dump and a roomy disk."""
    backups, uploads = tmp_path / "backups", tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "photo.jpg").write_bytes(b"fake photo")
    monkeypatch.setattr(main, "BACKUP_DIR", backups)
    monkeypatch.setattr(main, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(main, "_pg_dump_bytes", lambda: DUMP)
    monkeypatch.setattr(main, "_unsaved_backup_status", None, raising=False)
    disk(monkeypatch, 100 * 1024 ** 3)
    return backups, uploads


def disk(monkeypatch, free):
    usage = namedtuple("usage", "total used free")(free, 0, free)
    monkeypatch.setattr(ab.shutil, "disk_usage", lambda _p: usage)


def fail(message="database is down"):
    raise RuntimeError(message)


def audit_count(action):
    with SessionLocal() as db:
        return db.query(AuditLog).filter(AuditLog.action == action).count()


def ok_at(when):
    return {"ok": True, "last_attempt": when.isoformat(), "last_success": when.isoformat()}


# ── Schedule ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status,due", [
    ({}, True),                                               # never backed up
    (ok_at(NOW - timedelta(hours=5)), False),                 # today's 07:00 run done
    (ok_at(NOW - timedelta(hours=6)), True),                  # only before 07:00
    (ok_at(NOW - timedelta(days=9)), True),                   # server was off
    (ok_at(NOW + timedelta(days=9)), True),                   # clock had been wrong
    ({"ok": False, "last_attempt": (NOW - timedelta(minutes=59)).isoformat()}, False),
    ({"ok": False, "last_attempt": (NOW - timedelta(minutes=61)).isoformat()}, True),
    ({"ok": True, "last_success": "nonsense"}, True),
])
def test_when_a_backup_is_due(status, due):
    assert ab.is_due(ON, status, NOW) is due


def test_never_due_when_switched_off():
    off = dict(ON, enabled=False)
    assert ab.is_due(off, {}, NOW) is False
    assert ab.problem(off, {"ok": False, "message": "x"}, NOW) is None


def test_problem_reports_failures_and_silence():
    assert ab.problem(ON, ok_at(NOW - timedelta(hours=20)), NOW) is None
    assert "disk" in ab.problem(ON, {"ok": False, "message": "disk full"}, NOW)
    assert "no automatic backup since" in ab.problem(ON, ok_at(NOW - timedelta(days=3)), NOW)


@pytest.mark.parametrize("text", ["", "{broken", "[]", '{"settings": 5, "status": 7}',
                                  '{"settings": {"hour": 99, "keep": 0, "contents": "x", "enabled": "no"}}'])
def test_damaged_state_file_falls_back_to_defaults(tmp_path, text):
    (tmp_path / ab.STATE_FILE).write_text(text)
    assert ab.load_state(tmp_path) == (ab.DEFAULTS, {})


# ── Making backups ────────────────────────────────────────────────────────────

def test_full_backup_is_one_the_restore_accepts(dirs, tmp_path):
    main._auto_backup(only_if_due=True)
    [(name, _)] = ab.list_backups(dirs[0])
    with zipfile.ZipFile(dirs[0] / name) as zf:
        [sql] = [n for n in zf.namelist() if n.endswith(".sql")]
        assert zf.read(sql) == DUMP
        assert main._extract_backup_uploads(zf, tmp_path / "out") == (1, 0)
    assert (tmp_path / "out" / "photo.jpg").read_bytes() == b"fake photo"
    main._auto_backup(only_if_due=True)  # not due again
    assert len(ab.list_backups(dirs[0])) == 1


def test_database_only_backup(dirs):
    ab.save_state(dirs[0], settings=dict(ON, contents="database"))
    main._auto_backup()
    [(name, _)] = ab.list_backups(dirs[0])
    assert name.endswith(".sql") and (dirs[0] / name).read_bytes() == DUMP


def old_backups(folder, count):
    folder.mkdir(exist_ok=True)
    names = [f"crvault_auto_202611{d:02d}_070000.zip" for d in range(1, count + 1)]
    for n in names:
        (folder / n).write_bytes(b"old")
    return names


def test_old_backups_are_pruned_but_nothing_else(dirs):
    names = old_backups(dirs[0], 5)
    others = ["pre-restore_20261101_000000.sql", "last_restore.json", "my own copy.zip"]
    for n in others:
        (dirs[0] / n).write_text("{}")
    ab.save_state(dirs[0], settings=dict(ON, keep=3))
    main._auto_backup()
    kept = [n for n, _ in ab.list_backups(dirs[0])]
    assert len(kept) == 3 and kept[1:] == [names[4], names[3]]
    assert all((dirs[0] / n).exists() for n in others)


def test_new_backup_survives_pruning_when_the_clock_is_slow(dirs):
    dirs[0].mkdir()
    (dirs[0] / "crvault_auto_20990101_070000.zip").write_bytes(b"future")
    ab.save_state(dirs[0], settings=dict(ON, keep=1))
    main._auto_backup()
    [(name, _)] = ab.list_backups(dirs[0])
    assert "2099" not in name


@pytest.mark.parametrize("cause", ["dump fails", "dump cut short", "disk nearly full"])
def test_a_failed_backup_keeps_the_old_ones(dirs, monkeypatch, cause):
    names = old_backups(dirs[0], 3)
    ab.save_state(dirs[0], settings=dict(ON, keep=1))
    if cause == "dump fails":
        monkeypatch.setattr(main, "_pg_dump_bytes", fail)
    elif cause == "dump cut short":
        monkeypatch.setattr(main, "_pg_dump_bytes", lambda: DUMP[:20])
    else:
        disk(monkeypatch, ab.MIN_FREE_BYTES)
    main._auto_backup()
    assert sorted(n for n, _ in ab.list_backups(dirs[0])) == names
    assert not list(dirs[0].glob("*.partial"))
    assert main._backup_problem()


# ── Failures are reported once, and always reported ───────────────────────────

def test_repeated_failures_are_audited_once(dirs, app_client, monkeypatch):
    before = audit_count("backup_failed")
    monkeypatch.setattr(main, "_pg_dump_bytes", fail)
    main._auto_backup()
    main._auto_backup()
    assert audit_count("backup_failed") == before + 1


def test_failure_is_kept_when_the_database_is_down(dirs, monkeypatch):
    monkeypatch.setattr(main, "_pg_dump_bytes", fail)
    monkeypatch.setattr(main, "_record_restore", lambda *a: fail("no database"))
    main._auto_backup(only_if_due=True)
    settings, status = ab.load_state(dirs[0])
    assert status["ok"] is False
    assert not ab.is_due(settings, status, ab.now_local())  # waits, no retry every minute


def test_failure_is_shown_when_the_folder_is_not_writable(dirs, app_client, login, monkeypatch):
    dirs[0].write_text("a file, so no folder can be made here")
    calls = []
    monkeypatch.setattr(main, "_pg_dump_bytes", lambda: calls.append(1) or DUMP)
    before = audit_count("backup_failed")
    main._auto_backup(only_if_due=True)
    main._auto_backup(only_if_due=True)
    assert len(calls) <= 1 and audit_count("backup_failed") == before + 1
    assert main._backup_problem()
    assert "Automatic backups need attention" in login().get("/").text
    assert "tries again every hour" in login().get("/settings/backup").text


def test_no_backup_while_a_restore_runs(dirs):
    with main._backup_lock:
        main._auto_backup()
    assert ab.list_backups(dirs[0]) == []


# ── Pages ─────────────────────────────────────────────────────────────────────

def test_settings_are_saved_and_audited(dirs, login):
    client, before = login(), audit_count("update")
    r = client.post("/settings/backup/auto", data={"hour": "3", "keep": "30", "contents": "database"})
    assert "error=" not in str(r.url) + r.headers.get("location", "")
    assert ab.load_state(dirs[0])[0] == {"enabled": False, "hour": 3, "keep": 30, "contents": "database"}
    assert audit_count("update") == before + 1
    assert "Automatic backups are off" in client.get("/settings/backup").text


@pytest.mark.parametrize("bad", [{"hour": "24"}, {"keep": "0"}, {"keep": "366"}, {"keep": "x"},
                                 {"contents": "all"}])
def test_bad_settings_are_refused(dirs, login, bad):
    login().post("/settings/backup/auto",
                 data={"enabled": "1", "hour": "3", "keep": "30", "contents": "full", **bad})
    assert ab.load_state(dirs[0])[0] == ab.DEFAULTS


def test_download_serves_only_automatic_backups(dirs, login):
    [name] = old_backups(dirs[0], 1)
    ab.save_state(dirs[0], settings=ON)
    client = login()
    assert client.get(f"/settings/backup/auto/{name}").content == b"old"
    for bad in (ab.STATE_FILE, "..%2Fuploads%2Fphoto.jpg", name + ".partial"):
        assert client.get(f"/settings/backup/auto/{bad}").status_code == 404, bad


def test_automatic_backups_are_admin_only(dirs, login):
    [name] = old_backups(dirs[0], 1)
    ab.save_state(dirs[0], status={"ok": False, "message": "secret detail"})
    user, pw = "w" + uuid.uuid4().hex[:6], "pw-" + uuid.uuid4().hex
    login().post("/settings/users/new", data={"username": user, "password": pw, "role": "write"})
    writer = login(user, pw)
    assert writer.get(f"/settings/backup/auto/{name}").status_code == 403
    assert writer.post("/settings/backup/auto", data={}).status_code == 403
    assert writer.post("/settings/backup/auto/run").status_code == 403
    assert "secret detail" not in writer.get("/").text
    assert json.loads((dirs[0] / ab.STATE_FILE).read_text())["status"]["ok"] is False
