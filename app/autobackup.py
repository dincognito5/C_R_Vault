"""
autobackup.py — Scheduled Backups

Decides when an automatic backup is due, writes and checks it, and removes
old ones. The routes and the background thread that use this are in main.py.

The settings and the result of the last run are in the built-in backup folder
(auto_backup.json), not the database. Restoring a database therefore can't
change the schedule or hide a failure. The backups themselves go there too,
or to a folder the admin chose (a "location", such as a USB drive or NAS).

Backups are incremental. Each one is a small ".snapshot" file (a zip with a
complete database dump and a list of the uploaded files), and the uploaded
files are kept once each in FILE_STORE, named by their SHA-256. A photo that
hasn't changed is therefore not copied again. No backup depends on another
one: any of them, plus the file store, is enough for a complete restore. If
nothing has changed since the last backup, no new one is made.

A backup only counts once it is complete: it is written under a temporary
name, checked, and then renamed. Older backups are removed only after that.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import hashlib
import json
import os
import re
import shutil
import threading
import uuid
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

STATE_FILE = "auto_backup.json"
NAME_RE = re.compile(r"^crvault_auto_\d{8}_\d{6}\.(snapshot|zip|sql)$")
DEFAULTS = {"enabled": True, "hour": 7, "interval": 24, "keep": 14,
            "contents": "full", "location": ""}
INTERVALS = (1, 6, 12, 24)  # hours
FILE_STORE = "crvault_files"
FILE_LIST = "files.json"
MARKER = ".crvault-backups"
HASH_RE = re.compile(r"^[0-9a-f]{64}$")
KEEP_MAX = 365
RETRY_AFTER = timedelta(hours=1)
VERIFY_EVERY = timedelta(days=7)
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
    if raw.get("interval") in INTERVALS and not isinstance(raw["interval"], bool):
        out["interval"] = raw["interval"]
    if isinstance(raw.get("location"), str) and _valid_location(raw["location"]):
        out["location"] = raw["location"]
    return out


def _valid_location(name: str) -> bool:
    """True for "" (built-in) or the plain name of a folder."""
    return (len(name) <= 200 and not name.startswith(".")
            and not any(ch in name for ch in "/\\:\0"))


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
    step = timedelta(hours=settings["interval"])
    at = now.replace(hour=settings["hour"], minute=0, second=0, microsecond=0) - timedelta(days=1)
    while at + step <= now:
        at += step
    return at


def next_scheduled(settings: dict, now: datetime) -> datetime:
    """The next moment a backup should run."""
    return last_scheduled(settings, now) + timedelta(hours=settings["interval"])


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
    if success and now - success > timedelta(hours=max(2 * settings["interval"], 3)):
        return f"There has been no automatic backup since {success.strftime('%m/%d/%Y %H:%M')}."
    return None


# ── Locations ─────────────────────────────────────────────────────────────────

def list_locations(root: Path, backup_dir: Path) -> list:
    """Folders an admin can choose, as dicts with name, writable and separate.

    "separate" means on another disk or share than the built-in storage.
    """
    try:
        entries = sorted(p for p in root.iterdir() if _valid_location(p.name))
    except OSError:
        return []
    found = []
    for p in entries:
        try:
            if p.is_symlink() or not p.is_dir():
                continue
            separate = p.stat().st_dev != backup_dir.stat().st_dev
        except OSError:
            continue  # e.g. a network share whose server is off
        found.append({"name": p.name, "writable": os.access(p, os.R_OK | os.W_OK | os.X_OK),
                      "separate": separate})
    return found


def claim_location(root: Path, name: str) -> None:
    """Mark a folder as a backup location, checking that it can be written to.

    The marker tells the real drive from the empty folder left behind when it
    is unplugged. Raises OSError if the folder can't be used.
    """
    folder = root / name
    if not name or not _valid_location(name) or folder.is_symlink() or not folder.is_dir():
        raise OSError("not a folder in the backup locations")
    probe = folder / f"{MARKER}.{uuid.uuid4().hex}"
    probe.write_text("C&R Vault stores backups in this folder.\n", encoding="utf-8")
    os.replace(probe, folder / MARKER)


def destination(settings: dict, backup_dir: Path, root: Path) -> Path:
    """The folder backups go to. Raises RuntimeError if it isn't there."""
    name = settings["location"]
    if not name:
        return backup_dir
    folder = root / name
    try:
        if not folder.is_symlink() and (folder / MARKER).is_file():
            return folder
    except OSError:
        pass
    raise RuntimeError(
        f"The backup location '{name}' is not available. If it is a drive or network share, "
        "reconnect it and restart C&R Vault. To use a new one, choose it again.")


# ── Reading backups ───────────────────────────────────────────────────────────

def list_backups(folder: Path) -> list:
    """Automatic backups, newest first, as (name, size_bytes).

    The size of an incremental backup doesn't include its uploaded files.
    """
    try:
        found = [p for p in folder.iterdir() if NAME_RE.match(p.name)]
        # The timestamp in the name decides the order, whatever the file type.
        return [(p.name, p.stat().st_size)
                for p in sorted(found, key=lambda p: p.stem, reverse=True)]
    except OSError:  # missing or unreadable: the page must still open
        return []


def storage_used(folder: Path) -> int:
    """Total size in bytes of the automatic backups in `folder`."""
    total = sum(size for _, size in list_backups(folder))
    for f in _stored_files(folder):
        try:
            total += f.stat().st_size
        except OSError:
            pass
    return total


def _stored_files(folder: Path) -> list:
    """Every file in the file store."""
    try:
        return [f for sub in (folder / FILE_STORE).iterdir() if sub.is_dir()
                for f in sub.iterdir() if HASH_RE.match(f.name)]
    except OSError:
        return []


def _stored_path(folder: Path, digest: str) -> Path:
    if not HASH_RE.match(digest):
        raise ValueError("invalid file reference in backup")
    return folder / FILE_STORE / digest[:2] / digest


def _hash_file(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_file_list(snapshot: Path) -> list:
    """The uploaded files in an incremental backup. Raises if it is damaged."""
    with zipfile.ZipFile(snapshot) as zf:
        files = json.loads(zf.read(FILE_LIST))["files"]
    for entry in files:
        if not HASH_RE.match(entry["sha256"]) or not isinstance(entry["path"], str):
            raise ValueError("invalid file list in backup")
    return files


def build_full_zip(folder: Path, name: str, target: Path) -> list:
    """Turn an incremental backup into an ordinary full backup zip.

    Every file is checked against its SHA-256. Files that are missing or
    damaged are left out, and their paths returned, so that one bad photo
    doesn't make the records unrecoverable.
    """
    missing = []
    snapshot = folder / name
    with zipfile.ZipFile(snapshot) as src, zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as out:
        [dump] = [n for n in src.namelist() if n.endswith(".sql")]
        out.writestr(dump, src.read(dump), zipfile.ZIP_DEFLATED)
        for entry in read_file_list(snapshot):
            try:
                data = _stored_path(folder, entry["sha256"]).read_bytes()
            except OSError:
                data = None
            if data is None or hashlib.sha256(data).hexdigest() != entry["sha256"]:
                missing.append(entry["path"])
            else:
                out.writestr("uploads/" + entry["path"], data)
    return missing


# ── Writing backups ───────────────────────────────────────────────────────────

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


def _check_space(folder: Path, needed: int) -> None:
    free = shutil.disk_usage(folder).free
    if free - needed < MIN_FREE_BYTES:
        raise RuntimeError(
            f"Not enough disk space: the backup needs up to {needed / 1024**2:.0f} MB, "
            f"{free / 1024**2:.0f} MB is free, and 1 GB must stay free. "
            "Keep fewer backups or free up space.")


def fingerprint(dump: bytes) -> str:
    """Hash a database dump, leaving out what differs without a real change.

    That is pg_dump's random \\restrict token, and the audit entries about
    backups themselves (otherwise each manual backup would be a reason for
    the next one). They are saved with the next change to anything else.
    """
    digest = hashlib.sha256()
    in_copy, entity_column = False, None
    for line in dump.split(b"\n"):
        if in_copy:
            if line == b"\\.":
                in_copy, entity_column = False, None
            elif entity_column is not None:
                fields = line.split(b"\t")
                if len(fields) > entity_column and fields[entity_column] == b"backup":
                    continue
        elif line.startswith((b"\\restrict ", b"\\unrestrict ",
                              b"SELECT pg_catalog.setval('public.audit_log_id_seq'")):
            continue
        elif line.startswith(b"COPY ") and line.endswith(b" FROM stdin;"):
            in_copy = True
            if line.startswith(b"COPY public.audit_log ("):
                columns = line[line.index(b"(") + 1:line.index(b")")].split(b", ")
                entity_column = columns.index(b"entity_type") if b"entity_type" in columns else None
        digest.update(line + b"\n")
    return digest.hexdigest()


def _unchanged_since(folder: Path, dump: bytes, files: Optional[list]) -> Optional[str]:
    """Name of the newest backup if it already holds exactly this data.

    `files` is None for a database-only backup. Anything that can't be read
    counts as changed, so a damaged backup is always followed by a new one.
    """
    backups = list_backups(folder)
    if not backups:
        return None
    name = backups[0][0]
    try:
        if files is None:
            if not name.endswith(".sql"):
                return None
            saved = (folder / name).read_bytes()
        else:
            if not name.endswith(".snapshot"):
                return None
            contents = [{(e["path"], e["sha256"]) for e in entries}
                        for entries in (files, read_file_list(folder / name))]
            if contents[0] != contents[1]:
                return None
            with zipfile.ZipFile(folder / name) as zf:
                [member] = [n for n in zf.namelist() if n.endswith(".sql")]
                saved = zf.read(member)
        _check_dump(saved)
    except Exception:
        return None
    return name if fingerprint(saved) == fingerprint(dump) else None


def _folder_mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def _set_access(folder: Path, path: Path, is_dir: bool = False) -> None:
    """Decide who can open a file or subfolder of the backup folder.

    Built-in storage is private to the app: backups hold personal data and
    password hashes. In a location the admin chose, the permissions of that
    folder apply, so whoever has access to the share can use the files.
    Some drives and shares don't support permissions; that is fine.
    """
    try:
        mode = _folder_mode(folder) if (folder / MARKER).exists() else 0
        mode = mode | 0o700 if is_dir else mode & 0o666 | 0o600
        if not path.exists() or _folder_mode(path) != mode:
            os.chmod(path, mode)
    except OSError:
        pass


def _update_access(folder: Path) -> None:
    """Bring existing backup files in a chosen location in line (_set_access)."""
    if not (folder / MARKER).exists():
        return
    store = folder / FILE_STORE
    files = _stored_files(folder)
    for path in {store, *(f.parent for f in files)}:
        _set_access(folder, path, is_dir=True)
    for path in [folder / MARKER, *files, *(folder / name for name, _ in list_backups(folder))]:
        _set_access(folder, path)


def _remove_damaged(folder: Path) -> int:
    """Re-read every stored file and delete those that no longer match."""
    damaged = 0
    for f in _stored_files(folder):
        if _hash_file(f) != f.name:
            f.unlink()
            damaged += 1
    return damaged


def _store_file(folder: Path, source: Path) -> tuple:
    """Copy one uploaded file into the store. Returns (sha256, was_new)."""
    store = folder / FILE_STORE
    incoming = store / "incoming.partial"
    digest = hashlib.sha256()
    with open(source, "rb") as src, open(incoming, "wb") as out:
        _set_access(folder, incoming)
        while chunk := src.read(1024 * 1024):
            digest.update(chunk)
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())
    name = digest.hexdigest()
    target = _stored_path(folder, name)
    if target.exists() and target.stat().st_size == incoming.stat().st_size:
        incoming.unlink()  # another upload with the same contents
        return name, False
    if _hash_file(incoming) != name:
        raise RuntimeError("A file was damaged while it was being copied.")
    target.parent.mkdir(exist_ok=True)
    _set_access(folder, target.parent, is_dir=True)
    os.replace(incoming, target)
    return name, True


def _store_uploads(folder: Path, upload_dir: Path, dump_size: int) -> tuple:
    """Copy new and changed uploads. Returns (file list, new files, new bytes)."""
    store = folder / FILE_STORE
    store.mkdir(exist_ok=True)
    _set_access(folder, store, is_dir=True)

    # A file with the same path, size and time as in the last backup is
    # unchanged, provided its stored copy is still there.
    known = {}
    for name, _ in list_backups(folder):
        if name.endswith(".snapshot"):
            try:
                known = {e["path"]: e for e in read_file_list(folder / name)}
                break
            except Exception:
                continue  # damaged: try an older one
    files, changed, needed = [], [], dump_size
    for f in sorted(upload_dir.rglob("*")) if upload_dir.exists() else []:
        try:
            if not f.is_file():
                continue
            info = f.stat()
        except FileNotFoundError:
            continue
        entry = {"path": f.relative_to(upload_dir).as_posix(),
                 "size": info.st_size, "mtime_ns": info.st_mtime_ns}
        old = known.get(entry["path"])
        if old and (old["size"], old["mtime_ns"]) == (entry["size"], entry["mtime_ns"]):
            stored = _stored_path(folder, old["sha256"])
            if stored.exists() and stored.stat().st_size == entry["size"]:
                files.append({**entry, "sha256": old["sha256"]})
                continue
        changed.append((f, entry))
        needed += info.st_size

    _check_space(folder, needed)
    new_files = new_bytes = 0
    for f, entry in changed:
        try:
            digest, was_new = _store_file(folder, f)
        except FileNotFoundError:
            if f.exists():
                raise  # the store is what's missing, not the upload
            continue  # deleted by a user while the backup was running
        files.append({**entry, "sha256": digest})
        if was_new:
            new_files += 1
            new_bytes += entry["size"]
    return files, new_files, new_bytes


def _prune(folder: Path, keep_days: int, newest: str, now: datetime) -> None:
    """Remove old backups, then stored files that no backup uses any more.

    Kept: everything from the last 24 hours, and the last backup of each of
    the newest `keep_days` days that have one. Counting days with backups,
    not calendar days, means a long pause never removes anything.
    """
    days = {}
    keep = {newest}  # never pruned, even if a wrong clock dated it early
    for name, _ in list_backups(folder):  # newest first
        days.setdefault(name[13:21], name)
        try:
            made = datetime.strptime(name[13:28], "%Y%m%d_%H%M%S")
        except ValueError:
            continue
        if abs(now.replace(tzinfo=None) - made) < timedelta(hours=24):
            keep.add(name)
    keep.update(days[d] for d in sorted(days, reverse=True)[:keep_days])
    for name, _ in list_backups(folder):
        if name not in keep:
            (folder / name).unlink(missing_ok=True)

    _remove_unused_files(folder)


def _remove_unused_files(folder: Path) -> int:
    """Remove stored files that no backup uses any more; return the bytes freed.

    If the folder or any backup's file list can't be read, this raises and no
    stored file is removed. That is why it doesn't use list_backups(), which
    returns an empty list for an unreachable folder.
    """
    used = {e["sha256"] for p in list(folder.iterdir())
            if NAME_RE.match(p.name) and p.name.endswith(".snapshot")
            for e in read_file_list(p)}
    freed = 0
    for f in _stored_files(folder):
        if f.name not in used:
            size = f.stat().st_size
            f.unlink(missing_ok=True)
            freed += size
    return freed


def delete_backups(folder: Path, names: list) -> tuple:
    """Delete the chosen backups, then stored files that only they used.

    Returns (names deleted, bytes freed, problem or None). Raises ValueError,
    with nothing deleted, unless every name is a backup in this folder and at
    least one other backup remains.
    """
    sizes = dict(list_backups(folder))
    names = sorted(set(names))
    if not names:
        raise ValueError("Select the backups to delete first.")
    if any(name not in sizes for name in names):
        raise ValueError("The list of backups has changed. Nothing was deleted; check it and try again.")
    if len(names) == len(sizes):
        raise ValueError("At least one backup must be kept. Nothing was deleted.")
    deleted, freed = [], 0
    try:
        for name in names:
            (folder / name).unlink(missing_ok=True)
            deleted.append(name)
            freed += sizes[name]
    except OSError as e:
        return deleted, freed, f"{name} could not be deleted: {e.strerror or e}"
    try:
        freed += _remove_unused_files(folder)
    except Exception as e:
        return deleted, freed, f"Photos and documents that only they used could not be cleaned up: {e}"
    return deleted, freed, None


def run(find_folder: Callable[[], Path], upload_dir: Path, dump_database: Callable[[], bytes],
        settings: dict, status: dict) -> dict:
    """Make one backup and prune old ones. Returns the new status.

    Never raises: a failure is reported in the status, and existing backups
    are left alone.
    """
    started = now_local()
    result = {"last_attempt": started.isoformat(timespec="seconds"),
              "last_success": status.get("last_success"),
              "last_verified": status.get("last_verified"), "ok": False}
    partial, damaged = None, 0
    try:
        folder = find_folder()
        folder.mkdir(parents=True, exist_ok=True)
        for leftover in folder.glob("crvault_auto_*.partial"):
            leftover.unlink(missing_ok=True)  # from a run cut short by a restart

        _update_access(folder)

        dump = dump_database()
        _check_dump(dump)
        full = settings["contents"] == "full"
        stamp = started.strftime("%Y%m%d_%H%M%S")
        name = f"crvault_auto_{stamp}.{'snapshot' if full else 'sql'}"
        summary, files = "", None
        if full:
            verified = _time(status, "last_verified")
            if verified is None or not timedelta(0) <= started - verified < VERIFY_EVERY:
                # Damaged copies are removed here and made again below.
                damaged = _remove_damaged(folder)
                result["last_verified"] = result["last_attempt"]
            files, new_files, new_bytes = _store_uploads(folder, upload_dir, len(dump))
            summary = (f" {new_files} new file{'' if new_files == 1 else 's'}"
                       f" ({new_bytes / 1024**2:.1f} MB), {len(files) - new_files} already stored.")
        else:
            _check_space(folder, len(dump))

        same_as = _unchanged_since(folder, dump, files)
        if same_as:
            name = same_as
        else:
            partial = folder / (name + ".partial")
            with open(partial, "wb") as out:
                _set_access(folder, partial)
                if full:
                    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
                        zf.writestr(f"crvault_db_{stamp}.sql", dump)
                        zf.writestr(FILE_LIST, json.dumps({"version": 1, "files": files}))
                else:
                    out.write(dump)
                out.flush()
                os.fsync(out.fileno())
            if full:
                with zipfile.ZipFile(partial) as zf:
                    bad = zf.testzip()
                if bad:
                    raise RuntimeError(f"The backup file is damaged ({bad}).")
            elif partial.stat().st_size != len(dump):
                raise RuntimeError("The backup file is incomplete.")
            os.replace(partial, folder / name)
    except Exception as e:
        try:
            if partial is not None:
                partial.unlink(missing_ok=True)
        except OSError:
            pass
        result["message"] = str(e)[:400] or type(e).__name__
        return result

    result.update(ok=True, last_success=result["last_attempt"], file=name,
                  message=(f"No changes since {name}, so no new backup was needed." if same_as
                           else f"Saved {name}.{summary}"))
    if damaged:
        result["message"] += (f" {damaged} stored file(s) had been damaged on the disk and were "
                              "replaced if the original still exists. The disk may be failing.")
    try:
        _prune(folder, settings["keep"], name, started)
    except Exception as e:
        result["message"] += f" Old backups could not be cleaned up: {e}"
    return result
