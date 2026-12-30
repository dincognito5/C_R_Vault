"""
main.py — C&R Vault Application Entry Point

FastAPI application defining all HTTP routes for the C&R Vault firearms
inventory system. Organized into the following sections:

    Startup         — Database initialization and default admin creation
    Auth Routes     — Login, logout
    Dashboard       — Summary statistics and recent acquisitions
    Firearms        — CRUD, file upload, attachment management
    FFLs            — Licensed dealer records
    Individuals     — Private party records
    Reports         — ATF A&D record and insurance valuation PDFs
    Backup/Restore  — pg_dump export and psql restore via background thread
    Settings        — User profile, user management

Security model:
    - All routes require authentication via JWT cookie (get_current_user)
    - Write operations additionally require role "write" or "admin" (require_write)
    - Admin-only operations (user management, backup) check user.role == "admin"
    - File paths are validated against UPLOAD_DIR to prevent path traversal
    - Sort columns are whitelisted to prevent ORM attribute exposure
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import asyncio
import json
import logging
import os
import re
import threading
import time
from contextlib import asynccontextmanager
import uuid
import shutil
import subprocess
import zipfile
import tempfile
import io
from datetime import date, timedelta, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit
from typing import Optional, List

from fastapi import (
    FastAPI, Request, Depends, Form, File, UploadFile,
    HTTPException, Query, Response
)
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, StreamingResponse, PlainTextResponse
from starlette.background import BackgroundTask
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import or_, desc, asc, cast, Boolean, Integer, case

from app import autobackup, parties
from app.database import get_db, init_db
from app.models import Firearm, FFL, Individual, Attachment, User, FirearmType, AcquisitionType, DispositionType, FFLDirectory, FFLLicenseHistory, UserLicenseHistory, AuditLog
from app.auth import (
    verify_password, hash_password,
    get_current_user, ACCESS_TOKEN_EXPIRE_MINUTES,
    is_placeholder, MIN_PASSWORD_LENGTH,
    token_for, revoke_sessions,
)
from app.reports import (
    generate_ad_record, generate_insurance_report, generate_firearm_summary,
)

from dotenv import load_dotenv
load_dotenv()

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./app/static/uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def require_write(user: User):
    """Raise HTTP 403 if the user lacks write or admin role.

    Called at the top of any route that modifies data. Read-only users
    will receive a 403 Forbidden response rather than a redirect.

    Args:
        user: The authenticated User from get_current_user().

    Raises:
        HTTPException: 403 if user.role is "read".
    """
    if user.role not in ("write", "admin"):
        raise HTTPException(status_code=403, detail="Write access required")


def require_admin(user: User):
    """Raise HTTP 403 unless the user is an admin.

    Used for permanently deleting firearms, FFLs and individuals: A&D
    records must normally be kept, so only admins can remove them (for
    example, entries created by mistake or during testing).
    """
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")


def _clean_url(value: str) -> Optional[str]:
    """Normalize a user-entered web link, allowing only http(s) URLs.

    A bare address like "www.example.com/item" gets "https://" prepended.
    Any other scheme (javascript:, data:, file:, ...) is rejected and
    returns None, so stored links can never execute script when clicked.
    """
    value = (value or "").strip()
    if not value:
        return None
    lower = value.lower()
    if lower.startswith(("http://", "https://")):
        return value
    if ":" in value.split("/", 1)[0]:
        return None  # some other scheme, e.g. javascript:alert(1)
    return "https://" + value


def _item_number_order():
    """ORDER BY expression that sorts item numbers numerically.

    Item numbers are stored as text, so a plain sort gives 1, 10, 100, 2.
    Purely numeric values sort by their integer value; anything else sorts
    after them (and then by its text, via a secondary order_by).
    """
    return case(
        (Firearm.item_number.op('~')(r'^[0-9]+$'), cast(Firearm.item_number, Integer)),
        else_=999999,
    )


def _content_disposition(disposition: str, filename: Optional[str]) -> str:
    """Build a Content-Disposition header that is safe for any file name.

    Header values are limited to latin-1, so a name like "\u010cesk\u00e1.pdf"
    can't go in directly. Browsers use the encoded filename*= form (RFC 6266);
    the plain filename= is an ASCII fallback for old clients.
    """
    name = filename or "file"
    fallback = re.sub(r'[^A-Za-z0-9 ._()-]', "_", name)
    return (f'{disposition}; filename="{fallback}"; '
            f"filename*=UTF-8''{quote(name, safe='', errors='replace')}")


def _form_date(form, key: str, label: str, errors: list, required: bool = False) -> Optional[date]:
    """Read a date from a submitted form.

    Returns None for an empty field. If the value isn't a real date (or is
    missing but required), a message is added to `errors`, so the caller can
    show the form again instead of failing or silently dropping the date.
    """
    raw = (form.get(key) or "").strip()
    if not raw:
        if required:
            errors.append(f"{label} is required.")
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        errors.append(f"{label} is not a valid date.")
        return None


def _item_number_error(db: Session, number: str, exclude_id: Optional[int] = None) -> Optional[str]:
    """Say why an item number can't be used, or return None if it can.

    exclude_id is the firearm being edited, which may keep its own number.
    """
    limit = Firearm.item_number.type.length
    if not number:
        return "Item Number is required."
    if len(number) > limit:
        return f"Item Number can be at most {limit} characters."
    q = db.query(Firearm.id).filter(Firearm.item_number == number)
    if exclude_id is not None:
        q = q.filter(Firearm.id != exclude_id)
    if q.first():
        return f"Item Number {number} is already in use by another firearm."
    return None


def _ffl_number_error(db: Session, number: str, exclude_id: Optional[int] = None) -> Optional[str]:
    """Say why an FFL number can't be used, or return None if it can."""
    q = db.query(FFL.id).filter(FFL.ffl_number == number)
    if exclude_id is not None:
        q = q.filter(FFL.id != exclude_id)
    if q.first():
        return f"FFL Number {number} is already on file for another dealer."
    return None


# Shown when the database refuses a save for a reason other than a duplicate.
SAVE_REFUSED = ("The record could not be saved. A linked dealer or individual "
                "may have been removed. Check the entries and try again.")


def _next_item_number(db: Session) -> str:
    """Suggest the number after the highest numeric item number in use."""
    used = [int(n) for (n,) in db.query(Firearm.item_number)
            if n and n.isascii() and n.isdigit()]
    return f"{max(used, default=0) + 1:04d}"


def _safe_upload_path(filename: str) -> Path:
    """Resolve a stored filename to an absolute path, verifying it stays within UPLOAD_DIR.

    Prevents path traversal attacks where a malicious filename like
    "../../etc/passwd" could escape the upload directory.

    Args:
        filename: The stored filename (UUID-based) from the database.

    Returns:
        Resolved absolute Path object.

    Raises:
        HTTPException: 400 if the resolved path escapes UPLOAD_DIR.
    """
    path = _contained_path(UPLOAD_DIR, filename)
    if path is None:
        raise HTTPException(status_code=400, detail="Invalid file path")
    return path


def _contained_path(base: Path, relative: str) -> Optional[Path]:
    """Resolve `relative` under `base`, or return None if it would escape `base`.

    Rejects absolute paths, drive letters and any ".." traversal: the fully
    resolved result must be `base` itself or inside it. (A plain string
    prefix check is not enough, since "/app/uploads2" starts with
    "/app/uploads".)
    """
    base_resolved = base.resolve()
    candidate = Path(relative)
    if candidate.is_absolute() or candidate.drive or candidate.root:
        return None
    resolved = (base_resolved / candidate).resolve()
    if resolved == base_resolved or not resolved.is_relative_to(base_resolved):
        return None
    return resolved

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Run startup() once when the server starts (replaces @app.on_event)."""
    startup()
    stop = threading.Event()
    if os.getenv("BACKUP_SCHEDULER", "on") != "off":  # tests turn it off
        threading.Thread(target=_backup_loop, args=(stop,), daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="C&R Vault", version="1.13.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")


# ── Login rate limiting ───────────────────────────────────────────────────────
# Simple in-memory brute-force protection. Adequate for a self-hosted,
# single-instance deployment. Tracks failed login attempts per client IP and
# enforces a temporary lockout once the threshold is exceeded. State is held in
# process memory and resets on restart (acceptable for this use case).

import threading
import time as _time

MAX_LOGIN_ATTEMPTS = 5            # failures allowed within the window
LOGIN_WINDOW_SECONDS = 15 * 60    # rolling window for counting failures
LOGIN_LOCKOUT_SECONDS = 15 * 60   # how long the lockout lasts once tripped

_login_attempts = {}              # ip -> list of failure timestamps
_login_lock = threading.Lock()


# Reverse proxies whose X-Forwarded-For header may be trusted, as a
# comma-separated list of IPs in the TRUSTED_PROXIES environment variable.
# Empty by default: C&R Vault is normally reached directly (LAN or Tailscale),
# and trusting the header from anyone would let a client choose its own IP,
# bypassing the login lockout and forging addresses in the audit log.
TRUSTED_PROXIES = {
    ip.strip() for ip in os.getenv("TRUSTED_PROXIES", "").split(",") if ip.strip()
}


def _client_ip(request: Request) -> str:
    """Resolve the client IP used for login rate limiting and the audit log.

    Uses the direct socket address. X-Forwarded-For is honored only when the
    direct peer is listed in TRUSTED_PROXIES; then the right-most address that
    is not itself a trusted proxy is used, since a client can prepend any
    values it likes to the left of the header.
    """
    peer = request.client.host if request.client else "unknown"
    if peer not in TRUSTED_PROXIES:
        return peer
    xff = request.headers.get("x-forwarded-for", "")
    hops = [h.strip() for h in xff.split(",") if h.strip()]
    for hop in reversed(hops):
        if hop not in TRUSTED_PROXIES:
            return hop
    return peer


def _is_rate_limited(ip: str):
    """Return (locked, retry_after_seconds) for the given IP."""
    now = _time.time()
    with _login_lock:
        timestamps = _login_attempts.get(ip, [])
        # Drop entries outside the rolling window
        timestamps = [t for t in timestamps if now - t < LOGIN_WINDOW_SECONDS]
        _login_attempts[ip] = timestamps
        if len(timestamps) >= MAX_LOGIN_ATTEMPTS:
            oldest = min(timestamps)
            retry_after = int(LOGIN_LOCKOUT_SECONDS - (now - oldest))
            if retry_after > 0:
                return True, retry_after
            # Lockout expired — clear and allow
            _login_attempts[ip] = []
    return False, 0


def _record_failed_login(ip: str) -> None:
    """Record a failed login attempt timestamp for an IP."""
    now = _time.time()
    with _login_lock:
        _login_attempts.setdefault(ip, []).append(now)


def _clear_login_attempts(ip: str) -> None:
    """Clear failed-attempt history for an IP after a successful login."""
    with _login_lock:
        _login_attempts.pop(ip, None)


# ── Cross-site request forgery (CSRF) protection ─────────────────────────────
# Every state-changing request (POST and friends) must come from a page served
# by C&R Vault itself. Browsers attach an Origin header to every form
# submission and fetch; it names the site the request came from and cannot be
# forged by a web page. A request whose Origin (or, from very old browsers,
# Referer) doesn't match this server's own address is refused. This covers the
# gap SameSite=Lax cookies leave: other services on the same host (a different
# port on the same server or LAN address) count as "same site" for cookies.

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _request_origin_ok(request: Request) -> bool:
    """True if an unsafe request's Origin/Referer matches the Host it was sent to."""
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source or source == "null":
        return False
    parts = urlsplit(source)
    host = (request.headers.get("host") or "").lower()
    return bool(parts.scheme in ("http", "https") and parts.netloc and host
                and parts.netloc.lower() == host)


@app.middleware("http")
async def csrf_protection(request: Request, call_next):
    """Refuse cross-site state-changing requests (see _request_origin_ok)."""
    if request.method in UNSAFE_METHODS and not _request_origin_ok(request):
        return PlainTextResponse(
            "Request refused: it did not come from a C&R Vault page. "
            "Reload the page and try again.", status_code=403)
    return await call_next(request)


# ── Security headers ──────────────────────────────────────────────────────────
@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Add defensive HTTP response headers to every response.

    - X-Frame-Options / frame-ancestors: prevent clickjacking via framing.
    - X-Content-Type-Options: stop MIME-sniffing of responses.
    - Referrer-Policy: don't leak full URLs to external sites.
    - Content-Security-Policy: restrict resource loading. 'unsafe-inline' is
      permitted for styles and scripts because the templates use inline styles
      and small inline scripts; everything else is locked to same-origin.
    """
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    return response


# ── Audit logging ─────────────────────────────────────────────────────────────
def write_audit(db: Session, *, username: str, action: str, entity_type: str,
                entity_id="", detail: str = "", request: Request = None,
                limit: Optional[int] = 1000) -> None:
    """Append an entry to the audit log. See write_audit_changes() for edits.

    Best-effort: any failure here must never block the underlying action, so
    the write is wrapped in a try/except. Call this after the main change has
    been staged but before/after commit as convenient — it adds to the same
    session.

    Args:
        db:          Active SQLAlchemy session.
        username:    Acting user's username (or "system"/"anonymous").
        action:      create | update | delete | login | login_failed | restore | patch | etc.
        entity_type: firearm | ffl | individual | user | auth | backup | etc.
        entity_id:   Identifier of the affected record, if applicable.
        detail:      Short human-readable description.
        request:     Optional request, used to capture the client IP.
        limit:       Longest detail to store. None only for edits and files,
                     whose values and names are already limited one by one.
    """
    try:
        ip = _client_ip(request) if request is not None else ""
        db.add(AuditLog(
            username=username or "",
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id != "" else "",
            detail=detail[:limit] if detail else "",
            ip_address=ip,
        ))
    except Exception:
        # Auditing must never break the primary operation.
        pass


# Columns that say nothing about an edit: set by the app, or following from
# another column (is_active is simply "no disposal date").
AUDIT_SKIP = {"id", "created_at", "updated_at", "is_active", "acquired_from_saved_on",
              "acquired_from_saved_how", "disposed_to_saved_on", "disposed_to_saved_how"}

# The profile columns to record. An allow-list, so that the password hash can
# never end up in the log.
AUDIT_PROFILE = ("full_name", "ffl_number", "license_expiration", "address_line1", "address_line2",
                 "city", "state", "zip_code", "phone")

# Column names that don't read well with "_" replaced by a space
AUDIT_LABELS = {
    "ffl_number": "FFL number", "acquired_from_ffl_id": "acquired from FFL",
    "acquired_from_individual_id": "acquired from individual", "disposed_to_ffl_id": "disposed to FFL",
    "disposed_to_individual_id": "disposed to individual", "is_nfa": "NFA",
    "nfa_transfer_type": "NFA transfer type", "is_curio_relic": "C&R", "listing_url": "listing URL",
    "cr_eligibility_note": "C&R eligibility note", "stock_grip": "stock/grip", "caliber_gauge": "caliber/gauge",
    **{f"{side}_saved_{part}": f"{side.replace('_', ' ')}, recorded {part.replace('_', ' ')}"
       for side, parts in parties.PARTS.items() for part in parts},
    "dl_number": "DL number", "dl_state": "DL state", "dl_expiration": "DL expiration",
}
AUDIT_VALUE_MAX = 5000  # longer values are shortened, with their length noted


def _audit_name(record) -> str:
    """How the audit log refers to a firearm, dealer or individual."""
    if isinstance(record, Firearm):
        return f"{record.manufacturer} {record.model} S/N:{record.serial_number}"
    if isinstance(record, Individual):
        return f"{record.first_name} {record.last_name}"
    return record.business_name


def _audit_text(value) -> str:
    """A value as shown in the audit log, always on one line."""
    if value is None or value == "":
        return "(empty)"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.2f}"
    if isinstance(value, (int, date)):
        return str(value)
    text = " / ".join(str(getattr(value, "value", value)).splitlines())
    if len(text) > AUDIT_VALUE_MAX:
        return f'"{text[:AUDIT_VALUE_MAX]}..." ({len(str(value))} characters)'
    return f'"{text}"'


def _audit_values(db: Session, record, columns=None) -> dict:
    """The record's current values, to compare against after an edit.

    A linked dealer or individual is given by name, because the name still
    means something after that record has been deleted.
    """
    values = {}
    for column in record.__table__.columns:
        key = column.key
        if key in AUDIT_SKIP or (columns is not None and key not in columns):
            continue
        value = getattr(record, key)
        if column.foreign_keys and value is not None:
            model = FFL if key.endswith("_ffl_id") else Individual
            linked = db.get(model, value)
            value = f"{_audit_name(linked)} (record {value})" if linked else f"record {value}"
        elif isinstance(column.type, Boolean):
            value = bool(value)
        values[key] = None if value == "" else value
    return values


def write_audit_changes(db: Session, *, user: User, request: Request, entity_type: str,
                        record, before: dict, summary: str, labels: Optional[dict] = None,
                        extra: tuple = ()) -> None:
    """Log an edit: the summary, then one line per changed value, old -> new.

    `before` is _audit_values() from before the edit; the same columns are
    compared now. `extra` holds further lines, such as "password changed".
    """
    labels = {**AUDIT_LABELS, **(labels or {})}
    after = _audit_values(db, record, columns=before)
    lines = [f"{labels.get(k, k.replace('_', ' '))}: {_audit_text(before[k])} -> {_audit_text(after[k])}"
             for k in before if before[k] != after[k]]
    lines += extra
    write_audit(db, username=user.username, action="update", entity_type=entity_type,
                entity_id=record.id, request=request, limit=None,
                detail="\n".join([summary, *lines]) if lines else f"{summary} (no changes)")


def format_phone(value: str) -> str:
    """Jinja2 filter: format a phone number as (XXX) XXX-XXXX for US numbers.

    Strips all non-digit characters, removes a leading country code "1" if
    present, then formats 10-digit numbers as (XXX) XXX-XXXX. Non-standard
    numbers (wrong digit count) are returned as-is.

    Usage in templates: {{ user.phone | phone }}

    Args:
        value: Raw phone number string from the database.

    Returns:
        Formatted phone string, or the original value if not a 10-digit US number.
    """
    if not value:
        return ""
    # Strip everything except digits
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    # Handle +1 country code
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    # Not a standard US number — return cleaned but unformatted
    return value


templates.env.filters["phone"] = format_phone


# ── Startup ───────────────────────────────────────────────────────────────────

def startup():
    """Application startup handler.

    Runs once when uvicorn starts. Creates all database tables if they
    do not exist (via SQLAlchemy metadata), then creates the default admin
    user if the users table is empty. Admin credentials are read from
    ADMIN_USERNAME and ADMIN_PASSWORD environment variables.
    """
    init_db()
    db = next(get_db())
    try:
        if db.query(User).count() == 0:
            # First start: create the admin account from ADMIN_PASSWORD, which
            # must be set to a real password, never a placeholder. Refusing to
            # start is safer than creating an admin with a publicly known
            # password (the .env.example placeholder) or an empty one.
            admin_password = os.getenv("ADMIN_PASSWORD", "")
            if is_placeholder(admin_password) or len(admin_password) < MIN_PASSWORD_LENGTH:
                raise RuntimeError(
                    "ADMIN_PASSWORD in .env is missing, still the example placeholder, "
                    f"or shorter than {MIN_PASSWORD_LENGTH} characters. Set a strong "
                    "password for the first admin account and start again."
                )
            admin = User(
                username=os.getenv("ADMIN_USERNAME") or "admin",
                hashed_password=hash_password(admin_password),
                full_name="Administrator",
                role="admin",
            )
            db.add(admin)
            db.commit()
        else:
            _warn_about_weak_passwords(db)
    finally:
        db.close()


# Passwords that must never stay in use: documented placeholders and the
# obvious defaults. Checked at startup (bcrypt makes this a few hundred ms per
# user, which is fine for a handful of accounts).
KNOWN_WEAK_PASSWORDS = (
    "change_me_strong_password", "change_me_use_a_strong_password", "changeme",
    "admin", "admin_password", "password", "password123",
)


def _warn_about_weak_passwords(db: Session) -> None:
    """Log a warning for any account still using a known default password."""
    for u in db.query(User).all():
        for pw in KNOWN_WEAK_PASSWORDS:
            try:
                if verify_password(pw, u.hashed_password):
                    print(f"[crvault] WARNING: user '{u.username}' still has a default "
                          "password. Change it in Settings -> Profile.", flush=True)
                    break
            except Exception:
                break


# ── Template Helpers ──────────────────────────────────────────────────────────

def flash(request: Request, message: str, category: str = "info"):
    if not hasattr(request.state, "flash_messages"):
        request.state.flash_messages = []
    request.state.flash_messages.append({"message": message, "category": category})


# ── Auth Routes ───────────────────────────────────────────────────────────────



@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    """Render the login page."""
    return templates.TemplateResponse(request, "login.html", {"request": request})


@app.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db)
):
    """Validate credentials and issue a signed JWT session cookie.

    On success, redirects to the dashboard. On failure, re-renders the
    login page with a generic error message (avoids username enumeration).

    Brute-force protection: failed attempts are tracked per client IP. After
    MAX_LOGIN_ATTEMPTS failures within the window, further attempts from that
    IP are refused until LOGIN_LOCKOUT_SECONDS have elapsed.
    """
    client_ip = _client_ip(request)

    # Check lockout before doing any work
    locked, retry_after = _is_rate_limited(client_ip)
    if locked:
        mins = max(1, retry_after // 60)
        return templates.TemplateResponse(request, "login.html", {
            "request": request,
            "error": f"Too many failed login attempts. Try again in about {mins} minute(s).",
        }, status_code=429)

    user = db.query(User).filter(User.username == username).first()
    if not user or not verify_password(password, user.hashed_password):
        _record_failed_login(client_ip)
        write_audit(db, username=username, action="login_failed",
                    entity_type="auth", detail="Failed login attempt",
                    request=request)
        db.commit()
        return templates.TemplateResponse(request, "login.html", {
            "request": request,
            "error": "Invalid username or password"
        }, status_code=401)

    # Successful login — clear any failed-attempt history for this IP
    _clear_login_attempts(client_ip)
    write_audit(db, username=user.username, action="login",
                entity_type="auth", detail="Successful login", request=request)
    db.commit()
    response = RedirectResponse(url="/", status_code=302)
    _set_session_cookie(response, user)
    return response


def _set_session_cookie(response: Response, user: User) -> None:
    """Attach a fresh session cookie for `user` (bound to their session generation)."""
    is_https = os.getenv("HTTPS", "false").lower() == "true"
    response.set_cookie(
        "access_token", token_for(user),
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True, samesite="lax",
        secure=is_https,
    )


@app.get("/logout")
def logout():
    """Clear the session cookie and redirect to the login page."""
    response = RedirectResponse(url="/login", status_code=302)
    response.delete_cookie("access_token")
    return response


# ── Dashboard ─────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Render the dashboard with summary statistics and recent acquisitions."""
    total = db.query(Firearm).filter(Firearm.is_active == True).count()
    nfa_count = db.query(Firearm).filter(Firearm.is_nfa == True, Firearm.is_active == True).count()
    cr_count = db.query(Firearm).filter(Firearm.is_curio_relic == True, Firearm.is_active == True).count()
    disposed = db.query(Firearm).filter(Firearm.is_active == False).count()
    recent = db.query(Firearm).order_by(desc(Firearm.date_acquired)).limit(5).all()
    active_firearms = db.query(Firearm).filter(Firearm.is_active == True).all()
    acquired_val  = sum(f.acquisition_price or 0 for f in active_firearms)
    estimated_val = sum(f.current_value or f.acquisition_price or 0 for f in active_firearms)

    # Own-license expiration reminder: shown when expired or within the window
    LICENSE_WARN_DAYS = 90
    license_days = None
    if user.license_expiration:
        license_days = (user.license_expiration - date.today()).days
    show_license_alert = license_days is not None and license_days <= LICENSE_WARN_DAYS

    return templates.TemplateResponse(request, "dashboard.html", {
        "request": request,
        "user": user,
        "license_days": license_days,
        "show_license_alert": show_license_alert,
        "backup_problem": _backup_problem() if user.role == "admin" else None,
        "stats": {
            "total": total,
            "nfa": nfa_count,
            "cr": cr_count,
            "disposed": disposed,
            "total_value": acquired_val,
            "acquired_value": acquired_val,
            "estimated_value": estimated_val,
        },
        "recent": recent,
    })


# ── Firearms - List ───────────────────────────────────────────────────────────

@app.get("/firearms", response_class=HTMLResponse)
def firearms_list(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    q: str = "",
    sort: str = "date_acquired",
    order: str = "desc",
    filter_type: str = "all",
    disposition: str = "active",
    page: int = 1,
    per_page: int = 25,
):
    """List firearms with search, filter, sort, and pagination support."""
    # Clamp per_page to allowed values; 9999 means "all"
    if per_page not in (25, 50, 100, 9999):
        per_page = 25
    # Disposition filter: active (default), disposed, or all
    if disposition not in ("active", "disposed", "all"):
        disposition = "active"
    query = db.query(Firearm).options(
        joinedload(Firearm.attachments),
        joinedload(Firearm.acquired_from_ffl),
        joinedload(Firearm.acquired_from_individual),
    )

    if disposition == "active":
        query = query.filter(Firearm.is_active == True)
    elif disposition == "disposed":
        query = query.filter(Firearm.is_active == False)
    # "all" applies no disposition filter

    if q:
        like = f"%{q}%"
        query = query.filter(or_(
            Firearm.manufacturer.ilike(like),
            Firearm.model.ilike(like),
            Firearm.serial_number.ilike(like),
            Firearm.item_number.ilike(like),
            Firearm.caliber_gauge.ilike(like),
            Firearm.notes.ilike(like),
        ))

    if filter_type == "nfa":
        query = query.filter(Firearm.is_nfa == True)
    elif filter_type == "cr":
        query = query.filter(Firearm.is_curio_relic == True)
    elif filter_type == "general":
        query = query.filter(Firearm.is_nfa == False, Firearm.is_curio_relic == False)

    ALLOWED_SORT_COLS = {
        "date_acquired", "item_number", "manufacturer",
        "model", "caliber_gauge", "acquisition_price"
    }
    if sort not in ALLOWED_SORT_COLS:
        sort = "date_acquired"
    sort_col = getattr(Firearm, sort)
    if order == "asc":
        if sort == 'item_number':
            # Sort numerically where possible, non-numeric values go last
            num_sort = case(
                (sort_col.op('~')(r'^[0-9]+$'), cast(sort_col, Integer)),
                else_=999999
            )
            query = query.order_by(asc(num_sort), asc(sort_col))
        else:
            query = query.order_by(asc(sort_col))
    else:
        if sort == 'item_number':
            num_sort = case(
                (sort_col.op('~')(r'^[0-9]+$'), cast(sort_col, Integer)),
                else_=999999
            )
            query = query.order_by(desc(num_sort), desc(sort_col))
        else:
            query = query.order_by(desc(sort_col))

    total_count = query.count()
    offset = (page - 1) * per_page
    firearms = query.offset(offset).limit(per_page).all()
    total_pages = (total_count + per_page - 1) // per_page

    return templates.TemplateResponse(request, "firearms_list.html", {
        "request": request,
        "user": user,
        "firearms": firearms,
        "q": q,
        "sort": sort,
        "order": order,
        "filter_type": filter_type,
        "disposition": disposition,
        "page": page,
        "per_page": per_page,
        "total_count": total_count,
        "total_pages": total_pages,
    })


# ── Firearms - Add / Edit ─────────────────────────────────────────────────────

def _firearm_form(request: Request, db: Session, user: User, firearm: Optional[Firearm] = None,
                  errors: Optional[list] = None) -> HTMLResponse:
    """Render the Add/Edit Firearm form.

    With `errors`, `firearm` holds the refused entries so nothing has to be
    retyped. It must not be attached to the session, or the queries below
    would try to save it.
    """
    return templates.TemplateResponse(request, "firearm_form.html", {
        "request": request,
        "user": user,
        "firearm": firearm,
        "errors": errors or [],
        "ffls": db.query(FFL).order_by(FFL.business_name).all(),
        "individuals": db.query(Individual).order_by(Individual.last_name).all(),
        "next_item_number": _next_item_number(db) if firearm is None else None,
        "firearm_types": [e.value for e in FirearmType],
        "acquisition_types": [e.value for e in AcquisitionType],
        "disposition_types": [e.value for e in DispositionType],
    }, status_code=400 if errors else 200)


@app.get("/firearms/new", response_class=HTMLResponse)
def firearm_new(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Render the Add Firearm form with next auto-generated item number."""
    return _firearm_form(request, db, user)


def _read_firearm_form(db: Session, form, exclude_id: Optional[int] = None) -> tuple:
    """Read and check a submitted firearm form. Returns (values, errors).

    Add and Edit both use this and _apply_firearm_values(), so a field can't
    be saved by one and ignored by the other. exclude_id is the firearm being
    edited, or None when adding.
    """
    def f(key):
        return (form.get(key) or "").strip()

    def number(key, kind):
        try:
            return kind(f(key)) if f(key) else None
        except ValueError:
            return None

    def choice(enum_type, key, default):
        return next((e for e in enum_type if e.value == f(key)), default)

    errors = []
    problem = _item_number_error(db, f("item_number"), exclude_id)
    if problem:
        errors.append(problem)
    for key, label in (("manufacturer", "Manufacturer"), ("model", "Model"),
                       ("serial_number", "Serial Number"), ("caliber_gauge", "Caliber / Gauge")):
        if not f(key):
            errors.append(f"{label} is required.")

    values = {
        "item_number": f("item_number"),
        "manufacturer": f("manufacturer"),
        "model": f("model"),
        "serial_number": f("serial_number"),
        "caliber_gauge": f("caliber_gauge"),
        "firearm_type": choice(FirearmType, "firearm_type", FirearmType.OTHER),
        "acquisition_type": choice(AcquisitionType, "acquisition_type", AcquisitionType.PURCHASE),
        "disposition_type": choice(DispositionType, "disposition_type", None),
        "date_acquired": _form_date(form, "date_acquired", "Date Acquired", errors, required=True),
        "tax_stamp_date": _form_date(form, "tax_stamp_date", "Tax Stamp Date", errors),
        "last_valued_date": _form_date(form, "last_valued_date", "Last Valued Date", errors),
        "date_disposed": _form_date(form, "date_disposed", "Date Disposed", errors),
        "is_nfa": bool(f("is_nfa")),
        "is_curio_relic": bool(f("is_curio_relic")),
        "listing_url": _clean_url(f("listing_url")),
        "capacity": number("capacity", int),
    }
    for key in ("acquired_from_ffl_id", "acquired_from_individual_id",
                "disposed_to_ffl_id", "disposed_to_individual_id"):
        values[key] = number(key, int)
    for key in ("acquisition_price", "tax_stamp_amount", "current_value", "disposition_price"):
        values[key] = number(key, float)
    for key in ("importer", "acquired_from_name", "nfa_transfer_type", "trust_name",
                "cr_eligibility_note", "country_of_manufacture", "barrel_length",
                "overall_length", "finish", "stock_grip", "action", "year_of_manufacture",
                "condition", "condition_notes", "location", "notes", "disposed_to_name"):
        values[key] = f(key) or None
    # Addresses are only submitted for an "Other" source or recipient. For a
    # linked dealer or individual, the address on their own record is used.
    # The date of birth and ID are for recipients without a license.
    if "disposed_to_birth_date" in form:
        values["disposed_to_birth_date"] = _form_date(
            form, "disposed_to_birth_date", "Recipient Date of Birth", errors)
    for key, label in (("acquired_from_address", "Acquired From Address"),
                       ("disposed_to_address", "Disposed To Address"),
                       ("disposed_to_identification", "Identification")):
        if key in form:
            values[key] = f(key) or None
            limit = getattr(Firearm, key).type.length
            if len(f(key)) > limit:
                errors.append(f"{label} can be at most {limit} characters.")
    values["is_active"] = not values["date_disposed"]

    # A new firearm with disposition details but no date would be saved as
    # still in the collection.
    if exclude_id is None and not f("date_disposed") and any(
            values.get(k) is not None for k in (
                "disposition_type", "disposed_to_ffl_id", "disposed_to_individual_id",
                "disposed_to_name", "disposed_to_address", "disposed_to_birth_date",
                "disposed_to_identification", "disposition_price")):
        errors.append("Date Disposed is required to record a disposition.")
    return values, errors


def _apply_firearm_values(firearm: Firearm, values: dict) -> None:
    """Copy the values from _read_firearm_form() onto a firearm.

    A stored address, date of birth or ID that wasn't submitted is kept,
    unless the person or dealer it belongs to has changed.
    """
    for prefix, details in (("acquired_from", ("address",)),
                            ("disposed_to", ("address", "birth_date", "identification"))):
        who = [f"{prefix}_{part}" for part in ("ffl_id", "individual_id", "name")]
        if any(getattr(firearm, k) != values[k] for k in who):
            for detail in details:
                setattr(firearm, f"{prefix}_{detail}", None)
        if any(getattr(firearm, k) != values[k] for k in who[:2]):
            parties.clear_details(firearm, prefix)
    for key, value in values.items():
        setattr(firearm, key, value)


@app.post("/firearms/new")
async def firearm_create(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Handle Add Firearm form submission. Creates a new Firearm record,
    including its disposition if the item has already left the collection."""
    require_write(user)
    values, errors = _read_firearm_form(db, await request.form())
    firearm = Firearm()
    _apply_firearm_values(firearm, values)
    if errors:
        return _firearm_form(request, db, user, firearm, errors)
    parties.save_details(db, firearm)
    db.add(firearm)
    try:
        db.commit()
    except IntegrityError:
        # Someone else saved the same number since the check above.
        db.rollback()
        return _firearm_form(request, db, user, firearm,
                             [_item_number_error(db, values["item_number"]) or SAVE_REFUSED])
    db.refresh(firearm)
    write_audit(db, username=user.username, action="create", entity_type="firearm",
                entity_id=firearm.id,
                detail=f"Added {firearm.manufacturer} {firearm.model} S/N:{firearm.serial_number}",
                request=request)
    db.commit()
    return RedirectResponse(url=f"/firearms/{firearm.id}", status_code=302)


@app.get("/firearms/{firearm_id}", response_class=HTMLResponse)
def firearm_detail(
    request: Request,
    firearm_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    error: str = "",
):
    """Render the firearm detail page with all fields and attachments."""
    firearm = db.query(Firearm).options(
        joinedload(Firearm.attachments),
        joinedload(Firearm.acquired_from_ffl),
        joinedload(Firearm.acquired_from_individual),
        joinedload(Firearm.disposed_to_ffl),
        joinedload(Firearm.disposed_to_individual),
    ).filter(Firearm.id == firearm_id).first()
    if not firearm:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(request, "firearm_detail.html", {
        "request": request,
        "user": user,
        "firearm": firearm,
        "error": error,
        "source": _party_view(firearm, "acquired_from"),
        "dest": _party_view(firearm, "disposed_to"),
    })


def _party_view(firearm: Firearm, side: str) -> dict:
    """What the firearm page shows about one side of a transfer."""
    view = {"side": side, **parties.details(firearm, side)}
    party = parties.linked_party(firearm, side)
    if party is not None:
        now = parties.current_details(party)
        view.update(
            url=f"/{'ffls' if isinstance(party, FFL) else 'individuals'}/{party.id}",
            is_ffl=isinstance(party, FFL),
            saved_on=getattr(firearm, f"{side}_saved_on"),
            how=getattr(firearm, f"{side}_saved_how"),
            # Only what differs, to point out a move, a renewal or a mistake
            now={p: now[p] for p in parties.PARTS[side] if now[p] != view[p]},
        )
    return view


@app.post("/firearms/{firearm_id}/saved-details")
async def firearm_saved_details(
    request: Request,
    firearm_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Correct the dealer's or individual's details recorded for one transaction,
    or (action=current) take over the ones on their own record."""
    require_write(user)
    form = await request.form()
    side = form.get("side", "")
    firearm = db.query(Firearm).filter(Firearm.id == firearm_id).first()
    party = parties.linked_party(firearm, side) if firearm and side in parties.PARTS else None
    if party is None:
        raise HTTPException(status_code=404)

    if form.get("action") == "current":
        values, how = parties.current_details(party), "entry"
    else:
        errors, how = [], "edited"
        values = {p: (form.get(p) or "").strip() or None for p in ("name", "address", "identification")}
        values["birth_date"] = _form_date(form, "birth_date", "Date of Birth", errors)
        if not values["name"]:
            errors.append("Name is required.")
        for part in ("name", "address", "identification"):
            if part in parties.PARTS[side]:
                limit = getattr(Firearm, f"{side}_saved_{part}").type.length
                if len(values[part] or "") > limit:
                    errors.append(f"{part.capitalize()} can be at most {limit} characters.")
        if errors:
            return RedirectResponse(status_code=302, url=f"/firearms/{firearm_id}?error="
                                                         + quote(" ".join(errors) + " Nothing was changed."))
    before = _audit_values(db, firearm)
    parties.set_details(firearm, side, values, how)
    for part in parties.PARTS[side]:
        # Values entered on the firearm itself would hide the ones saved here.
        if part != "name":
            setattr(firearm, f"{side}_{part}", None)
    write_audit_changes(db, user=user, request=request, entity_type="firearm", record=firearm,
                        before=before, summary=f"Corrected the recorded details of {_audit_name(firearm)}")
    db.commit()
    return RedirectResponse(url=f"/firearms/{firearm_id}", status_code=302)



@app.get("/firearms/{firearm_id}/summary")
def firearm_summary_pdf(
    firearm_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Generate and return a single-firearm summary PDF.

    Produces a portrait letter PDF with all firearm details, condition notes,
    valuation, NFA/C&R info, and all photo attachments embedded. Returns the
    PDF as an inline browser response for direct viewing/printing/saving.
    """
    from fastapi.responses import Response
    from sqlalchemy.orm import joinedload

    firearm = (
        db.query(Firearm)
        .options(
            joinedload(Firearm.attachments),
            joinedload(Firearm.acquired_from_ffl),
            joinedload(Firearm.acquired_from_individual),
            joinedload(Firearm.disposed_to_ffl),
            joinedload(Firearm.disposed_to_individual),
        )
        .filter(Firearm.id == firearm_id)
        .first()
    )
    if not firearm:
        raise HTTPException(status_code=404)

    pdf_bytes = generate_firearm_summary(firearm, user)

    safe_name = f"{firearm.manufacturer}_{firearm.model}_{firearm.serial_number}".replace(" ", "_")
    safe_name = "".join(c for c in safe_name if c.isalnum() or c in "_-")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": _content_disposition("inline", f"{safe_name}_summary.pdf")},
    )


@app.get("/firearms/{firearm_id}/edit", response_class=HTMLResponse)
def firearm_edit(
    request: Request,
    firearm_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Render the Edit Firearm form pre-populated with existing values."""
    firearm = db.query(Firearm).filter(Firearm.id == firearm_id).first()
    if not firearm:
        raise HTTPException(status_code=404)
    return _firearm_form(request, db, user, firearm)


@app.post("/firearms/{firearm_id}/edit")
async def firearm_update(
    request: Request,
    firearm_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Handle Edit Firearm form submission. Updates all fields including disposition."""
    require_write(user)
    firearm = db.query(Firearm).filter(Firearm.id == firearm_id).first()
    if not firearm:
        raise HTTPException(status_code=404)

    # Check everything before touching the record, so a refused save can't
    # leave a half-changed bound book entry.
    values, errors = _read_firearm_form(db, await request.form(), exclude_id=firearm_id)

    def refuse(firearm, messages):
        """Show the form again with the entries kept and nothing saved."""
        db.expunge(firearm)
        _apply_firearm_values(firearm, values)
        return _firearm_form(request, db, user, firearm, messages)

    if errors:
        return refuse(firearm, errors)
    before = _audit_values(db, firearm)
    _apply_firearm_values(firearm, values)
    parties.save_details(db, firearm)
    try:
        db.flush()
    except IntegrityError:
        # Someone else saved the same number since the check above.
        db.rollback()
        message = _item_number_error(db, values["item_number"], exclude_id=firearm_id) or SAVE_REFUSED
        firearm = db.query(Firearm).filter(Firearm.id == firearm_id).first()
        if not firearm:
            raise HTTPException(status_code=404)
        return refuse(firearm, [message])

    write_audit_changes(db, user=user, request=request, entity_type="firearm", record=firearm,
                        before=before, summary=f"Edited {_audit_name(firearm)}")
    db.commit()
    return RedirectResponse(url=f"/firearms/{firearm_id}", status_code=302)


@app.post("/firearms/{firearm_id}/delete")
def firearm_delete(
    request: Request,
    firearm_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete a firearm and all its attachment files from disk and database (admin only)."""
    require_admin(user)
    firearm = db.query(Firearm).options(
        joinedload(Firearm.attachments)
    ).filter(Firearm.id == firearm_id).first()
    if not firearm:
        raise HTTPException(status_code=404)
    # Delete all attachment files from disk
    for att in firearm.attachments:
        try:
            fp = _safe_upload_path(att.filename)
            if fp.exists():
                fp.unlink()
        except Exception:
            pass
    _desc = f"{firearm.manufacturer} {firearm.model} S/N:{firearm.serial_number}"
    db.delete(firearm)
    write_audit(db, username=user.username, action="delete", entity_type="firearm",
                entity_id=firearm_id, detail=f"Deleted {_desc}", request=request)
    db.commit()
    return RedirectResponse(url="/firearms", status_code=302)


# ── File Upload ───────────────────────────────────────────────────────────────

ALLOWED_EXTENSIONS = {
    "image/jpeg", "image/png", "image/gif", "image/webp",
    "application/pdf", "text/plain",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB


# Magic-byte signatures for the allowed file types. The uploaded file's actual
# leading bytes are checked against these so a file can't be disguised by simply
# setting a false Content-Type header (which is client-controlled).
def _sniff_mime(data: bytes, declared: str) -> bool:
    """Return True if the file's leading bytes match its declared MIME type.

    Covers the binary types we accept. Plain text and the legacy .doc format
    have no reliable single signature, so they're validated more loosely:
    text/plain must decode as UTF-8/Latin-1, and .doc must carry the OLE2
    compound-document header.
    """
    if not data:
        return False

    if declared == "image/jpeg":
        return data[:3] == b"\xff\xd8\xff"
    if declared == "image/png":
        return data[:8] == b"\x89PNG\r\n\x1a\n"
    if declared == "image/gif":
        return data[:6] in (b"GIF87a", b"GIF89a")
    if declared == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if declared == "application/pdf":
        return data[:5] == b"%PDF-"
    if declared == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        # .docx is a ZIP archive
        return data[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
    if declared == "application/msword":
        # Legacy .doc — OLE2 compound document magic
        return data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    if declared == "text/plain":
        try:
            data[:4096].decode("utf-8")
            return True
        except UnicodeDecodeError:
            try:
                data[:4096].decode("latin-1")
                return True
            except UnicodeDecodeError:
                return False
    return False


async def _save_uploads(db: Session, files: List[UploadFile], prefix: str, **owner) -> List[str]:
    """Check and store uploaded files; return the names of those accepted.

    Disallowed types, oversized files and files whose contents don't match
    their declared type are skipped. `owner` is the attachment's foreign key,
    e.g. firearm_id=5.
    """
    [owner_id] = owner.values()
    saved = []
    for file in files:
        if file.content_type not in ALLOWED_EXTENSIONS:
            continue
        contents = await file.read()
        if len(contents) > MAX_FILE_SIZE:
            continue
        if not _sniff_mime(contents, file.content_type):
            continue
        ext = Path(file.filename).suffix.lower()
        stored_name = f"{prefix}_{owner_id}_{uuid.uuid4().hex}{ext}"
        with open(UPLOAD_DIR / stored_name, "wb") as out:
            out.write(contents)
        db.add(Attachment(
            filename=stored_name,
            original_filename=file.filename,
            mime_type=file.content_type,
            file_size=len(contents),
            **owner,
        ))
        saved.append(file.filename)
    return saved


def _audit_upload(db: Session, user: User, request: Request, record, saved: List[str]) -> None:
    """Record which files were added to a firearm, dealer or individual."""
    if saved:
        write_audit(db, username=user.username, action="upload",
                    entity_type=type(record).__name__.lower(), entity_id=record.id,
                    detail=f"Added {len(saved)} file{'' if len(saved) == 1 else 's'} to "
                           f"{_audit_name(record)}: {', '.join(saved)}", request=request, limit=None)


@app.post("/firearms/{firearm_id}/upload")
async def upload_firearm_file(
    request: Request,
    firearm_id: int,
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_write(user)
    firearm = db.query(Firearm).filter(Firearm.id == firearm_id).first()
    if not firearm:
        raise HTTPException(status_code=404)

    saved = await _save_uploads(db, files, "firearm", firearm_id=firearm_id)

    db.flush()

    # Auto-set primary: if there is now exactly one image, mark it primary
    image_atts = db.query(Attachment).filter(
        Attachment.firearm_id == firearm_id,
        Attachment.mime_type.like("image/%"),
    ).all()
    if len(image_atts) == 1:
        image_atts[0].is_primary = True

    _audit_upload(db, user, request, firearm, saved)
    db.commit()
    return RedirectResponse(url=f"/firearms/{firearm_id}", status_code=302)


def _audit_attachment(db: Session, user: User, request: Request, att: Attachment, action: str,
                      describe) -> None:
    """Record a change to an attachment, under the record it belongs to.

    `describe` gets that record's name and returns the text to log.
    """
    record = att.firearm or att.ffl or att.individual
    if record is None:
        entity, entity_id, name = "attachment", att.id, "(no record)"
    else:
        entity, entity_id, name = type(record).__name__.lower(), record.id, _audit_name(record)
    write_audit(db, username=user.username, action=action, entity_type=entity, entity_id=entity_id,
                detail=describe(name), request=request, limit=None)


@app.post("/attachments/{attachment_id}/description")
async def update_attachment_description(
    attachment_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Save an inline description edit for an attachment.

    Redirects back to the parent record's detail page.
    """
    require_write(user)
    att = db.query(Attachment).filter(Attachment.id == attachment_id).first()
    if not att:
        raise HTTPException(status_code=404)
    form = await request.form()
    old, att.description = att.description or None, form.get("description", "") or None
    if att.description != old:
        _audit_attachment(db, user, request, att, "update",
                          lambda owner: f"Changed the description of {att.original_filename} on {owner}\n"
                                        f"description: {_audit_text(old)} -> {_audit_text(att.description)}")
    db.commit()
    # Redirect back to the right detail page
    if att.firearm_id:
        return RedirectResponse(url=f"/firearms/{att.firearm_id}", status_code=302)
    if att.ffl_id:
        return RedirectResponse(url=f"/ffls/{att.ffl_id}", status_code=302)
    if att.individual_id:
        return RedirectResponse(url=f"/individuals/{att.individual_id}", status_code=302)
    return RedirectResponse(url="/", status_code=302)


@app.get("/attachments/{attachment_id}")
def serve_attachment(
    attachment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Serve inline — opens in browser tab."""
    att = db.query(Attachment).filter(Attachment.id == attachment_id).first()
    if not att:
        raise HTTPException(status_code=404)
    file_path = _safe_upload_path(att.filename)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found on disk")
    from starlette.responses import Response
    data = file_path.read_bytes()
    return Response(
        content=data,
        media_type=att.mime_type or "application/octet-stream",
        headers={"Content-Disposition": _content_disposition("inline", att.original_filename)},
    )


@app.get("/attachments/{attachment_id}/download")
def download_attachment(
    attachment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Force download."""
    att = db.query(Attachment).filter(Attachment.id == attachment_id).first()
    if not att:
        raise HTTPException(status_code=404)
    file_path = _safe_upload_path(att.filename)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found on disk")
    return FileResponse(str(file_path), media_type=att.mime_type, filename=att.original_filename)


@app.post("/attachments/{attachment_id}/set-primary")
def set_primary_attachment(
    attachment_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Mark an image attachment as the primary photo for its firearm.

    Clears the is_primary flag on all other attachments for the same
    firearm before setting it on the selected one.
    """
    require_write(user)
    att = db.query(Attachment).filter(Attachment.id == attachment_id).first()
    if not att or not att.firearm_id:
        raise HTTPException(status_code=404)
    if not att.is_primary:
        old = db.query(Attachment).filter(Attachment.firearm_id == att.firearm_id,
                                          Attachment.is_primary.is_(True)).first()
        was = f" (was {old.original_filename})" if old else ""
        _audit_attachment(db, user, request, att, "update",
                          lambda owner: f"Made {att.original_filename} the main photo of {owner}{was}")
    # Clear primary on all other attachments for this firearm
    db.query(Attachment).filter(
        Attachment.firearm_id == att.firearm_id,
        Attachment.id != attachment_id
    ).update({"is_primary": False})
    att.is_primary = True
    db.commit()
    return RedirectResponse(url=f"/firearms/{att.firearm_id}", status_code=302)


@app.post("/attachments/{attachment_id}/delete")
def delete_attachment(
    attachment_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete a single attachment record and its file from disk.

    Redirects back to the appropriate detail page (firearm, FFL, or individual)
    based on which foreign key is set on the attachment.
    """
    require_write(user)
    att = db.query(Attachment).filter(Attachment.id == attachment_id).first()
    if not att:
        raise HTTPException(status_code=404)
    firearm_id = att.firearm_id
    ffl_id = att.ffl_id
    individual_id = att.individual_id
    file_path = _safe_upload_path(att.filename)
    if file_path.exists():
        file_path.unlink()
    note = f" (description: {_audit_text(att.description)})" if att.description else ""
    _audit_attachment(db, user, request, att, "delete_file",
                      lambda owner: f"Deleted {att.original_filename} from {owner}{note}")
    db.delete(att)
    db.commit()
    if firearm_id:
        return RedirectResponse(url=f"/firearms/{firearm_id}", status_code=302)
    if ffl_id:
        return RedirectResponse(url=f"/ffls/{ffl_id}", status_code=302)
    if individual_id:
        return RedirectResponse(url=f"/individuals/{individual_id}", status_code=302)
    return RedirectResponse(url="/", status_code=302)


# ── FFL Routes ────────────────────────────────────────────────────────────────

@app.get("/ffls", response_class=HTMLResponse)
def ffls_list(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    q: str = ""
):
    """List all FFL dealers, optionally filtered by a search query."""
    query = db.query(FFL)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(
            FFL.business_name.ilike(like),
            FFL.ffl_number.ilike(like),
            FFL.city.ilike(like),
        ))
    ffls = query.order_by(FFL.business_name).all()
    return templates.TemplateResponse(request, "ffls_list.html", {
        "request": request, "user": user, "ffls": ffls, "q": q
    })


@app.get("/ffls/new", response_class=HTMLResponse)
def ffl_new(request: Request, user: User = Depends(get_current_user)):
    """Render the Add FFL form."""
    return templates.TemplateResponse(request, "ffl_form.html", {
        "request": request, "user": user, "ffl": None
    })


@app.post("/ffls/new")
async def ffl_create(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Handle Add FFL form submission. Creates a new FFL dealer record."""
    require_write(user)
    form = await request.form()
    def f(k): return form.get(k, "") or None

    ffl_number = form.get("ffl_number", "").strip()
    errors = []
    problem = _ffl_number_error(db, ffl_number)
    if problem:
        errors.append(problem)
    expiration_date = _form_date(form, "expiration_date", "License Expiration Date", errors)

    ffl = FFL(
        business_name=form.get("business_name", ""),
        ffl_number=ffl_number,
        license_type=f("license_type"),
        contact_name=f("contact_name"),
        phone=f("phone"),
        email=f("email"),
        address_line1=f("address_line1"),
        address_line2=f("address_line2"),
        city=f("city"),
        state=f("state"),
        zip_code=f("zip_code"),
        expiration_date=expiration_date,
        notes=f("notes"),
    )
    if not errors:
        db.add(ffl)
        try:
            db.commit()
        except IntegrityError:
            # Someone else saved the same number since the check above.
            db.rollback()
            errors.append(_ffl_number_error(db, ffl_number) or SAVE_REFUSED)
    if errors:
        return templates.TemplateResponse(request, "ffl_form.html", {
            "request": request, "user": user, "ffl": ffl, "errors": errors
        }, status_code=400)
    db.refresh(ffl)
    write_audit(db, username=user.username, action="create", entity_type="ffl",
                entity_id=ffl.id, detail=f"Added FFL {ffl.business_name}", request=request)
    db.commit()
    return RedirectResponse(url=f"/ffls/{ffl.id}", status_code=302)


@app.get("/ffls/{ffl_id}", response_class=HTMLResponse)
def ffl_detail(
    request: Request,
    ffl_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Render the FFL dealer detail page with contact info and attachments."""
    ffl = db.query(FFL).options(joinedload(FFL.attachments)).filter(FFL.id == ffl_id).first()
    if not ffl:
        raise HTTPException(status_code=404)
    associated = db.query(Firearm).filter(
        (Firearm.acquired_from_ffl_id == ffl_id) |
        (Firearm.disposed_to_ffl_id == ffl_id)
    ).order_by(
        case((Firearm.item_number.op('~')(r'^[0-9]+$'), cast(Firearm.item_number, Integer)), else_=999999)
    ).all()
    return templates.TemplateResponse(request, "ffl_detail.html", {
        "request": request, "user": user, "ffl": ffl, "associated_firearms": associated
    })


@app.get("/ffls/{ffl_id}/edit", response_class=HTMLResponse)
def ffl_edit(
    request: Request,
    ffl_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Render the Edit FFL form pre-populated with existing values."""
    ffl = db.query(FFL).filter(FFL.id == ffl_id).first()
    if not ffl:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(request, "ffl_form.html", {
        "request": request, "user": user, "ffl": ffl,
        "transaction_count": len(parties.transactions(db, ffl)),
    })


@app.post("/ffls/{ffl_id}/edit")
async def ffl_update(
    request: Request,
    ffl_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Handle Edit FFL form submission. Updates all dealer fields."""
    require_write(user)
    ffl = db.query(FFL).filter(FFL.id == ffl_id).first()
    if not ffl:
        raise HTTPException(status_code=404)

    form = await request.form()
    def f(k): return form.get(k, "") or None

    ffl_number = form.get("ffl_number", ffl.ffl_number).strip()
    errors = []
    problem = _ffl_number_error(db, ffl_number, exclude_id=ffl_id)
    if problem:
        errors.append(problem)
    expiration_date = _form_date(form, "expiration_date", "License Expiration Date", errors)

    # Capture prior license identity before overwriting, to detect a renewal.
    old_number = ffl.ffl_number
    old_expiration = ffl.expiration_date

    def apply(ffl):
        """Copy the submitted values onto the record."""
        ffl.business_name = form.get("business_name", ffl.business_name)
        ffl.ffl_number = ffl_number
        ffl.license_type = f("license_type")
        ffl.contact_name = f("contact_name")
        ffl.phone = f("phone")
        ffl.email = f("email")
        ffl.address_line1 = f("address_line1")
        ffl.address_line2 = f("address_line2")
        ffl.city = f("city")
        ffl.state = f("state")
        ffl.zip_code = f("zip_code")
        ffl.expiration_date = expiration_date
        ffl.notes = f("notes")

    def refuse(ffl, errors):
        """Show the form again with the entries kept and nothing saved."""
        count = len(parties.transactions(db, ffl))
        db.expunge(ffl)
        apply(ffl)
        return templates.TemplateResponse(request, "ffl_form.html", {
            "request": request, "user": user, "ffl": ffl, "errors": errors,
            "transaction_count": count, "correct_entries": form.get("correct_entries"),
        }, status_code=400)

    if errors:
        return refuse(ffl, errors)
    before, details_before = _audit_values(db, ffl), parties.current_details(ffl)
    apply(ffl)
    try:
        db.flush()
    except IntegrityError:
        # Someone else saved the same number since the check above.
        db.rollback()
        message = _ffl_number_error(db, ffl_number, exclude_id=ffl_id) or SAVE_REFUSED
        ffl = db.query(FFL).filter(FFL.id == ffl_id).first()
        if not ffl:
            raise HTTPException(status_code=404)
        return refuse(ffl, [message])

    # If the license number or expiration changed, record the prior values as
    # a renewal-history entry so the full chain of license numbers is kept.
    if ffl.ffl_number != old_number or ffl.expiration_date != old_expiration:
        db.add(FFLLicenseHistory(
            ffl_id=ffl.id,
            old_ffl_number=old_number,
            old_expiration_date=old_expiration,
        ))
        summary = f"Renewed/updated license for {ffl.business_name}"
    else:
        summary = f"Edited FFL {ffl.business_name}"

    carried = parties.update_transactions(db, ffl, details_before,
                                          correct=bool(form.get("correct_entries")))
    write_audit_changes(db, user=user, request=request, entity_type="ffl", record=ffl,
                        before=before, summary=summary, extra=tuple(carried))
    db.commit()
    return RedirectResponse(url=f"/ffls/{ffl_id}", status_code=302)


@app.post("/ffls/{ffl_id}/upload")
async def upload_ffl_file(
    request: Request,
    ffl_id: int,
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Handle bulk file upload for an FFL dealer (license scans, etc.)."""
    require_write(user)
    ffl = db.query(FFL).filter(FFL.id == ffl_id).first()
    if not ffl:
        raise HTTPException(status_code=404)

    saved = await _save_uploads(db, files, "ffl", ffl_id=ffl_id)
    _audit_upload(db, user, request, ffl, saved)
    db.commit()
    return RedirectResponse(url=f"/ffls/{ffl_id}", status_code=302)


@app.post("/ffls/{ffl_id}/delete")
def ffl_delete(
    request: Request,
    ffl_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete an FFL dealer record, its attachments, and attachment files from disk.

    Blocked if any firearm record still references this FFL as an acquisition
    or disposition source — those firearms must be reassigned or deleted first.
    Admin only.
    """
    require_admin(user)
    ffl = db.query(FFL).options(
        joinedload(FFL.attachments)
    ).filter(FFL.id == ffl_id).first()
    if not ffl:
        raise HTTPException(status_code=404)
    # Check for firearms still linked to this FFL
    linked = db.query(Firearm).filter(
        (Firearm.acquired_from_ffl_id == ffl_id) |
        (Firearm.disposed_to_ffl_id == ffl_id)
    ).count()
    if linked > 0:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete: {linked} firearm(s) reference this FFL. "
                   "Reassign or delete those firearms first."
        )
    for att in ffl.attachments:
        try:
            fp = _safe_upload_path(att.filename)
            if fp.exists():
                fp.unlink()
        except Exception:
            pass
    _ffl_name = ffl.business_name
    db.delete(ffl)
    write_audit(db, username=user.username, action="delete", entity_type="ffl",
                entity_id=ffl_id, detail=f"Deleted FFL {_ffl_name}", request=request)
    db.commit()
    return RedirectResponse(url="/ffls", status_code=302)


# ── Individual Routes ─────────────────────────────────────────────────────────

@app.get("/individuals", response_class=HTMLResponse)
def individuals_list(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    q: str = ""
):
    """List all individuals, optionally filtered by a search query."""
    query = db.query(Individual)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(
            Individual.first_name.ilike(like),
            Individual.last_name.ilike(like),
            Individual.dl_number.ilike(like),
        ))
    people = query.order_by(Individual.last_name, Individual.first_name).all()
    return templates.TemplateResponse(request, "individuals_list.html", {
        "request": request, "user": user, "people": people, "q": q
    })


@app.get("/individuals/new", response_class=HTMLResponse)
def individual_new(request: Request, user: User = Depends(get_current_user)):
    """Render the Add Individual form."""
    return templates.TemplateResponse(request, "individual_form.html", {
        "request": request, "user": user, "individual": None
    })


@app.post("/individuals/new")
async def individual_create(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Handle Add Individual form submission. Creates a new individual record."""
    require_write(user)
    form = await request.form()
    def f(k): return form.get(k, "") or None

    errors = []
    date_of_birth = _form_date(form, "date_of_birth", "Date of Birth", errors)
    dl_expiration = _form_date(form, "dl_expiration", "DL Expiration Date", errors)

    ind = Individual(
        first_name=form.get("first_name", ""),
        last_name=form.get("last_name", ""),
        middle_name=f("middle_name"),
        date_of_birth=date_of_birth,
        phone=f("phone"),
        email=f("email"),
        address_line1=f("address_line1"),
        address_line2=f("address_line2"),
        city=f("city"),
        state=f("state"),
        zip_code=f("zip_code"),
        dl_number=f("dl_number"),
        dl_state=f("dl_state"),
        dl_expiration=dl_expiration,
        notes=f("notes"),
    )
    if errors:
        return templates.TemplateResponse(request, "individual_form.html", {
            "request": request, "user": user, "individual": ind, "errors": errors
        }, status_code=400)
    db.add(ind)
    db.commit()
    db.refresh(ind)
    write_audit(db, username=user.username, action="create", entity_type="individual",
                entity_id=ind.id,
                detail=f"Added {ind.first_name} {ind.last_name}", request=request)
    db.commit()
    return RedirectResponse(url=f"/individuals/{ind.id}", status_code=302)


@app.get("/individuals/{individual_id}", response_class=HTMLResponse)
def individual_detail(
    request: Request,
    individual_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Render the individual detail page with contact info and attachments."""
    ind = db.query(Individual).options(joinedload(Individual.attachments)).filter(Individual.id == individual_id).first()
    if not ind:
        raise HTTPException(status_code=404)
    associated = db.query(Firearm).filter(
        (Firearm.acquired_from_individual_id == individual_id) |
        (Firearm.disposed_to_individual_id == individual_id)
    ).order_by(
        case((Firearm.item_number.op('~')(r'^[0-9]+$'), cast(Firearm.item_number, Integer)), else_=999999)
    ).all()
    return templates.TemplateResponse(request, "individual_detail.html", {
        "request": request, "user": user, "individual": ind, "associated_firearms": associated
    })


@app.get("/individuals/{individual_id}/edit", response_class=HTMLResponse)
def individual_edit(
    request: Request,
    individual_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    """Render the Edit Individual form pre-populated with existing values."""
    ind = db.query(Individual).filter(Individual.id == individual_id).first()
    if not ind:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(request, "individual_form.html", {
        "request": request, "user": user, "individual": ind,
        "transaction_count": len(parties.transactions(db, ind)),
    })


@app.post("/individuals/{individual_id}/edit")
async def individual_update(
    request: Request,
    individual_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Handle Edit Individual form submission. Updates all contact and ID fields."""
    require_write(user)
    ind = db.query(Individual).filter(Individual.id == individual_id).first()
    if not ind:
        raise HTTPException(status_code=404)

    form = await request.form()
    def f(k): return form.get(k, "") or None

    errors = []
    date_of_birth = _form_date(form, "date_of_birth", "Date of Birth", errors)
    dl_expiration = _form_date(form, "dl_expiration", "DL Expiration Date", errors)
    before, details_before = _audit_values(db, ind), parties.current_details(ind)
    if errors:
        count = len(parties.transactions(db, ind))
        # Detach the record so the entries shown again are never saved.
        db.expunge(ind)

    ind.first_name = form.get("first_name", ind.first_name)
    ind.last_name = form.get("last_name", ind.last_name)
    ind.middle_name = f("middle_name")
    ind.date_of_birth = date_of_birth
    ind.phone = f("phone")
    ind.email = f("email")
    ind.address_line1 = f("address_line1")
    ind.address_line2 = f("address_line2")
    ind.city = f("city")
    ind.state = f("state")
    ind.zip_code = f("zip_code")
    ind.dl_number = f("dl_number")
    ind.dl_state = f("dl_state")
    ind.dl_expiration = dl_expiration
    ind.notes = f("notes")
    if errors:
        return templates.TemplateResponse(request, "individual_form.html", {
            "request": request, "user": user, "individual": ind, "errors": errors,
            "transaction_count": count, "correct_entries": form.get("correct_entries"),
        }, status_code=400)

    carried = parties.update_transactions(db, ind, details_before,
                                          correct=bool(form.get("correct_entries")))
    write_audit_changes(db, user=user, request=request, entity_type="individual", record=ind,
                        before=before, summary=f"Edited {_audit_name(ind)}", extra=tuple(carried))
    db.commit()
    return RedirectResponse(url=f"/individuals/{individual_id}", status_code=302)


@app.post("/individuals/{individual_id}/upload")
async def upload_individual_file(
    request: Request,
    individual_id: int,
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Handle bulk file upload for an individual (DL scans, etc.)."""
    require_write(user)
    ind = db.query(Individual).filter(Individual.id == individual_id).first()
    if not ind:
        raise HTTPException(status_code=404)

    saved = await _save_uploads(db, files, "ind", individual_id=individual_id)
    _audit_upload(db, user, request, ind, saved)
    db.commit()
    return RedirectResponse(url=f"/individuals/{individual_id}", status_code=302)


@app.post("/individuals/{individual_id}/delete")
def individual_delete(
    request: Request,
    individual_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete an individual record, their attachments, and files from disk.

    Blocked if any firearm still references this individual as an acquisition
    or disposition party — those firearms must be reassigned or deleted first.
    Admin only.
    """
    require_admin(user)
    ind = db.query(Individual).options(
        joinedload(Individual.attachments)
    ).filter(Individual.id == individual_id).first()
    if not ind:
        raise HTTPException(status_code=404)
    linked = db.query(Firearm).filter(
        (Firearm.acquired_from_individual_id == individual_id) |
        (Firearm.disposed_to_individual_id == individual_id)
    ).count()
    if linked > 0:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete: {linked} firearm(s) reference this individual. "
                   "Reassign or delete those firearms first."
        )
    for att in ind.attachments:
        try:
            fp = _safe_upload_path(att.filename)
            if fp.exists():
                fp.unlink()
        except Exception:
            pass
    _ind_name = f"{ind.first_name} {ind.last_name}"
    db.delete(ind)
    write_audit(db, username=user.username, action="delete", entity_type="individual",
                entity_id=individual_id, detail=f"Deleted {_ind_name}", request=request)
    db.commit()
    return RedirectResponse(url="/individuals", status_code=302)


# ── Reports ────────────────────────────────────────────────────────────────────

@app.get("/reports", response_class=HTMLResponse)
def reports_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Render the reports landing page."""
    return templates.TemplateResponse(request, "reports.html", {
        "request": request, "user": user
    })


@app.get("/reports/ad-record")
def report_ad_record(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    include_disposed: str = "true",
    filter_type: str = "all",
):
    """Generate and stream an ATF A&D record PDF.

    Query parameters:
        include_disposed: "true" to include disposed firearms (default "true")
        filter_type:      "all", "cr", or "nfa"
    """

    query = db.query(Firearm).options(
        joinedload(Firearm.acquired_from_ffl),
        joinedload(Firearm.acquired_from_individual),
        joinedload(Firearm.disposed_to_ffl),
        joinedload(Firearm.disposed_to_individual),
    )
    if include_disposed != "true":
        query = query.filter(Firearm.is_active == True)
    if filter_type == "cr":
        query = query.filter(Firearm.is_curio_relic == True)
    elif filter_type == "nfa":
        query = query.filter(Firearm.is_nfa == True)

    firearms = query.order_by(_item_number_order(), Firearm.item_number).all()
    pdf_bytes = generate_ad_record(firearms, user)

    from app.reports import WEASYPRINT_AVAILABLE
    media_type = "application/pdf" if WEASYPRINT_AVAILABLE else "text/html"
    ext = "pdf" if WEASYPRINT_AVAILABLE else "html"

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=pdf_bytes,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="AD_Record_{ts}.{ext}"'}
    )


@app.get("/reports/insurance")
def report_insurance(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Generate and stream an insurance valuation PDF for active firearms."""
    firearms = db.query(Firearm).options(joinedload(Firearm.attachments)).filter(Firearm.is_active == True).order_by(_item_number_order(), Firearm.item_number).all()
    pdf_bytes = generate_insurance_report(firearms, user)

    from app.reports import WEASYPRINT_AVAILABLE
    media_type = "application/pdf" if WEASYPRINT_AVAILABLE else "text/html"
    ext = "pdf" if WEASYPRINT_AVAILABLE else "html"

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=pdf_bytes,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="Insurance_Report_{ts}.{ext}"'}
    )


# Shareable list: the ONLY fields that may ever be exported. Anything not in
# this allow-list (serial numbers, values, prices, acquisition/disposition
# details, dates, location, notes, NFA tax/trust details) can never appear in
# the output, regardless of what the request asks for.
SHARE_ALWAYS = [
    ("manufacturer", "Manufacturer"),
    ("model",        "Model"),
    ("type",         "Type"),
    ("caliber",      "Caliber"),
]
SHARE_OPTIONAL = {
    "country":   "Country",
    "year":      "Year",
    "action":    "Action",
    "barrel":    "Barrel",
    "condition": "Condition",
    "cr":        "C&R",
    "nfa":       "NFA",
    "item":      "Item #",
}


def _share_value(f, key):
    """Return the display value of one allow-listed field for a firearm."""
    if key == "manufacturer": return f.manufacturer or ""
    if key == "model":        return f.model or ""
    if key == "type":         return f.firearm_type.value if f.firearm_type else ""
    if key == "caliber":      return f.caliber_gauge or ""
    if key == "country":      return f.country_of_manufacture or ""
    if key == "year":         return f.year_of_manufacture or ""
    if key == "action":       return f.action or ""
    if key == "barrel":       return f'{f.barrel_length}"' if f.barrel_length else ""
    if key == "condition":    return f.condition or ""
    if key == "cr":           return "Yes" if f.is_curio_relic else "No"
    if key == "nfa":          return "Yes" if f.is_nfa else "No"
    if key == "item":         return str(f.item_number) if f.item_number is not None else ""
    return ""


def _csv_safe(value: str) -> str:
    """Stop a spreadsheet from running a cell as a formula.

    Text starting with one of these characters is evaluated when the CSV is
    opened, so it gets a leading apostrophe, which marks it as plain text.
    """
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


@app.get("/reports/share-list")
def report_share_list(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    fmt: str = "csv",
    include_disposed: str = "false",
    cols: List[str] = Query(default=[]),
):
    """Export a shareable collection list as CSV or plain text.

    Contains only descriptive fields (manufacturer, model, type, caliber, plus
    any optional allow-listed columns the user ticks). Never includes serial
    numbers, values, prices, sources, dates, location, or notes.
    """
    fmt = "text" if fmt == "text" else "csv"
    # Keep only recognised optional columns, in a fixed display order
    chosen = [k for k in SHARE_OPTIONAL if k in set(cols)]
    fields = SHARE_ALWAYS + [(k, SHARE_OPTIONAL[k]) for k in chosen]

    q = db.query(Firearm)
    if include_disposed != "true":
        q = q.filter(Firearm.is_active == True)
    firearms = q.all()
    firearms.sort(key=lambda f: ((f.manufacturer or "").lower(), (f.model or "").lower()))

    rows = [[_share_value(f, k) for k, _ in fields] for f in firearms]
    ts = datetime.now()

    if fmt == "csv":
        import csv
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([label for _, label in fields])
        w.writerows([_csv_safe(v) for v in row] for row in rows)
        # UTF-8 BOM so Excel opens accented names (e.g. Fabrica de Armas) correctly
        content = ("\ufeff" + buf.getvalue()).encode("utf-8")
        media_type, ext = "text/csv; charset=utf-8", "csv"
    else:
        lines = [f"Collection List - {len(rows)} firearm{'s' if len(rows) != 1 else ''}",
                 f"Generated {ts.strftime('%m/%d/%Y')}", ""]
        extra_labels = [label for _, label in fields[4:]]
        for r in rows:
            mfr, model, ftype, cal = r[:4]
            line = " ".join(x for x in (mfr, model) if x) or "(unnamed)"
            details = [x for x in (ftype, cal) if x]
            for label, val in zip(extra_labels, r[4:]):
                if not val:
                    continue
                if label in ("C&R", "NFA"):
                    if val == "Yes":
                        details.append(label)
                elif label == "Item #":
                    line = f"#{val} {line}"
                else:
                    details.append(val)
            lines.append(line + (" - " + ", ".join(details) if details else ""))
        content = ("\n".join(lines) + "\n").encode("utf-8")
        media_type, ext = "text/plain; charset=utf-8", "txt"

    write_audit(db, username=user.username, action="export", entity_type="report",
                detail=f"Shareable list ({ext}, {len(rows)} items, columns: "
                       f"{', '.join(label for _, label in fields)})",
                request=request)
    db.commit()

    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition":
                 f'attachment; filename="Collection_List_{ts.strftime("%Y%m%d")}.{ext}"'},
    )


# ── Backup & Restore ─────────────────────────────────────────────────────────
#
# Restores are designed so a bad backup file can't leave the database broken:
#   1. The current database is saved first (BACKUP_DIR/pre-restore_*.sql; the
#      newest PRE_RESTORE_KEEP are kept and can be downloaded from the page).
#   2. psql runs the file as ONE transaction with ON_ERROR_STOP=1: either the
#      whole restore applies, or nothing changes.
#   3. Audit entries newer than the restored backup are carried over, so a
#      restore can't erase the record of what happened in between.
#   4. Missing tables/columns are added afterwards (init_db), so restoring a
#      backup from an older version doesn't break the running app.
#   5. The outcome is recorded in the audit log and shown on the Backup page.

BACKUP_DIR = Path(os.getenv("BACKUP_DIR", "/app/backups"))
# Parent of the folders an admin can choose for automatic backups, and its
# path on the host (only used in messages).
BACKUP_LOCATIONS_DIR = Path(os.getenv("BACKUP_LOCATIONS_DIR", "/app/backup-locations"))
BACKUP_LOCATIONS_HOST = os.getenv("BACKUP_LOCATIONS_HOST") or "the backup-locations folder"
PRE_RESTORE_KEEP = 5
RESTORE_STATUS_FILE = "last_restore.json"
SNAPSHOT_NAME_RE = re.compile(r"^pre-restore_\d{8}_\d{6}\.sql$")


def _pg_env():
    """Return env with PGPASSWORD set for pg_dump / psql."""
    e = os.environ.copy()
    e["PGPASSWORD"] = os.getenv("DB_PASSWORD", "")
    return e


def _pg_conn_args() -> list:
    """psql / pg_dump connection arguments from the environment."""
    return ["-h", os.getenv("DB_HOST", "db"), "-U", os.getenv("DB_USER", "crvault"),
            "-d", os.getenv("DB_NAME", "crvault")]


def _pg_dump_bytes() -> bytes:
    """Return a plain-SQL dump of the database (raises RuntimeError on failure).

    --clean/--if-exists make the dump replace existing tables when restored;
    --no-owner/--no-privileges keep it restorable by whichever database role
    the app uses, rather than tying it to the role that made it.
    """
    try:
        result = subprocess.run(
            ["pg_dump", *_pg_conn_args(), "--clean", "--if-exists",
             "--no-owner", "--no-privileges"],
            capture_output=True, env=_pg_env(), timeout=300)
    except FileNotFoundError:
        raise RuntimeError("pg_dump not found. Install postgresql-client in the container.")
    if result.returncode != 0:
        raise RuntimeError(f"pg_dump failed: {result.stderr.decode(errors='replace')[:500]}")
    return result.stdout


def _read_restore_status() -> Optional[dict]:
    """The outcome of the most recent restore, or None."""
    try:
        return json.loads((BACKUP_DIR / RESTORE_STATUS_FILE).read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_restore_status(status: dict) -> None:
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        (BACKUP_DIR / RESTORE_STATUS_FILE).write_text(json.dumps(status, indent=2), encoding="utf-8")
    except Exception as e:
        print(f"[crvault] restore: could not write status file: {e}", flush=True)


def _list_snapshots() -> list:
    """Pre-restore snapshots, newest first, as (name, size_bytes)."""
    if not BACKUP_DIR.exists():
        return []
    snaps = sorted((p for p in BACKUP_DIR.glob("pre-restore_*.sql")
                    if SNAPSHOT_NAME_RE.match(p.name)), reverse=True)
    return [(p.name, p.stat().st_size) for p in snaps]


def _snapshot_database() -> Path:
    """Save the current database to BACKUP_DIR and prune old snapshots."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    path = BACKUP_DIR / f"pre-restore_{datetime.now().strftime('%Y%m%d_%H%M%S')}.sql"
    path.write_bytes(_pg_dump_bytes())
    path.chmod(0o600)  # holds personal data and password hashes
    for name, _ in _list_snapshots()[PRE_RESTORE_KEEP:]:
        (BACKUP_DIR / name).unlink(missing_ok=True)
    return path


AUDIT_FIELDS = ("timestamp", "username", "action", "entity_type", "entity_id",
                "detail", "ip_address")


def _export_audit_rows() -> list:
    """Copy of the current audit log (to carry newer entries across a restore)."""
    from app.database import SessionLocal
    try:
        with SessionLocal() as db:
            return [{f: getattr(a, f) for f in AUDIT_FIELDS}
                    for a in db.query(AuditLog).order_by(AuditLog.id)]
    except Exception:
        return []  # e.g. an install so old it has no audit_log table yet


def _merge_audit_rows(rows: list) -> int:
    """Re-add audit entries newer than anything in the restored audit log."""
    from app.database import SessionLocal
    from sqlalchemy import func
    with SessionLocal() as db:
        latest = db.query(func.max(AuditLog.timestamp)).scalar()
        newer = [r for r in rows if r["timestamp"] and (latest is None or r["timestamp"] > latest)]
        db.add_all(AuditLog(**r) for r in newer)
        db.commit()
        return len(newer)


def _record_restore(action: str, username: str, ip: str, detail: str) -> None:
    from app.database import SessionLocal
    with SessionLocal() as db:
        db.add(AuditLog(username=username, action=action, entity_type="backup",
                        detail=detail[:1000], ip_address=ip))
        db.commit()


# Lines in older backups that the restore must skip:
#  - "SET transaction_timeout = 0;": written by pg_dump 17 (the image's client
#    before v1.8.0); the PostgreSQL 16 server rejects it, and 0 is the default.
#  - "ALTER <object> ... OWNER TO <role>;": backups made before v1.8.0 (by the
#    superuser, without --no-owner) hand every object to the superuser, which
#    the app's unprivileged role isn't allowed to do. Skipping them leaves the
#    restored objects owned by the app role, which is what it needs.
DROPPABLE_DUMP_LINES = {b"SET transaction_timeout = 0;"}
OWNER_LINE_RE = re.compile(
    rb"^ALTER (TABLE|SEQUENCE|VIEW|MATERIALIZED VIEW|TYPE|DOMAIN|FUNCTION|SCHEMA) "
    rb"[^;]* OWNER TO [A-Za-z0-9_\"]+;$")


def _droppable_dump_line(line: bytes) -> bool:
    line = line.rstrip(b"\r")
    return line in DROPPABLE_DUMP_LINES or bool(OWNER_LINE_RE.match(line))


def _make_restorable(sql_path: Path) -> int:
    """Remove droppable lines (see above) from a dump in place; return how many."""
    data = sql_path.read_bytes()
    lines = data.split(b"\n")
    kept = [l for l in lines if not _droppable_dump_line(l)]
    removed = len(lines) - len(kept)
    if removed:
        sql_path.write_bytes(b"\n".join(kept))
    return removed


def _first_error(stderr: str) -> str:
    line = next((l for l in stderr.splitlines() if "ERROR" in l), stderr.strip()[:300])
    return line[:300]


def _run_restore(sql_path: Path, **kwargs) -> dict:
    """Run _restore_locked() once no automatic backup is being written."""
    with _backup_lock:
        return _restore_locked(sql_path, **kwargs)


def _restore_locked(sql_path: Path, *, source: str, username: str, ip: str,
                    zip_path: Optional[Path] = None, log=None) -> dict:
    """Restore the database from `sql_path` safely (see the section comment).

    If `zip_path` is given (a full backup), its uploaded files are extracted
    only after the database restore succeeded. Returns the status dict that
    is also written to the status file.
    """
    from app.database import engine
    log = log or logging.getLogger("restore")
    status = {"started": datetime.now().isoformat(timespec="seconds"),
              "source": source, "by": username, "ok": False}

    try:
        snapshot = _snapshot_database()
        status["pre_restore_backup"] = snapshot.name
    except Exception as e:
        status["message"] = ("Restore NOT run: the current database could not be backed up "
                             f"first, so nothing was changed. {e}")
        _write_restore_status(status)
        return status

    dropped = _make_restorable(sql_path)
    if dropped:
        log.warning("RESTORE: removed %d version-specific line(s) the server would reject", dropped)

    audit_rows = _export_audit_rows()
    try:
        engine.dispose(close=True)
    except Exception as e:
        log.warning("RESTORE: pool dispose error: %s", e)

    try:
        result = subprocess.run(
            ["psql", *_pg_conn_args(), "--single-transaction", "-v", "ON_ERROR_STOP=1",
             "-f", str(sql_path)],
            capture_output=True, env=_pg_env(), timeout=600)
        ok, err = result.returncode == 0, _first_error(result.stderr.decode(errors="replace"))
    except subprocess.TimeoutExpired:
        ok, err = False, "psql timed out after 10 minutes"

    if not ok:
        status["message"] = ("Restore failed and was rolled back; the database is unchanged. "
                             f"{err}")
        try:
            _record_restore("restore_failed", username, ip, f"Restore from {source} failed: {err}")
        except Exception as e:
            log.warning("RESTORE: could not audit failure: %s", e)
        _write_restore_status(status)
        return status

    init_db()  # add any tables/columns this version expects but the backup lacks
    try:
        carried = _merge_audit_rows(audit_rows)
    except Exception as e:
        carried = 0
        log.warning("RESTORE: could not carry audit entries over: %s", e)

    files_note = ""
    if zip_path is not None:
        with zipfile.ZipFile(zip_path) as zf:
            extracted, skipped = _extract_backup_uploads(zf, UPLOAD_DIR, log)
        files_note = f"; {extracted} files restored" + (f", {skipped} unsafe entries skipped" if skipped else "")

    detail = (f"Restored from {source}; previous database saved as {snapshot.name}; "
              f"{carried} newer audit entries kept{files_note}")
    _record_restore("restore", username, ip, detail)
    status.update(ok=True, message=detail,
                  finished=datetime.now().isoformat(timespec="seconds"))
    _write_restore_status(status)
    return status


# ── Automatic backups ─────────────────────────────────────────────────────────
# The schedule and file handling are in autobackup.py.

# Held while a backup or a restore runs, so a backup can't capture a
# half-restored set of files.
_backup_lock = threading.Lock()

# The last result, if it couldn't be written to the backup folder. Without it,
# an unwritable folder would go unreported and be retried every minute.
_unsaved_backup_status: Optional[dict] = None


def _backup_state() -> tuple:
    """Automatic backup (settings, status), including an unsaved status."""
    settings, status = autobackup.load_state(BACKUP_DIR)
    return settings, _unsaved_backup_status or status


def _backup_folder(settings: Optional[dict] = None) -> Path:
    """Where automatic backups are kept. RuntimeError if it's not available."""
    settings = settings or _backup_state()[0]
    return autobackup.destination(settings, BACKUP_DIR, BACKUP_LOCATIONS_DIR)


def _backup_problem() -> Optional[str]:
    """What is wrong with automatic backups, for the dashboard; None if fine."""
    settings, status = _backup_state()
    return autobackup.problem(settings, status, autobackup.now_local())


def _auto_backup(username: str = "system", ip: str = "", only_if_due: bool = False) -> None:
    """Make an automatic backup now, unless one or a restore is running.

    Scheduled runs are only audited when they start to fail, so the log isn't
    filled with a line a day. Runs a user asked for are always audited.
    """
    global _unsaved_backup_status
    if not _backup_lock.acquire(blocking=False):
        return
    try:
        settings, before = _backup_state()
        if only_if_due and not autobackup.is_due(settings, before, autobackup.now_local()):
            return
        status = autobackup.run(lambda: _backup_folder(settings), UPLOAD_DIR, _pg_dump_bytes,
                                settings, before)
        print(f"[crvault] automatic backup: {status['message']}", flush=True)
        # Save the result before auditing it: the database may be what's down.
        try:
            autobackup.save_state(BACKUP_DIR, status=status)
            _unsaved_backup_status = None
        except OSError:
            _unsaved_backup_status = status
        try:
            if not status["ok"] and (username != "system" or before.get("ok") is not False):
                _record_restore("backup_failed", username, ip,
                                f"Automatic backup failed: {status['message']}")
            elif status["ok"] and username != "system":
                _record_restore("backup", username, ip, status["message"])
        except Exception as e:
            print(f"[crvault] automatic backup: could not write the audit log: {e}", flush=True)
    finally:
        _backup_lock.release()


def _backup_loop(stop: threading.Event) -> None:
    """Background thread: once a minute, make a backup if one is due."""
    while not stop.wait(60):
        try:
            _auto_backup(only_if_due=True)
        except Exception as e:  # keep the schedule alive whatever happens
            print(f"[crvault] automatic backup: unexpected error: {e}", flush=True)


@app.post("/settings/backup/auto")
def save_auto_backup(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    enabled: str = Form(""),
    hour: str = Form(""),
    interval: str = Form("24"),
    keep: str = Form(""),
    contents: str = Form(""),
    location: str = Form(""),
):
    """Save the automatic backup settings (admin only)."""
    global _unsaved_backup_status
    require_admin(user)
    try:
        wanted = {"enabled": bool(enabled), "hour": int(hour), "interval": int(interval),
                  "keep": int(keep), "contents": contents, "location": location}
    except ValueError:
        wanted = None
    if wanted is None or autobackup.clean_settings(wanted) != wanted:
        return RedirectResponse(
            url=f"/settings/backup?error=Check+the+settings:+keep+1+to+{autobackup.KEEP_MAX}+days",
            status_code=302)
    moved = location != _backup_state()[0]["location"]
    if moved and _backup_lock.locked():
        # Its result would be recorded as if it were in the new location.
        return RedirectResponse(
            url="/settings/backup?error=A+backup+is+running.+Change+the+location+when+it+has+finished",
            status_code=302)
    if moved and location:
        # Only on a change: saving other settings while a drive is unplugged
        # must not mark the empty folder it leaves behind.
        try:
            autobackup.claim_location(BACKUP_LOCATIONS_DIR, location)
        except OSError:
            return RedirectResponse(
                url="/settings/backup?error=C%26R+Vault+can%27t+write+to+that+location.+Nothing+was+changed",
                status_code=302)
    try:
        # A new location starts with no backups, so one is due right away.
        autobackup.save_state(BACKUP_DIR, settings=wanted, status={} if moved else None)
        if moved:
            _unsaved_backup_status = None
    except OSError:
        return RedirectResponse(url="/settings/backup?error=The+backup+folder+is+not+writable",
                                status_code=302)
    write_audit(db, username=user.username, action="update", entity_type="backup",
                detail=(f"Automatic backups {'on' if wanted['enabled'] else 'OFF'}, "
                        f"{wanted['contents']}, every {interval} h from {hour}:00, "
                        f"keep {keep} days, location: {location or 'built-in storage'}"), request=request)
    db.commit()
    return RedirectResponse(url="/settings/backup?msg=Automatic+backup+settings+saved", status_code=302)


@app.post("/settings/backup/auto/run")
def run_auto_backup(request: Request, user: User = Depends(get_current_user)):
    """Start an automatic backup now, in the background (admin only)."""
    require_admin(user)
    if _backup_lock.locked():
        return RedirectResponse(url="/settings/backup?error=A+backup+or+restore+is+already+running",
                                status_code=302)
    threading.Thread(target=_auto_backup, args=(user.username, _client_ip(request)),
                     daemon=True).start()
    return RedirectResponse(
        url="/settings/backup?msg=Backup+started.+Reload+this+page+in+a+moment+to+see+the+result",
        status_code=302)


@app.get("/settings/backup/auto/{name}")
def download_auto_backup(name: str, request: Request, db: Session = Depends(get_db),
                         user: User = Depends(get_current_user)):
    """Download one of the automatic backups (admin only)."""
    require_admin(user)
    path = _find_auto_backup(name)
    cleanup, note = None, ""
    if name.endswith(".snapshot"):
        # Put the full backup together from the file store.
        fd, tmp = tempfile.mkstemp(suffix=".zip")
        os.close(fd)
        try:
            with _backup_lock:
                missing = autobackup.build_full_zip(path.parent, name, Path(tmp))
        except Exception as e:
            Path(tmp).unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"This backup could not be read: {e}")
        path, name = Path(tmp), name.replace(".snapshot", ".zip")
        cleanup = BackgroundTask(path.unlink, missing_ok=True)
        if missing:
            note = f" ({len(missing)} damaged or missing files left out)"
    write_audit(db, username=user.username, action="export", entity_type="backup",
                detail=f"Downloaded automatic backup {name}{note}", request=request)
    db.commit()
    return FileResponse(str(path), filename=name, background=cleanup,
                        media_type="application/zip" if name.endswith(".zip") else "application/sql")


def _find_auto_backup(name: str) -> Path:
    """Path of an automatic backup in the current location, or a 404."""
    try:
        path = _contained_path(_backup_folder(), name) if autobackup.NAME_RE.match(name) else None
    except RuntimeError:
        path = None
    if path is None or not path.exists():
        raise HTTPException(status_code=404)
    return path


@app.post("/settings/backup/auto/restore")
def restore_auto_backup(request: Request, user: User = Depends(get_current_user),
                        name: str = Form(""), confirm: str = Form("")):
    """Restore one of the automatic backups in the background (admin only)."""
    require_admin(user)
    if confirm != "RESTORE":
        return RedirectResponse(url="/settings/backup?error=You+must+type+RESTORE+to+confirm", status_code=302)
    path = _find_auto_backup(name)
    username, ip, source = user.username, _client_ip(request), f"automatic backup '{name}'"

    def background():
        time.sleep(1)  # let the response reach the browser first
        # Work on a copy: the restore edits the file it is given.
        fd, tmp = tempfile.mkstemp(suffix=".sql" if name.endswith(".sql") else ".zip")
        os.close(fd)
        tmp, missing = Path(tmp), []
        try:
            with _backup_lock:
                if name.endswith(".snapshot"):
                    missing = autobackup.build_full_zip(path.parent, name, tmp)
                else:
                    shutil.copyfile(path, tmp)
            if name.endswith(".sql"):
                status = _run_restore(tmp, source=source, username=username, ip=ip)
            else:
                status = _restore_zip(tmp, source=source, username=username, ip=ip)
            if status.get("ok") and missing:
                status["message"] += (f" WARNING: {len(missing)} uploaded files were damaged or missing "
                                      f"in the backup and not restored: {', '.join(missing[:5])}")
                _write_restore_status(status)
        except Exception as e:
            _restore_crashed(e, source, username)
        finally:
            tmp.unlink(missing_ok=True)

    return _start_background_restore(background)


@app.post("/settings/backup/auto/delete")
def delete_auto_backups(request: Request, db: Session = Depends(get_db),
                        user: User = Depends(get_current_user),
                        name: list[str] = Form([])):
    """Delete the selected automatic backups (admin only)."""
    require_admin(user)

    def back(kind, text):
        return RedirectResponse(url=f"/settings/backup?{kind}={quote(text)}", status_code=302)

    # A running backup or restore may be using the files.
    if not _backup_lock.acquire(blocking=False):
        return back("error", "A backup or restore is already running. Nothing was deleted.")
    try:
        deleted, freed, trouble = autobackup.delete_backups(_backup_folder(), name)
    except (ValueError, RuntimeError) as e:  # RuntimeError: the drive is unplugged
        return back("error", str(e))
    finally:
        _backup_lock.release()
    text = f"Deleted {len(deleted)} backup{'' if len(deleted) == 1 else 's'} ({freed / 1024**2:.1f} MB freed)."
    if deleted:
        write_audit(db, username=user.username, action="delete", entity_type="backup",
                    detail=f"Deleted automatic backups: {', '.join(deleted)}", request=request)
        db.commit()
    return back("error", f"{text} {trouble}") if trouble else back("msg", text)


@app.get("/settings/backup")
def backup_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    msg: str = "",
    error: str = "",
):
    """Render the Backup & Restore settings page (admin only)."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    settings, status = _backup_state()
    now = autobackup.now_local()
    try:
        folder = _backup_folder(settings)
    except RuntimeError:
        folder = None  # unplugged; the page says so
    return templates.TemplateResponse(request, "settings_backup.html", {
        "request": request, "user": user, "msg": msg, "error": error,
        "last_restore": _read_restore_status(),
        "snapshots": _list_snapshots(),
        "auto": settings,
        "auto_status": status,
        "auto_problem": autobackup.problem(settings, status, now),
        "auto_next": autobackup.next_scheduled(settings, now).isoformat(timespec="seconds"),
        "auto_backups": autobackup.list_backups(folder) if folder else [],
        "auto_used": autobackup.storage_used(folder) if folder else 0,
        "auto_intervals": autobackup.INTERVALS,
        "locations": autobackup.list_locations(BACKUP_LOCATIONS_DIR, BACKUP_DIR),
        "locations_host": BACKUP_LOCATIONS_HOST,
        "app_uid": os.getuid() if hasattr(os, "getuid") else 10001,
        "auto_keep_max": autobackup.KEEP_MAX,
        "server_zone": now.tzname(),
    })


@app.get("/settings/backup/snapshot/{name}")
def download_snapshot(name: str, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    """Download one of the automatic pre-restore snapshots (admin only)."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    if not SNAPSHOT_NAME_RE.match(name):
        raise HTTPException(status_code=404)
    path = _contained_path(BACKUP_DIR, name)
    if path is None or not path.exists():
        raise HTTPException(status_code=404)
    write_audit(db, username=user.username, action="export", entity_type="backup",
                detail=f"Downloaded pre-restore snapshot {name}", request=request)
    db.commit()
    return FileResponse(str(path), media_type="application/sql", filename=name)


@app.get("/settings/backup/database")
def backup_database(request: Request, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    """Download a pg_dump SQL backup (admin only)."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    try:
        dump = _pg_dump_bytes()
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    write_audit(db, username=user.username, action="export", entity_type="backup",
                detail="Downloaded database backup", request=request)
    db.commit()
    return Response(
        content=dump,
        media_type="application/sql",
        headers={"Content-Disposition": f'attachment; filename="crvault_db_{ts}.sql"'}
    )


@app.get("/settings/backup/full")
def backup_full(request: Request, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    """Download a zip of the SQL dump plus all uploaded files (admin only)."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    try:
        dump = _pg_dump_bytes()
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    buf = io.BytesIO()
    autobackup.write_full_zip(buf, dump, ts, UPLOAD_DIR)

    write_audit(db, username=user.username, action="export", entity_type="backup",
                detail="Downloaded full backup (database + files)", request=request)
    db.commit()
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="crvault_full_{ts}.zip"'}
    )


RESTORE_STARTED_PAGE = """<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>Restoring...</title>
    <style>
        body{background:#0e0f11;color:#dde1ec;font-family:sans-serif;
             display:flex;align-items:center;justify-content:center;min-height:100vh;}
        .box{background:#16181d;border:1px solid #2a2d38;border-radius:8px;
             padding:40px;text-align:center;max-width:460px;}
        .title{color:#3a9c5c;font-size:24px;margin-bottom:12px;}
        .sub{color:#6b7280;font-size:14px;line-height:1.8;}
        a{color:#c8922a;}
    </style>
    <script>
        setTimeout(function(){ window.location.href = '/'; }, 10000);
    </script>
</head>
<body>
    <div class="box">
        <div class="title">&#10003; Restore Started</div>
        <p class="sub">
            The current database is being saved first, then the backup is restored
            in the background. If anything goes wrong, nothing is changed.<br><br>
            Redirecting to the main page in a few seconds. The result is shown on
            <a href="/settings/backup">Settings &rarr; Backup &amp; Restore</a>.<br><br>
            <a href="/">Click here if not redirected</a>
        </p>
    </div>
</body>
</html>"""


def _restore_zip(zip_path: Path, *, source: str, username: str, ip: str) -> dict:
    """Restore a full backup zip: its database first, then its files."""
    sql_fd, sql_path = tempfile.mkstemp(suffix=".sql")
    try:
        with zipfile.ZipFile(zip_path) as zf, os.fdopen(sql_fd, "wb") as out:
            out.write(zf.read(next(n for n in zf.namelist() if n.endswith(".sql"))))
        return _run_restore(Path(sql_path), source=source, username=username, ip=ip,
                            zip_path=zip_path)
    finally:
        Path(sql_path).unlink(missing_ok=True)


def _restore_crashed(error: Exception, source: str, username: str) -> None:
    """Record a restore that ended with an unexpected error."""
    logging.getLogger("restore").warning("RESTORE: unexpected error: %s", error)
    _write_restore_status({"ok": False, "source": source, "by": username,
                           "started": datetime.now().isoformat(timespec="seconds"),
                           "message": f"Restore failed unexpectedly: {error}"})


def _start_background_restore(target, *args) -> HTMLResponse:
    threading.Thread(target=target, args=args, daemon=True).start()
    return HTMLResponse(content=RESTORE_STARTED_PAGE, status_code=200)


@app.post("/settings/backup/restore")
async def restore_database(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Restore the database from an uploaded .sql file (admin only).

    The upload is saved to a temporary file and restored by a background
    thread (_run_restore), so the response returns immediately.
    """
    if user.role != "admin":
        raise HTTPException(status_code=403)

    form = await request.form()
    sql_file = form.get("sql_file")
    if form.get("confirm", "") != "RESTORE":
        return RedirectResponse(url="/settings/backup?error=You+must+type+RESTORE+to+confirm", status_code=302)
    if not sql_file or not hasattr(sql_file, "filename") or not sql_file.filename.endswith(".sql"):
        return RedirectResponse(url="/settings/backup?error=Only+.sql+files+are+accepted", status_code=302)

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".sql")
    with os.fdopen(tmp_fd, "wb") as out:
        out.write(await sql_file.read())

    username, ip, source = user.username, _client_ip(request), f"'{sql_file.filename}'"

    def background(path):
        time.sleep(1)  # let the response reach the browser first
        try:
            _run_restore(Path(path), source=source, username=username, ip=ip)
        except Exception as e:
            _restore_crashed(e, source, username)
        finally:
            Path(path).unlink(missing_ok=True)

    return _start_background_restore(background, tmp_path)


def _extract_backup_uploads(zf: zipfile.ZipFile, upload_dir: Path, log=None):
    """Extract the uploads/ entries of a full-backup zip into upload_dir.

    Every entry is confined to upload_dir: names that are absolute or use
    ".." to climb out (a "zip slip") are skipped and logged, so a crafted
    backup cannot overwrite application code or any other file.

    Returns:
        (extracted_count, skipped_count)
    """
    extracted = skipped = 0
    for name in zf.namelist():
        if not name.startswith("uploads/") or name.endswith("/"):
            continue
        dest = _contained_path(upload_dir, name[len("uploads/"):])
        if dest is None:
            skipped += 1
            if log:
                log.warning("RESTORE FULL: skipped unsafe path in zip: %r", name[:200])
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(zf.read(name))
        extracted += 1
    return extracted, skipped


@app.post("/settings/backup/restore-full")
async def restore_full(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Restore from a full .zip backup: database first, then uploaded files (admin only)."""
    if user.role != "admin":
        raise HTTPException(status_code=403)

    form = await request.form()
    zip_file = form.get("zip_file")
    if form.get("confirm", "") != "RESTORE":
        return RedirectResponse(url="/settings/backup?error=You+must+type+RESTORE+to+confirm", status_code=302)
    if not zip_file or not hasattr(zip_file, "filename") or not zip_file.filename.endswith(".zip"):
        return RedirectResponse(url="/settings/backup?error=Only+.zip+files+are+accepted", status_code=302)

    contents = await zip_file.read()
    if len(contents) > 2 * 1024 * 1024 * 1024:  # 2 GB limit
        return RedirectResponse(url="/settings/backup?error=File+too+large+(2+GB+max)", status_code=302)
    try:
        with zipfile.ZipFile(io.BytesIO(contents)) as zf:
            sql_names = [n for n in zf.namelist() if n.endswith(".sql")]
    except zipfile.BadZipFile:
        return RedirectResponse(url="/settings/backup?error=Not+a+valid+zip+file", status_code=302)
    if not sql_names:
        return RedirectResponse(url="/settings/backup?error=No+.sql+database+backup+found+in+the+zip", status_code=302)

    tmp_fd, zip_path = tempfile.mkstemp(suffix=".zip")
    with os.fdopen(tmp_fd, "wb") as out:
        out.write(contents)

    username, ip, source = user.username, _client_ip(request), f"full backup '{zip_file.filename}'"

    def background(zpath):
        time.sleep(1)  # let the response reach the browser first
        try:
            _restore_zip(Path(zpath), source=source, username=username, ip=ip)
        except Exception as e:
            _restore_crashed(e, source, username)
        finally:
            Path(zpath).unlink(missing_ok=True)

    return _start_background_restore(background, zip_path)




@app.get("/help")
def help_manual(user: User = Depends(get_current_user)):
    """Serve the C&R Vault User Manual PDF inline in the browser."""
    from fastapi.responses import FileResponse
    for candidate in [
        Path("/app/CR_Vault_User_Manual.pdf"),
        Path("/app/app/static/CR_Vault_User_Manual.pdf"),
        Path("CR_Vault_User_Manual.pdf"),
        Path("app/static/CR_Vault_User_Manual.pdf"),
    ]:
        if candidate.exists():
            return FileResponse(
                path=str(candidate),
                media_type="application/pdf",
                headers={"Content-Disposition": 'inline; filename="CR_Vault_User_Manual.pdf"'},
            )
    from fastapi.responses import HTMLResponse
    return HTMLResponse(
        "<h2>User Manual Not Found</h2>"
        "<p>Copy <b>CR_Vault_User_Manual.pdf</b> to the app root: "
        "<code>C:/C&amp;R/CR_Vault_User_Manual.pdf</code> on Windows or "
        "<code>/opt/crvault/CR_Vault_User_Manual.pdf</code> on Linux.</p>",
        status_code=404
    )


# ── FFL Directory ─────────────────────────────────────────────────────────────

@app.post("/settings/ffl-directory/import")
async def ffl_directory_import(
    request: Request,
    ffl_file: UploadFile = File(...),
    form_mode: str = Form("merge"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Import the ATF monthly FFL data file (.csv or .txt) into the local directory.

    Handles both the current CSV format and the legacy fixed-width TXT format.
    Reconstructs the 15-digit FFL number from its component fields. In "merge"
    mode (default) new entries are added and existing ones are updated by FFL
    number, keeping entries not present in the file; in "replace" mode the
    directory is cleared first for a clean reload.

    CSV columns: LIC_REGN,LIC_DIST,LIC_CNTY,LIC_TYPE,LIC_XPRDTE,LIC_SEQN,
                 LICENSE_NAME,BUSINESS_NAME,PREMISE_STREET,PREMISE_CITY,
                 PREMISE_STATE,PREMISE_ZIP_CODE,MAIL_STREET,MAIL_CITY,
                 MAIL_STATE,MAIL_ZIP_CODE,VOICE_PHONE
    """
    if user.role != "admin":
        raise HTTPException(status_code=403)

    contents = await ffl_file.read()
    try:
        text = contents.decode("utf-8-sig")  # handle BOM if present
    except Exception:
        text = contents.decode("latin-1", errors="replace")

    import csv as _csv, io as _io

    lines = text.splitlines()
    if not lines:
        return RedirectResponse(
            url="/settings/ffl-directory?error=File+appears+to+be+empty",
            status_code=302
        )

    # Detect format by checking if first line looks like a CSV header
    first = lines[0].strip()
    is_csv = ',' in first and 'LIC_REGN' in first.upper()
    is_txt_header = 'LIC_REGN' in first.upper() and ',' not in first

    def parse_row(row):
        """Convert a parsed row list into an FFLDirectory dict."""
        if len(row) < 17:
            return None
        try:
            regn = row[0].strip()
            dist = row[1].strip().zfill(2)
            cnty = row[2].strip().zfill(3)
            typ  = row[3].strip()
            xpr  = row[4].strip()
            seqn = row[5].strip().zfill(5)
            ffl_num = f"{regn}-{dist}-{cnty}-{typ}-{xpr}-{seqn}"
            def v(i): return row[i].strip() or None
            return {
                "ffl_number":     ffl_num,
                "license_type":   typ,
                "expiration_date": xpr,
                "license_name":   v(6),
                "business_name":  v(7),
                "premise_street": v(8),
                "premise_city":   v(9),
                "premise_state":  v(10),
                "premise_zip":    v(11),
                "mail_street":    v(12),
                "mail_city":      v(13),
                "mail_state":     v(14),
                "mail_zip":       v(15),
                "phone":          v(16),
            }
        except Exception:
            return None

    # Parse all data rows
    rows = []
    if is_csv or not is_txt_header:
        # CSV format (current ATF format)
        reader = _csv.reader(_io.StringIO(text))
        for i, row in enumerate(reader):
            if i == 0 and not row[0].strip().isdigit():
                continue  # skip header
            if row and row[0].strip().isdigit():
                rows.append(row)
    else:
        # Legacy space-delimited TXT format
        for line in lines:
            if line and line[0].isdigit():
                reader = _csv.reader([line], delimiter=' ', quotechar='"',
                                     skipinitialspace=True)
                parts = [p for p in next(reader) if p]
                rows.append(parts)

    if not rows:
        return RedirectResponse(
            url="/settings/ffl-directory?error=No+data+rows+found.+Check+the+file+format.",
            status_code=302
        )

    # Import mode: "merge" (default) adds new entries and updates existing ones
    # by FFL number, keeping entries not present in this file; "replace" clears
    # the directory first for a clean reload.
    mode = (form_mode or "merge").lower()
    if mode not in ("merge", "replace"):
        mode = "merge"

    if mode == "replace":
        db.query(FFLDirectory).delete()
        db.flush()
        existing = {}
    else:
        existing = {d.ffl_number: d for d in db.query(FFLDirectory).all()}

    added = 0
    updated = 0
    errors = 0
    for row in rows:
        parsed = parse_row(row)
        if not parsed:
            errors += 1
            continue
        num = parsed["ffl_number"]
        current = existing.get(num)
        if current is not None:
            for k, v in parsed.items():
                setattr(current, k, v)
            updated += 1
        else:
            new_entry = FFLDirectory(**parsed)
            db.add(new_entry)
            existing[num] = new_entry
            added += 1
        if (added + updated) % 5000 == 0:
            db.flush()

    db.commit()
    if mode == "replace":
        msg = f"Replaced directory: {added} FFL records imported ({errors} skipped)"
    else:
        msg = f"Merged directory: {added} added, {updated} updated ({errors} skipped)"
    write_audit(db, username=user.username, action="import", entity_type="ffl_directory",
                detail=f"{msg} from '{ffl_file.filename}'", request=request)
    db.commit()
    return RedirectResponse(
        url=f"/settings/ffl-directory?msg={msg.replace(' ', '+')}",
        status_code=302
    )



@app.post("/settings/backup/patch")
async def patch_database(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Apply a plain SQL patch file directly to the database.

    Unlike the full restore route, this accepts any valid SQL file and runs it
    without wiping existing data. Useful for targeted UPDATE/INSERT patches,
    value corrections, or one-off migrations. Runs synchronously and returns
    the result immediately so errors are visible in the UI.

    Restricted to admin users only.
    """
    import subprocess
    import tempfile
    import os

    if user.role != "admin":
        raise HTTPException(status_code=403)

    form = await request.form()
    confirm = form.get("confirm", "")
    sql_file = form.get("patch_file")

    if confirm != "PATCH":
        return RedirectResponse(
            url="/settings/backup?error=Type+PATCH+in+the+confirmation+field",
            status_code=302
        )

    if not sql_file or not sql_file.filename:
        return RedirectResponse(
            url="/settings/backup?error=No+file+selected",
            status_code=302
        )

    contents = await sql_file.read()
    if not contents:
        return RedirectResponse(
            url="/settings/backup?error=Uploaded+file+is+empty",
            status_code=302
        )

    # Write to temp file
    suffix = ".sql"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(contents)
        tmp_path = tmp.name

    dbuser = os.getenv("DB_USER", "crvault")
    dbname = os.getenv("DB_NAME", "crvault")
    dbhost = os.getenv("DB_HOST", "db")
    dbpass = os.getenv("DB_PASSWORD", "")

    env = os.environ.copy()
    env["PGPASSWORD"] = dbpass

    try:
        result = subprocess.run(
            ["psql", "-h", dbhost, "-U", dbuser, "-d", dbname,
             "--single-transaction", "-f", tmp_path, "-v", "ON_ERROR_STOP=1"],
            capture_output=True,
            env=env,
            timeout=120,
        )
        stdout = result.stdout.decode(errors="replace")
        stderr = result.stderr.decode(errors="replace")

        if result.returncode == 0:
            # Count UPDATE/INSERT lines from psql output
            updates = stdout.count("UPDATE") + stdout.count("INSERT")
            write_audit(db, username=user.username, action="patch", entity_type="backup",
                        detail=f"Applied SQL patch '{sql_file.filename}' ({updates} statements)",
                        request=request)
            db.commit()
            return RedirectResponse(
                url=f"/settings/backup?msg=Patch+applied+successfully.+{updates}+statements+executed.",
                status_code=302
            )
        else:
            # Return first error line for display
            err_line = next(
                (l for l in stderr.split("\n") if "ERROR" in l),
                stderr[:200]
            )
            import urllib.parse
            err_enc = urllib.parse.quote(err_line[:200])
            return RedirectResponse(
                url=f"/settings/backup?error={err_enc}",
                status_code=302
            )
    except subprocess.TimeoutExpired:
        return RedirectResponse(
            url="/settings/backup?error=Patch+timed+out+after+120+seconds",
            status_code=302
        )
    except Exception as e:
        return RedirectResponse(
            url=f"/settings/backup?error=Patch+failed:+{str(e)[:100]}",
            status_code=302
        )
    finally:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass


@app.get("/settings/ffl-directory")
def ffl_directory_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    msg: str = "",
    error: str = "",
):
    """Render the FFL Directory import/status page (admin only)."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    count = db.query(FFLDirectory).count()
    # Get most recently imported record's timestamp
    latest = db.query(FFLDirectory).order_by(FFLDirectory.imported_at.desc()).first()
    return templates.TemplateResponse(request, "settings_ffl_directory.html", {
        "request": request, "user": user,
        "msg": msg, "error": error,
        "count": count,
        "imported_at": latest.imported_at if latest else None,
    })


def decode_ffl_expiration(code: str) -> str:
    """Decode ATF LIC_XPRDTE code (e.g. '3M') to a YYYY-MM-DD date string.

    The first character is the last digit of the expiration year.
    The second character is the month: A=Jan, B=Feb, C=Mar, D=Apr, E=May,
    F=Jun, G=Jul, H=Aug, J=Sep, K=Oct, L=Nov, M=Dec (I is skipped).
    FFL licenses are valid for 3 years, so we pick the nearest future year
    ending in that digit.
    """
    if not code or len(code) < 2:
        return None
    month_map = {
        'A': 1, 'B': 2, 'C': 3, 'D': 4, 'E': 5, 'F': 6,
        'G': 7, 'H': 8, 'J': 9, 'K': 10, 'L': 11, 'M': 12,
    }
    try:
        year_digit = int(code[0])
        month = month_map.get(code[1].upper())
        if month is None:
            return None
        # Find the nearest year (past or future within 3 years) ending in year_digit
        from datetime import date
        current_year = date.today().year
        # Try current decade first, then next
        for decade_start in [current_year - current_year % 10,
                              current_year - current_year % 10 + 10]:
            candidate = decade_start + year_digit
            # FFL is valid 3 years; pick year that's within ~3 years of now
            if abs(candidate - current_year) <= 4:
                return f"{candidate:04d}-{month:02d}-01"
        # Fallback: just use current decade
        year = current_year - (current_year % 10) + year_digit
        return f"{year:04d}-{month:02d}-01"
    except Exception:
        return None


@app.get("/api/ffl-lookup")
def ffl_lookup(
    ffl_number: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Look up an FFL number in the local directory and return matching record as JSON.

    Normalizes the input by stripping spaces/dashes to match against the
    stored format. Returns the best match or 404 if not found.
    """
    # Normalize: strip non-alphanumeric and rebuild with dashes
    import re as _re
    raw = _re.sub(r'[^0-9A-Za-z]', '', ffl_number)
    # ATF FFL number parts: 1-2-3-2-2-5 digits
    if len(raw) == 15:
        num = f"{raw[0]}-{raw[1:3]}-{raw[3:6]}-{raw[6:8]}-{raw[8:10]}-{raw[10:15]}"
    else:
        num = ffl_number.strip()

    entry = db.query(FFLDirectory).filter(FFLDirectory.ffl_number == num).first()
    if not entry:
        # Try partial match on last 5 digits (sequence number)
        seq = raw[-5:] if len(raw) >= 5 else raw
        entry = db.query(FFLDirectory).filter(
            FFLDirectory.ffl_number.like(f"%-{seq}")
        ).first()

    if not entry:
        raise HTTPException(status_code=404, detail="FFL not found in local directory")

    return {
        "ffl_number":      entry.ffl_number,
        "license_name":    entry.license_name,
        "business_name":   entry.business_name,
        "premise_street":  entry.premise_street,
        "premise_city":    entry.premise_city,
        "premise_state":   entry.premise_state,
        "premise_zip":     entry.premise_zip,
        "phone":           entry.phone,
        "license_type":    entry.license_type,
        "expiration_date": decode_ffl_expiration(entry.expiration_date),
    }


# ── Settings ──────────────────────────────────────────────────────────────────

@app.get("/settings", response_class=HTMLResponse)
def settings_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Render the Settings landing page."""
    return templates.TemplateResponse(request, "settings.html", {
        "request": request, "user": user
    })


@app.get("/settings/profile", response_class=HTMLResponse)
def settings_profile_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    saved: str = ""
):
    """Render the user profile/settings page."""
    return templates.TemplateResponse(request, "settings_profile.html", {
        "request": request, "user": user, "saved": saved
    })


@app.post("/settings/profile")
async def settings_profile_update(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Handle profile form submission. Updates name, address, FFL number, and optionally password."""
    form = await request.form()
    def f(k): return form.get(k, "") or None

    # Capture prior license identity to detect a renewal
    old_number = user.ffl_number
    old_expiration = user.license_expiration
    before = _audit_values(db, user, columns=AUDIT_PROFILE)

    user.full_name = form.get("full_name", user.full_name)
    user.ffl_number = f("ffl_number")
    exp_raw = form.get("license_expiration", "")
    try:
        user.license_expiration = date.fromisoformat(exp_raw) if exp_raw else None
    except ValueError:
        user.license_expiration = old_expiration
    user.address_line1 = f("address_line1")
    user.address_line2 = f("address_line2")
    user.city = f("city")
    user.state = f("state")
    user.zip_code = f("zip_code")
    user.phone = f("phone")

    new_pw = form.get("new_password", "")
    if new_pw:
        # Changing the password requires the current one, so an unattended
        # signed-in browser (or a stolen session) can't be used to take over
        # the account.
        if not verify_password(form.get("current_password", ""), user.hashed_password):
            # Discard this request's profile edits BEFORE committing the
            # audit entry, so nothing from the refused save is persisted.
            db.refresh(user)
            write_audit(db, username=user.username, action="update_failed",
                        entity_type="profile", entity_id=user.id,
                        detail="Password change refused: wrong current password",
                        request=request)
            db.commit()
            return templates.TemplateResponse(request, "settings_profile.html", {
                "request": request, "user": user,
                "error": "Current password is incorrect. Nothing was changed."
            }, status_code=400)
        if len(new_pw) < MIN_PASSWORD_LENGTH:
            return templates.TemplateResponse(request, "settings_profile.html", {
                "request": request, "user": user,
                "error": f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
            }, status_code=400)
        confirm = form.get("confirm_password", "")
        if new_pw != confirm:
            return templates.TemplateResponse(request, "settings_profile.html", {
                "request": request, "user": user, "error": "Passwords do not match"
            }, status_code=400)
        user.hashed_password = hash_password(new_pw)
        # Sign out every other session; this browser gets a new cookie below.
        revoke_sessions(user)

    # Record prior license values if the number or expiration changed.
    # A first-time entry (no previous number or expiration) is not a renewal.
    license_changed = (user.ffl_number != old_number or
                       user.license_expiration != old_expiration)
    if license_changed and (old_number or old_expiration):
        db.add(UserLicenseHistory(
            user_id=user.id,
            old_ffl_number=old_number,
            old_expiration_date=old_expiration,
        ))

    # Audit the save. Password changes are noted without any password data.
    write_audit_changes(db, user=user, request=request, entity_type="profile", record=user,
                        before=before, summary="Updated profile", labels={"ffl_number": "license number"},
                        extra=("password changed",) if new_pw else ())

    db.commit()
    response = RedirectResponse(url="/settings/profile?saved=1", status_code=302)
    if new_pw:
        _set_session_cookie(response, user)
    return response


@app.post("/settings/sessions/revoke")
def revoke_my_sessions(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Sign the current user out of every other browser and device.

    Useful after using a shared computer or losing a phone. This browser
    stays signed in with a fresh session.
    """
    revoke_sessions(user)
    write_audit(db, username=user.username, action="update", entity_type="profile",
                entity_id=user.id, detail="Signed out all other sessions", request=request)
    db.commit()
    response = RedirectResponse(url="/settings/profile?saved=sessions", status_code=302)
    _set_session_cookie(response, user)
    return response


# ── User Management ───────────────────────────────────────────────────────────

@app.get("/settings/audit", response_class=HTMLResponse)
def settings_audit_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    action: str = "",
    limit: str = "500",
    date_from: str = "",
    date_to: str = "",
):
    """Render the Audit Log page (admin only).

    Shows audit entries newest first, with optional filters by action type,
    a date range (inclusive), and a configurable row limit (100 / 500 / 1000
    / all).
    """
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    q = db.query(AuditLog)
    if action:
        q = q.filter(AuditLog.action == action)

    # Date-range filter (inclusive). date_to is extended to end-of-day so the
    # whole selected day is included rather than stopping at midnight.
    from datetime import datetime as _dt, timedelta as _td
    if date_from:
        try:
            q = q.filter(AuditLog.timestamp >= _dt.strptime(date_from, "%Y-%m-%d"))
        except ValueError:
            pass
    if date_to:
        try:
            end = _dt.strptime(date_to, "%Y-%m-%d") + _td(days=1)
            q = q.filter(AuditLog.timestamp < end)
        except ValueError:
            pass

    q = q.order_by(AuditLog.timestamp.desc())

    # Row limit. "all" removes the cap; anything else is clamped to a sane int.
    allowed_limits = {"100": 100, "500": 500, "1000": 1000, "all": None}
    if limit not in allowed_limits:
        limit = "500"
    row_cap = allowed_limits[limit]
    if row_cap is not None:
        q = q.limit(row_cap)
    entries = q.all()

    # Distinct actions for the filter dropdown
    actions = [r[0] for r in db.query(AuditLog.action).distinct().all() if r[0]]
    return templates.TemplateResponse(request, "settings_audit.html", {
        "request": request, "user": user,
        "entries": entries, "actions": sorted(actions),
        "current_action": action,
        "current_limit": limit,
        "date_from": date_from, "date_to": date_to,
    })


@app.get("/settings/users", response_class=HTMLResponse)
def settings_users_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    saved: str = "",
    error: str = "",
):
    """Render the User Management page (admin only)."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    users = db.query(User).order_by(User.created_at).all()
    return templates.TemplateResponse(request, "settings_users.html", {
        "request": request, "user": user, "users": users,
        "saved": saved, "error": error
    })


@app.post("/settings/users/new")
async def settings_users_create(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Handle new user creation form. Validates username uniqueness and password strength."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    form = await request.form()
    username = (form.get("username") or "").strip()[:50]
    password = form.get("password") or ""
    role = form.get("role") or "read"
    if role not in ("read", "write", "admin"):
        role = "read"

    if not username or not password:
        users = db.query(User).order_by(User.created_at).all()
        return templates.TemplateResponse(request, "settings_users.html", {
            "request": request, "user": user, "users": users,
            "error": "Username and password are required."
        })
    if len(password) < MIN_PASSWORD_LENGTH:
        users = db.query(User).order_by(User.created_at).all()
        return templates.TemplateResponse(request, "settings_users.html", {
            "request": request, "user": user, "users": users,
            "error": "Password must be at least 10 characters."
        })
    if db.query(User).filter(User.username == username).first():
        users = db.query(User).order_by(User.created_at).all()
        return templates.TemplateResponse(request, "settings_users.html", {
            "request": request, "user": user, "users": users,
            "error": f"Username '{username}' already exists."
        })

    new_user = User(
        username=username,
        hashed_password=hash_password(password),
        role=role,
    )
    db.add(new_user)
    db.commit()
    write_audit(db, username=user.username, action="create", entity_type="user",
                entity_id=new_user.id, detail=f"Created user '{username}' with role {role}",
                request=request)
    db.commit()
    return RedirectResponse(url="/settings/users?saved=1", status_code=302)


@app.post("/settings/users/{user_id}/role")
async def settings_users_change_role(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Change another user's role. Admins cannot change their own role."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404)
    if target.id == user.id:
        return RedirectResponse(url="/settings/users?error=Cannot+change+your+own+role", status_code=302)
    form = await request.form()
    new_role = form.get("role") or "read"
    if new_role not in ("read", "write", "admin"):
        new_role = "read"
    old_role, target.role = target.role, new_role
    revoke_sessions(target)  # role change takes effect with a fresh sign-in
    write_audit(db, username=user.username, action="update", entity_type="user",
                entity_id=target.id, detail=f"Changed role of '{target.username}' from {old_role} to {new_role}",
                request=request)
    db.commit()
    return RedirectResponse(url="/settings/users?saved=1", status_code=302)


@app.post("/settings/users/{user_id}/reset-password")
async def settings_users_reset_password(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Reset another user's password. Admins cannot reset their own password this way
    (they should use Settings → Profile instead)."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404)
    if target.id == user.id:
        return RedirectResponse(
            url="/settings/users?error=Use+Settings+%E2%86%92+Profile+to+change+your+own+password",
            status_code=302
        )
    form = await request.form()
    new_pw = form.get("new_password", "")
    confirm = form.get("confirm_password", "")
    if not new_pw:
        return RedirectResponse(
            url="/settings/users?error=Password+cannot+be+empty",
            status_code=302
        )
    if len(new_pw) < MIN_PASSWORD_LENGTH:
        return RedirectResponse(
            url="/settings/users?error=Password+must+be+at+least+10+characters",
            status_code=302
        )
    if new_pw != confirm:
        return RedirectResponse(
            url="/settings/users?error=Passwords+do+not+match",
            status_code=302
        )
    target.hashed_password = hash_password(new_pw)
    revoke_sessions(target)  # anyone using the old password is signed out
    write_audit(db, username=user.username, action="update", entity_type="user",
                entity_id=target.id, detail=f"Reset password for '{target.username}'",
                request=request)
    db.commit()
    return RedirectResponse(
        url=f"/settings/users?saved=1",
        status_code=302
    )


@app.post("/settings/users/{user_id}/delete")
async def settings_users_delete(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete a user account. Admins cannot delete their own account."""
    if user.role != "admin":
        raise HTTPException(status_code=403)
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404)
    if target.id == user.id:
        return RedirectResponse(url="/settings/users?error=Cannot+delete+your+own+account", status_code=302)
    _uname = target.username
    db.delete(target)
    write_audit(db, username=user.username, action="delete", entity_type="user",
                entity_id=user_id, detail=f"Deleted user '{_uname}'", request=request)
    db.commit()
    return RedirectResponse(url="/settings/users?saved=1", status_code=302)
