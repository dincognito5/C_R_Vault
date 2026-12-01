"""
Backup page, pre-restore snapshots and audit-log carry-over.

The restore itself (pg_dump / psql) needs Postgres and is verified on the dev
instance; these tests cover the parts around it.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

from datetime import datetime, timedelta

import pytest

import app.main as main
from app.database import SessionLocal
from app.models import AuditLog


@pytest.fixture
def backup_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "BACKUP_DIR", tmp_path)
    return tmp_path


def test_backup_page_shows_last_restore_and_snapshots(login, backup_dir):
    (backup_dir / "pre-restore_20261130_101500.sql").write_text("-- dump")
    main._write_restore_status({"ok": False, "started": "2026-11-30T10:15:00", "by": "admin",
                                "source": "'x.sql'", "message": "Restore failed and was rolled back"})
    page = login().get("/settings/backup").text
    assert "Restore failed and was rolled back" in page
    assert "pre-restore_20261130_101500.sql" in page


@pytest.mark.parametrize("name", ["..%2Fapp%2Fmain.py", "last_restore.json",
                                  "pre-restore_x.sql", "pre-restore_20261130_101500.sql.bak"])
def test_snapshot_download_only_serves_snapshots(login, backup_dir, name):
    (backup_dir / "last_restore.json").write_text("{}")
    assert login().get(f"/settings/backup/snapshot/{name}").status_code == 404


def test_snapshot_download(login, backup_dir):
    (backup_dir / "pre-restore_20261130_101500.sql").write_text("-- dump")
    r = login().get("/settings/backup/snapshot/pre-restore_20261130_101500.sql")
    assert r.status_code == 200 and r.text == "-- dump"


def test_snapshot_listing_is_newest_first_and_ignores_other_files(backup_dir):
    for n in ("pre-restore_20261101_000000.sql", "pre-restore_20261130_000000.sql",
              "notes.txt", "pre-restore_bad.sql"):
        (backup_dir / n).write_text("x")
    assert [n for n, _ in main._list_snapshots()] == [
        "pre-restore_20261130_000000.sql", "pre-restore_20261101_000000.sql"]


def test_newer_audit_entries_survive_a_restore(app_client):
    now = datetime.utcnow()
    with SessionLocal() as db:
        db.query(AuditLog).delete()
        db.add(AuditLog(timestamp=now - timedelta(days=2), username="a", action="old"))
        db.commit()
    # Pretend the live log (before restore) also had two newer entries.
    rows = [
        {"timestamp": now - timedelta(days=2), "username": "a", "action": "old",
         "entity_type": None, "entity_id": None, "detail": None, "ip_address": None},
        {"timestamp": now - timedelta(hours=1), "username": "a", "action": "newer1",
         "entity_type": None, "entity_id": None, "detail": None, "ip_address": None},
        {"timestamp": now, "username": "a", "action": "newer2",
         "entity_type": None, "entity_id": None, "detail": None, "ip_address": None},
    ]
    assert main._merge_audit_rows(rows) == 2
    with SessionLocal() as db:
        actions = sorted(a.action for a in db.query(AuditLog))
    assert actions == ["newer1", "newer2", "old"]


def test_backup_downloads_are_admin_only(login, app_client):
    import uuid
    admin = login()
    name, pw = "w" + uuid.uuid4().hex[:6], "pw-" + uuid.uuid4().hex
    admin.post("/settings/users/new", data={"username": name, "password": pw, "role": "write"})
    writer = login(name, pw)
    for path in ("/settings/backup", "/settings/backup/database", "/settings/backup/full",
                 "/settings/backup/snapshot/pre-restore_20261130_101500.sql"):
        assert writer.get(path).status_code == 403, path


def test_restore_drops_only_the_known_harmless_line(tmp_path):
    dump = tmp_path / "d.sql"
    dump.write_bytes(b"SET statement_timeout = 0;\r\nSET transaction_timeout = 0;\nSET transaction_timeout = 5;\n"
                     b"CREATE TABLE t (x text);\nINSERT INTO t VALUES ('SET transaction_timeout = 0;');\n")
    assert main._make_restorable(dump) == 1
    text = dump.read_bytes()
    assert b"SET transaction_timeout = 0;\n" not in text.replace(b"'SET transaction_timeout = 0;'", b"")
    assert b"SET transaction_timeout = 5;" in text          # non-default value kept
    assert b"VALUES ('SET transaction_timeout = 0;')" in text  # data untouched


def test_restore_drops_owner_lines_from_old_backups(tmp_path):
    dump = tmp_path / "old.sql"
    dump.write_bytes(
        b"CREATE TYPE public.firearmtype AS ENUM ('RIFLE');\n"
        b"ALTER TYPE public.firearmtype OWNER TO crvault;\n"
        b"CREATE TABLE public.firearms (id integer);\n"
        b"ALTER TABLE public.firearms OWNER TO crvault;\n"
        b"ALTER SEQUENCE public.firearms_id_seq OWNER TO crvault;\n"
        b"ALTER TABLE ONLY public.firearms ADD CONSTRAINT firearms_pkey PRIMARY KEY (id);\n"
        b"INSERT INTO public.firearms VALUES (1); -- ALTER TABLE x OWNER TO y;\n")
    assert main._make_restorable(dump) == 3
    text = dump.read_bytes()
    assert b"OWNER TO crvault;\n" not in text
    assert b"ADD CONSTRAINT firearms_pkey" in text            # real DDL kept
    assert b"-- ALTER TABLE x OWNER TO y;" in text             # not a whole line: kept
