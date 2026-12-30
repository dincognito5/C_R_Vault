"""
Automatic backups: schedule, retention, failure handling and settings page.

pg_dump needs Postgres, so it is replaced here; real dumps and restores are
checked on the dev instance.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import io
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
    monkeypatch.setattr(main, "BACKUP_LOCATIONS_DIR", tmp_path / "locations")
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
    assert ab.build_full_zip(dirs[0], name, tmp_path / "full.zip") == []
    with zipfile.ZipFile(tmp_path / "full.zip") as zf:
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
    assert ab.load_state(dirs[0])[1]["file"] in [n for n, _ in ab.list_backups(dirs[0])]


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


# ── Frequency ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("interval,last,following", [(1, 12, 13), (6, 7, 13), (12, 7, 19), (24, 7, 31)])
def test_schedule_follows_the_interval(interval, last, following):
    every = dict(ON, interval=interval)  # NOW is 12:00, the start hour 07:00
    midnight = NOW.replace(hour=0)
    assert ab.last_scheduled(every, NOW) == midnight + timedelta(hours=last)
    assert ab.next_scheduled(every, NOW) == midnight + timedelta(hours=following)
    assert ab.is_due(every, ok_at(midnight + timedelta(hours=last)), NOW) is False
    assert ab.is_due(every, ok_at(midnight + timedelta(hours=last, minutes=-1)), NOW) is True


def test_silence_is_reported_sooner_for_hourly_backups():
    status = ok_at(NOW - timedelta(hours=5))
    assert ab.problem(dict(ON, interval=1), status, NOW)
    assert ab.problem(dict(ON, interval=6), status, NOW) is None


def test_hourly_backups_keep_a_day_in_full_and_then_one_a_day(tmp_path):
    now = datetime(2026, 12, 30, 12, 30, tzinfo=timezone.utc)
    names = [f"crvault_auto_{now - timedelta(hours=h):%Y%m%d_%H%M%S}.sql" for h in range(24 * 10)]
    for n in names:
        (tmp_path / n).write_bytes(b"x")
    ab._prune(tmp_path, 5, names[0], now)
    kept = [n for n, _ in ab.list_backups(tmp_path)]
    assert kept[:24] == names[:24]                       # the last 24 hours
    # Dec 29 (already covered above), 28, 27 and 26: the last one of each day
    assert [n[13:24] for n in kept[24:]] == ["20261228_23", "20261227_23", "20261226_23"]


# ── Incremental backups ───────────────────────────────────────────────────────

@pytest.fixture
def clock(monkeypatch):
    """Let each backup in a test have its own time, and records that changed since."""
    current = [datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc)]
    monkeypatch.setattr(ab, "now_local", lambda: current[0])
    monkeypatch.setattr(main, "_pg_dump_bytes", lambda: f"-- {current[0]}\n".encode() + DUMP)

    def step(**delta):
        current[0] += timedelta(**delta)
    return step


def stored(folder):
    return sorted(f.name for f in ab._stored_files(folder))


def backup(folder):
    main._auto_backup()
    status = ab.load_state(folder)[1]
    assert status["ok"], status["message"]
    return status


def test_unchanged_files_are_not_copied_or_read_again(dirs, clock, monkeypatch):
    assert "1 new file (" in backup(dirs[0])["message"]
    clock(days=1)
    monkeypatch.setattr(ab, "_store_file", lambda *a: fail("copied again"))
    assert "0 new files (0.0 MB), 1 already stored" in backup(dirs[0])["message"]
    assert len(ab.list_backups(dirs[0])) == 2 and len(stored(dirs[0])) == 1


def test_each_backup_restores_its_own_files(dirs, clock, tmp_path):
    backups, uploads = dirs
    first = backup(backups)["file"]
    clock(days=1)
    (uploads / "photo.jpg").unlink()
    (uploads / "sub").mkdir()
    (uploads / "sub" / "scan.pdf").write_bytes(b"fake scan")
    (uploads / "copy.pdf").write_bytes(b"fake scan")        # same contents: stored once
    second = backup(backups)["file"]
    assert len(stored(backups)) == 2

    def files(name):
        assert ab.build_full_zip(backups, name, tmp_path / "z.zip") == []
        with zipfile.ZipFile(tmp_path / "z.zip") as zf:
            return {n: zf.read(n) for n in zf.namelist() if n.startswith("uploads/")}
    assert files(first) == {"uploads/photo.jpg": b"fake photo"}
    assert files(second) == {"uploads/sub/scan.pdf": b"fake scan", "uploads/copy.pdf": b"fake scan"}


def test_files_are_removed_only_when_no_backup_needs_them(dirs, clock):
    backups, uploads = dirs
    ab.save_state(backups, settings=dict(ON, keep=2))
    backup(backups)
    (uploads / "photo.jpg").unlink()
    clock(days=2)
    backup(backups)
    assert len(stored(backups)) == 1      # the first backup still needs it
    clock(days=2)
    backup(backups)
    assert stored(backups) == []


def test_unreadable_file_list_never_causes_deletions(dirs, clock):
    backups, uploads = dirs
    name = backup(backups)["file"]
    (backups / name).write_bytes(b"damaged")
    (uploads / "photo.jpg").unlink()
    clock(days=1)
    assert "could not be cleaned up" in backup(backups)["message"]
    assert len(stored(backups)) == 1


def test_damaged_stored_file_is_found_and_replaced(dirs, clock, tmp_path):
    backups, _ = dirs
    first = backup(backups)["file"]
    [f] = ab._stored_files(backups)
    f.write_bytes(b"fake phot0")                             # same size, wrong contents
    assert ab.build_full_zip(backups, first, tmp_path / "z.zip") == ["photo.jpg"]
    clock(days=8)
    assert "1 stored file(s) had been damaged" in backup(backups)["message"]
    assert ab.build_full_zip(backups, first, tmp_path / "z.zip") == []


# ── Nothing new to save ───────────────────────────────────────────────────────

def pg_dump(firearm="Sample Rifle", token="abc123", audit=(), last_id=1):
    """A dump shaped like pg_dump's, with its random token and an audit log."""
    rows = "".join(f"{i}\t2026-12-30 12:00:00\tadmin\t{a}\t{e}\t\\N\tx\t\\N\n"
                   for i, (a, e) in enumerate(audit, 1))
    return (f"--\n\\restrict {token}\n\n"
            f"COPY public.firearms (id, model) FROM stdin;\n1\t{firearm}\n\\.\n\n"
            'COPY public.audit_log (id, "timestamp", username, action, entity_type, entity_id, '
            f"detail, ip_address) FROM stdin;\n{rows}\\.\n\n"
            f"SELECT pg_catalog.setval('public.audit_log_id_seq', {last_id}, true);\n"
            f"--\n-- PostgreSQL database dump complete\n--\n\n\\unrestrict {token}\n\n").encode()


def test_only_real_changes_count():
    base = ab.fingerprint(pg_dump())
    assert ab.fingerprint(pg_dump(token="xyz789")) == base
    assert ab.fingerprint(pg_dump(audit=[("backup", "backup")], last_id=2)) == base
    assert ab.fingerprint(pg_dump(firearm="Sample Carbine")) != base
    assert ab.fingerprint(pg_dump(audit=[("update", "firearm")], last_id=2)) != base
    # Text in a record that merely looks like those lines still counts
    assert ab.fingerprint(pg_dump(firearm="x\n\\restrict abc")) != ab.fingerprint(
        pg_dump(firearm="x\n\\restrict abd"))


@pytest.mark.parametrize("contents", ["full", "database"])
def test_no_new_backup_when_nothing_changed(dirs, clock, monkeypatch, contents):
    backups, uploads = dirs
    ab.save_state(backups, settings=dict(ON, contents=contents))
    monkeypatch.setattr(main, "_pg_dump_bytes", lambda: pg_dump(token=uuid.uuid4().hex))
    first = backup(backups)["file"]
    clock(days=1)
    status = backup(backups)
    assert [n for n, _ in ab.list_backups(backups)] == [first]
    assert "No changes since" in status["message"] and status["file"] == first
    assert not ab.is_due(ab.load_state(backups)[0], status, ab.now_local())
    monkeypatch.setattr(main, "_pg_dump_bytes", lambda: pg_dump(firearm="Changed"))
    clock(days=1)
    backup(backups)
    assert len(ab.list_backups(backups)) == 2


@pytest.mark.parametrize("change", ["added", "deleted", "unreadable backup"])
def test_file_changes_and_damage_still_make_a_backup(dirs, clock, monkeypatch, change):
    backups, uploads = dirs
    monkeypatch.setattr(main, "_pg_dump_bytes", pg_dump)
    first = backup(backups)["file"]
    if change == "added":
        (uploads / "new.pdf").write_bytes(b"new")
    elif change == "deleted":
        (uploads / "photo.jpg").unlink()
    else:
        (backups / first).write_bytes(b"damaged")
    clock(days=1)
    assert backup(backups)["file"] != first


# ── Who can open the files ────────────────────────────────────────────────────

@pytest.fixture
def modes(monkeypatch):
    """Record chmod calls: Windows, where these tests may run, ignores them."""
    seen = {}
    monkeypatch.setattr(ab.os, "chmod", lambda p, mode: seen.__setitem__(ab.Path(p).name, oct(mode)))
    return seen


def test_built_in_storage_stays_private(dirs, modes):
    name = backup(dirs[0])["file"]
    assert modes[name + ".partial"] == modes["incoming.partial"] == "0o600"
    assert modes[ab.FILE_STORE] == "0o700"


@pytest.mark.parametrize("folder_mode,file_mode", [(0o777, "0o666"), (0o750, "0o640"), (0o700, "0o600")])
def test_a_chosen_location_follows_the_folders_permissions(dirs, tmp_path, modes, monkeypatch,
                                                           folder_mode, file_mode):
    root = tmp_path / "locations"
    (root / "nas").mkdir(parents=True)
    ab.claim_location(root, "nas")
    ab.save_state(dirs[0], settings=dict(ON, location="nas"))
    monkeypatch.setattr(ab, "_folder_mode", lambda p: folder_mode)
    name = backup(dirs[0])["file"]
    assert modes[name + ".partial"] == modes["incoming.partial"] == file_mode
    assert modes[ab.FILE_STORE] == oct(folder_mode)
    # Files written by 1.10.0, which were private, are opened up too
    [stored_file] = ab._stored_files(root / "nas")
    modes.clear()
    monkeypatch.setattr(ab, "_folder_mode", lambda p: folder_mode if ab.Path(p).name == "nas" else 0)
    ab.save_state(dirs[0], status={})
    main._auto_backup()
    assert modes[stored_file.name] == modes[name] == modes[ab.MARKER] == file_mode
    assert modes[stored_file.parent.name] == modes[ab.FILE_STORE] == oct(folder_mode)


# ── Locations ─────────────────────────────────────────────────────────────────

SETTINGS = {"enabled": "1", "hour": "7", "interval": "6", "keep": "14", "contents": "full"}


def test_backups_go_to_the_chosen_location(dirs, login, tmp_path):
    drive = tmp_path / "locations" / "usb"
    drive.mkdir(parents=True)
    backup(dirs[0])
    client = login()
    assert 'value="usb"' in client.get("/settings/backup").text
    client.post("/settings/backup/auto", data={**SETTINGS, "location": "usb"})
    settings, status = ab.load_state(dirs[0])
    assert (settings["location"], settings["interval"]) == ("usb", 6)
    assert ab.is_due(settings, status, ab.now_local())       # a new location starts right away
    main._auto_backup(only_if_due=True)
    assert len(ab.list_backups(drive)) == 1 and len(stored(drive)) == 1
    assert len(ab.list_backups(dirs[0])) == 1                # the old ones stay


def test_unplugged_drive_fails_instead_of_filling_the_server(dirs, login, tmp_path):
    drive = tmp_path / "locations" / "usb"
    drive.mkdir(parents=True)
    client = login()
    client.post("/settings/backup/auto", data={**SETTINGS, "location": "usb"})
    (drive / ab.MARKER).unlink()                              # only the empty folder is left
    main._auto_backup()
    client.post("/settings/backup/auto", data={**SETTINGS, "location": "usb", "keep": "20"})
    main._auto_backup()
    assert list(drive.iterdir()) == []
    assert "&#39;usb&#39; is not available" in client.get("/").text
    assert client.get("/settings/backup").status_code == 200


def test_unreachable_share_does_not_hide_the_others(tmp_path, monkeypatch):
    for name in ("nas", "usb"):
        (tmp_path / name).mkdir()
    real = ab.Path.is_dir

    def is_dir(self, *args, **kwargs):
        if self.name == "nas":
            raise OSError(112, "Host is down")
        return real(self, *args, **kwargs)
    monkeypatch.setattr(ab.Path, "is_dir", is_dir)
    assert [loc["name"] for loc in ab.list_locations(tmp_path, tmp_path)] == ["usb"]


@pytest.mark.parametrize("location", ["missing", "..", ".hidden", "a/b", "a\\b", "C:"])
def test_unusable_locations_are_refused(dirs, login, tmp_path, location):
    (tmp_path / "locations").mkdir()
    login().post("/settings/backup/auto", data={**SETTINGS, "location": location})
    assert ab.load_state(dirs[0])[0]["location"] == ""


# ── Restoring ─────────────────────────────────────────────────────────────────

@pytest.fixture
def restored(monkeypatch):
    """Run restores at once, recording the database file instead of using psql."""
    seen = []
    monkeypatch.setattr(main.time, "sleep", lambda _s: None)
    monkeypatch.setattr(main, "_start_background_restore",
                        lambda target, *a: target(*a) or main.HTMLResponse("started"))

    def fake(sql_path, *, source, username, ip, zip_path=None, log=None):
        names = zipfile.ZipFile(zip_path).namelist() if zip_path else None
        seen.append((sql_path.read_bytes(), names, source))
        return {"ok": True, "message": "Restored."}
    monkeypatch.setattr(main, "_run_restore", fake)
    return seen


@pytest.mark.parametrize("contents", ["full", "database"])
def test_restore_from_the_list(dirs, login, restored, contents):
    ab.save_state(dirs[0], settings=dict(ON, contents=contents))
    name = backup(dirs[0])["file"]
    login().post("/settings/backup/auto/restore", data={"name": name, "confirm": "RESTORE"})
    [(sql, names, source)] = restored
    assert sql == DUMP and name in source
    assert (names is None) if contents == "database" else ("uploads/photo.jpg" in names)
    assert (dirs[0] / name).exists()


def test_restore_reports_files_it_could_not_recover(dirs, login, restored):
    name = backup(dirs[0])["file"]
    [f] = ab._stored_files(dirs[0])
    f.unlink()
    login().post("/settings/backup/auto/restore", data={"name": name, "confirm": "RESTORE"})
    assert restored and "photo.jpg" in main._read_restore_status()["message"]


def test_restore_needs_confirmation_and_a_real_backup(dirs, login, restored):
    name = backup(dirs[0])["file"]
    client = login()
    client.post("/settings/backup/auto/restore", data={"name": name, "confirm": "yes"})
    r = client.post("/settings/backup/auto/restore", data={"name": ab.STATE_FILE, "confirm": "RESTORE"})
    assert r.status_code == 404 and restored == []


# ── Deleting backups ──────────────────────────────────────────────────────────

def delete(client, *names):
    """Post the delete form; return the page the user ends up on."""
    r = client.post("/settings/backup/auto/delete", data={"name": list(names)})
    return client.get(r.headers["location"]).text if r.status_code == 302 else r.text


def names_in(folder):
    return [n for n, _ in ab.list_backups(folder)]


def test_deleting_a_backup_keeps_what_the_others_need(dirs, clock, login, tmp_path):
    backups, uploads = dirs
    first = backup(backups)["file"]
    (uploads / "old.jpg").write_bytes(b"only in the second")
    clock(days=1)
    second = backup(backups)["file"]
    (uploads / "old.jpg").unlink()
    clock(days=1)
    third = backup(backups)["file"]
    assert len(stored(backups)) == 2
    before = audit_count("delete")
    assert "Deleted 1 backup" in delete(login(), second)
    assert names_in(backups) == [third, first]
    assert len(stored(backups)) == 1          # old.jpg is gone, the shared photo is not
    for name in (first, third):
        assert ab.build_full_zip(backups, name, tmp_path / "z.zip") == []
    assert audit_count("delete") == before + 1
    with SessionLocal() as db:
        entry = db.query(AuditLog).filter(AuditLog.action == "delete").order_by(AuditLog.id.desc()).first()
        assert second in entry.detail and entry.entity_type == "backup"


def test_several_can_be_deleted_but_never_all(dirs, clock, login):
    made = []
    for _ in range(3):
        made.append(backup(dirs[0])["file"])
        clock(days=1)
    client = login()
    assert "At least one backup must be kept" in delete(client, *made)
    assert len(names_in(dirs[0])) == 3
    assert "Deleted 2 backups" in delete(client, *made[:2])
    assert names_in(dirs[0]) == made[2:]
    assert "At least one backup must be kept" in delete(client, made[2])
    assert names_in(dirs[0]) == made[2:]


@pytest.mark.parametrize("bad", [ab.STATE_FILE, "../uploads/photo.jpg", ab.FILE_STORE, "",
                                 "crvault_auto_20200101_000000.sql"])
def test_only_listed_backups_can_be_deleted(dirs, clock, login, bad):
    made = [backup(dirs[0])["file"]]
    clock(days=1)
    made.append(backup(dirs[0])["file"])
    delete(login(), made[0], bad)
    assert sorted(names_in(dirs[0])) == made  # one bad name: nothing is deleted
    assert (dirs[0] / ab.STATE_FILE).exists() and (dirs[1] / "photo.jpg").exists()
    delete(login())                           # nothing selected
    assert sorted(names_in(dirs[0])) == made


def test_nothing_is_deleted_while_a_backup_or_restore_runs(dirs, clock, login):
    first = backup(dirs[0])["file"]
    clock(days=1)
    backup(dirs[0])
    client = login()
    with main._backup_lock:
        assert "already running" in delete(client, first)
    assert len(names_in(dirs[0])) == 2
    delete(client, first)
    assert len(names_in(dirs[0])) == 1 and not main._backup_lock.locked()


def test_damaged_backup_can_be_deleted_and_stored_files_stay(dirs, clock, login):
    made = []
    for _ in range(3):
        made.append(backup(dirs[0])["file"])
        clock(days=1)
    for name in made[:2]:
        (dirs[0] / name).write_bytes(b"damaged")
    (dirs[0] / ab.FILE_STORE / "ab").mkdir()
    (dirs[0] / ab.FILE_STORE / "ab" / ("ab" * 32)).write_bytes(b"maybe needed by the damaged one")
    client = login()
    assert "could not be cleaned up" in delete(client, made[0])
    assert names_in(dirs[0]) == [made[2], made[1]] and len(stored(dirs[0])) == 2
    delete(client, made[1])                   # now every list can be read
    assert len(stored(dirs[0])) == 1


def test_a_share_that_drops_out_never_causes_deletions(dirs, monkeypatch):
    backup(dirs[0])
    real, folder = ab.Path.iterdir, dirs[0]

    def iterdir(self):
        if self == folder:
            raise OSError("share dropped out")
        return real(self)
    monkeypatch.setattr(ab.Path, "iterdir", iterdir)
    with pytest.raises(OSError):
        ab._prune(folder, 14, "x", NOW)
    monkeypatch.undo()
    assert len(stored(folder)) == 1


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
    assert ab.load_state(dirs[0])[0] == {
        "enabled": False, "hour": 3, "interval": 24, "keep": 30, "contents": "database", "location": ""}
    assert audit_count("update") == before + 1
    assert "Automatic backups are off" in client.get("/settings/backup").text


@pytest.mark.parametrize("bad", [{"hour": "24"}, {"keep": "0"}, {"keep": "366"}, {"keep": "x"},
                                 {"contents": "all"}, {"interval": "2"}, {"location": "../uploads"}])
def test_bad_settings_are_refused(dirs, login, bad):
    login().post("/settings/backup/auto",
                 data={"enabled": "1", "hour": "3", "keep": "30", "contents": "full", **bad})
    assert ab.load_state(dirs[0])[0] == ab.DEFAULTS


def test_download_serves_only_automatic_backups(dirs, login):
    [name] = old_backups(dirs[0], 1)
    ab.save_state(dirs[0], settings=ON)
    client = login()
    assert client.get(f"/settings/backup/auto/{name}").content == b"old"
    made = backup(dirs[0])["file"]
    r = client.get(f"/settings/backup/auto/{made}")
    assert r.headers["content-disposition"].endswith('.zip"')
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert "uploads/photo.jpg" in zf.namelist()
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
    assert writer.post("/settings/backup/auto/restore",
                       data={"name": name, "confirm": "RESTORE"}).status_code == 403
    assert writer.post("/settings/backup/auto/delete", data={"name": name}).status_code == 403
    assert "secret detail" not in writer.get("/").text
    assert json.loads((dirs[0] / ab.STATE_FILE).read_text())["status"]["ok"] is False
