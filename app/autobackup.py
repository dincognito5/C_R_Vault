"""
autobackup.py — Scheduled Backups

Decides when an automatic backup is due, writes and checks it, and removes
old ones. The routes and the background thread that use this are in main.py.

Everything lives in the backup folder, including the settings and the result
of the last run (auto_backup.json). Restoring a database therefore can't
change the schedule or hide a failure.

A backup only counts once it is complete: it is written under a temporary
name, checked, and then renamed. Older backups are removed only after that.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import json
import os
import re
import shutil
import threading
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

STATE_FILE = "auto_backup.json"
NAME_RE = re.compile(r"^crvault_auto_\d{8}_\d{6}\.(zip|sql)$")
DEFAULTS = {"enabled": True, "hour": 7, "keep": 14, "contents": "full"}
KEEP_MAX = 365
RETRY_AFTER = timedelta(hours=1)
STALE_AFTER = timedelta(hours=48)
# A full disk would stop the database, so always leave this much free.
MIN_FREE_BYTES = 1024 ** 3

_state_lock = threading.Lock()


def now_local() -> datetime:
    """The current time with the server's time zone attached."""
    return datetime.now().astimezone()


# ── Settings and status ───────────────────────────────────────────────────────

def clean_settings(raw) -> dict:
    """Return valid settings, using the default for anything missing or wrong."""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)
    if isinstance(raw.get("enabled"), bool):
        out["enabled"] = raw["enabled"]
    for key, low, high in (("hour", 0, 23), ("keep", 1, KEEP_MAX)):
        value = raw.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
            out[key] = value
    if raw.get("contents") in ("full", "database"):
        out["contents"] = raw["contents"]
    return out


def load_state(backup_dir: Path) -> tuple:
    """Return (settings, status). A missing or damaged file gives the defaults."""
    try:
        data = json.loads((backup_dir / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    status = data.get("status")
    return clean_settings(data.get("settings")), status if isinstance(status, dict) else {}


def save_state(backup_dir: Path, settings: Optional[dict] = None,
               status: Optional[dict] = None) -> None:
    """Replace the settings and/or the status, keeping whichever isn't given."""
    with _state_lock:
        old_settings, old_status = load_state(backup_dir)
        data = {"settings": clean_settings(settings) if settings is not None else old_settings,
                "status": status if status is not None else old_status}
        backup_dir.mkdir(parents=True, exist_ok=True)
        tmp = backup_dir / (STATE_FILE + ".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, backup_dir / STATE_FILE)


def _time(status: dict, key: str) -> Optional[datetime]:
    try:
        value = datetime.fromisoformat(status[key])
    except (KeyError, TypeError, ValueError):
        return None
    return value if value.tzinfo else value.astimezone()


# ── Schedule ──────────────────────────────────────────────────────────────────

def last_scheduled(settings: dict, now: datetime) -> datetime:
    """The most recent moment a backup should have run."""
    at = now.replace(hour=settings["hour"], minute=0, second=0, microsecond=0)
    return at if at <= now else at - timedelta(days=1)


def next_scheduled(settings: dict, now: datetime) -> datetime:
    """The next moment a backup should run."""
    return last_scheduled(settings, now) + timedelta(days=1)


def is_due(settings: dict, status: dict, now: datetime) -> bool:
    """True if a backup should run now.

    A run missed because the server was off is made up for afterwards. After
    a failure the next try waits an hour. A "last success" in the future
    means the clock was wrong, so it isn't trusted.
    """
    if not settings["enabled"]:
        return False
    attempt = _time(status, "last_attempt")
    if status.get("ok") is False and attempt and timedelta(0) <= now - attempt < RETRY_AFTER:
        return False
    success = _time(status, "last_success")
    if success is None or success > now + timedelta(hours=1):
        return True
    return success < last_scheduled(settings, now)


def problem(settings: dict, status: dict, now: datetime) -> Optional[str]:
    """Describe what is wrong with automatic backups, or None if all is well."""
    if not settings["enabled"]:
        return None
    if status.get("ok") is False:
        return f"The last automatic backup failed. {status.get('message', '')}".strip()
    success = _time(status, "last_success")
    if success and now - success > STALE_AFTER:
        return f"There has been no automatic backup since {success.strftime('%m/%d/%Y')}."
    return None


# ── Writing backups ───────────────────────────────────────────────────────────

def list_backups(backup_dir: Path) -> list:
    """Automatic backups, newest first, as (name, size_bytes)."""
    try:
        found = [p for p in backup_dir.iterdir() if NAME_RE.match(p.name)]
    except OSError:  # missing or unreadable: the page must still open
        return []
    # The timestamp in the name decides the order, whatever the file type.
    return [(p.name, p.stat().st_size)
            for p in sorted(found, key=lambda p: p.stem, reverse=True)]


def write_full_zip(target, dump: bytes, stamp: str, upload_dir: Path) -> None:
    """Write a full backup (database dump plus uploaded files) to `target`."""
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"crvault_db_{stamp}.sql", dump)
        if upload_dir.exists():
            for f in upload_dir.rglob("*"):
                if f.is_file():
                    try:
                        zf.write(f, Path("uploads") / f.relative_to(upload_dir))
                    except FileNotFoundError:
                        pass  # deleted by a user while the backup was running


def _check_dump(dump: bytes) -> None:
    """Raise unless pg_dump got to the end (it writes a closing comment)."""
    if b"PostgreSQL database dump complete" not in dump[-1000:]:
        raise RuntimeError("The database dump is incomplete.")


def _check_space(backup_dir: Path, needed: int) -> None:
    free = shutil.disk_usage(backup_dir).free
    if free - needed < MIN_FREE_BYTES:
        raise RuntimeError(
            f"Not enough disk space: the backup needs up to {needed / 1024**2:.0f} MB, "
            f"{free / 1024**2:.0f} MB is free, and 1 GB must stay free. "
            "Keep fewer backups or free up space.")


def run(backup_dir: Path, upload_dir: Path, dump_database: Callable[[], bytes],
        settings: dict, status: dict) -> dict:
    """Make one backup and prune old ones. Returns the new status.

    Never raises: a failure is reported in the status, and existing backups
    are left alone.
    """
    started = now_local()
    result = {"last_attempt": started.isoformat(timespec="seconds"),
              "last_success": status.get("last_success"), "ok": False}
    partial = None
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        for leftover in backup_dir.glob("crvault_auto_*.partial"):
            leftover.unlink(missing_ok=True)  # from a run cut short by a restart

        dump = dump_database()
        _check_dump(dump)
        full = settings["contents"] == "full"
        needed = len(dump)
        if full and upload_dir.exists():
            needed += sum(f.stat().st_size for f in upload_dir.rglob("*") if f.is_file())
        _check_space(backup_dir, needed)

        stamp = started.strftime("%Y%m%d_%H%M%S")
        name = f"crvault_auto_{stamp}.{'zip' if full else 'sql'}"
        partial = backup_dir / (name + ".partial")
        with open(partial, "wb") as out:
            os.chmod(partial, 0o600)  # holds personal data and password hashes
            if full:
                write_full_zip(out, dump, stamp, upload_dir)
            else:
                out.write(dump)
            out.flush()
            os.fsync(out.fileno())
        if full:
            with zipfile.ZipFile(partial) as zf:
                damaged = zf.testzip()
            if damaged:
                raise RuntimeError(f"The backup file is damaged ({damaged}).")
        elif partial.stat().st_size != len(dump):
            raise RuntimeError("The backup file is incomplete.")
        os.replace(partial, backup_dir / name)
    except Exception as e:
        if partial is not None:
            partial.unlink(missing_ok=True)
        result["message"] = str(e)[:400] or type(e).__name__
        return result

    result.update(ok=True, last_success=result["last_attempt"], file=name,
                  message=f"Saved {name}.")
    try:
        # The new file is never pruned, even if a wrong clock dated it early.
        others = [n for n, _ in list_backups(backup_dir) if n != name]
        for old in others[max(settings["keep"] - 1, 0):]:
            (backup_dir / old).unlink(missing_ok=True)
    except OSError as e:
        result["message"] += f" Old backups could not be removed: {e}"
    return result
