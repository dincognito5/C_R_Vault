"""
auth.py — Authentication and Authorization

Handles JWT token creation and validation, password hashing/verification,
and FastAPI dependency functions for protecting routes.

Token flow:
    1. User POSTs credentials to /login
    2. Server validates and calls create_access_token()
    3. Token is stored in an HttpOnly cookie
    4. On each request, get_current_user() reads and validates the cookie
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0


import os
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
import jwt  # PyJWT
from jwt import InvalidTokenError
from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User

# ── Configuration ─────────────────────────────────────────────────────────────

# Secret key for signing JWTs — must be a long random string in production.
# Loaded from the SECRET_KEY environment variable set in docker-compose.yml.
# The application refuses to start without it, so a known default key can
# never be used to forge session tokens.
def is_placeholder(value: Optional[str]) -> bool:
    """True if a secret is missing or still a documented placeholder value.

    Covers every placeholder ever shipped in .env.example ("change_me...")
    and the old built-in default, case-insensitively.
    """
    v = (value or "").strip().lower()
    return (not v or v.startswith("change_me") or v.startswith("changeme")
            or v == "dev-secret-key-change-in-production")


SECRET_KEY = os.getenv("SECRET_KEY")
if is_placeholder(SECRET_KEY):
    raise RuntimeError(
        "SECRET_KEY environment variable is not set (or still uses the insecure "
        "placeholder). Generate one with:\n"
        "    python3 -c \"import secrets; print(secrets.token_hex(32))\"\n"
        "and set it in your .env file before starting C&R Vault."
    )
if len(SECRET_KEY) < 32:
    raise RuntimeError(
        "SECRET_KEY is too short to be secure. Generate a 64-character key with:\n"
        "    python3 -c \"import secrets; print(secrets.token_hex(32))\""
    )

# Minimum length for any account password.
MIN_PASSWORD_LENGTH = 10

# JWT signing algorithm (HS256 = HMAC-SHA256)
ALGORITHM = "HS256"

# Session length — 24 hours before the token expires and the user must log in again
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24


# ── Password Hashing ──────────────────────────────────────────────────────────

def verify_password(plain: str, hashed: str) -> bool:
    """
    Verify a plaintext password against a stored bcrypt hash.

    Args:
        plain:  The password string entered by the user.
        hashed: The bcrypt hash stored in the database.

    Returns:
        True if the password matches, False otherwise.
    """
    return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


def hash_password(plain: str) -> str:
    """
    Hash a plaintext password using bcrypt with a random salt.

    Args:
        plain: The plaintext password to hash.

    Returns:
        A bcrypt hash string safe to store in the database.
    """
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


# ── JWT Tokens ────────────────────────────────────────────────────────────────

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    Create a signed JWT access token.

    Args:
        data:          Payload to encode (typically {"sub": username}).
        expires_delta: Custom expiry duration; defaults to ACCESS_TOKEN_EXPIRE_MINUTES.

    Returns:
        A signed JWT string to be stored in the session cookie.
    """
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


# ── Route Dependencies ────────────────────────────────────────────────────────

def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """
    FastAPI dependency that reads and validates the session cookie.

    Raises HTTP 307 (redirect to /login) if:
        - The cookie is missing
        - The token is expired or cryptographically invalid
        - The username in the token no longer exists in the database

    Args:
        request: The incoming request (used to read cookies).
        db:      SQLAlchemy session injected by FastAPI.

    Returns:
        The authenticated User ORM object.
    """
    token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(status_code=307, headers={"Location": "/login"})

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise HTTPException(status_code=307, headers={"Location": "/login"})
    except InvalidTokenError:
        raise HTTPException(status_code=307, headers={"Location": "/login"})

    user = db.query(User).filter(User.username == username).first()
    if user is None:
        raise HTTPException(status_code=307, headers={"Location": "/login"})

    # Reject tokens issued before the user's sessions were revoked.
    if payload.get("tv", 0) != session_version(user):
        raise HTTPException(status_code=307, headers={"Location": "/login"})

    return user


def session_version(user: User) -> int:
    """The user's current session generation (None in older rows counts as 0)."""
    return user.token_version or 0


def token_for(user: User) -> str:
    """Create a session token for `user`, bound to their current session generation."""
    return create_access_token({"sub": user.username, "tv": session_version(user)})


def revoke_sessions(user: User) -> None:
    """Invalidate every existing session token for `user`.

    Takes effect on their next request. The caller commits the change; to
    keep the acting user signed in on this device, issue them a new cookie
    with token_for() afterwards.
    """
    user.token_version = session_version(user) + 1


def require_auth(request: Request, db: Session = Depends(get_db)) -> User:
    """
    Alternative auth dependency that issues a redirect instead of an exception.

    Useful in page-level GET routes where returning a RedirectResponse is
    preferable to raising an HTTPException.

    Args:
        request: The incoming request.
        db:      SQLAlchemy session injected by FastAPI.

    Returns:
        The authenticated User, or a RedirectResponse to /login.
    """
    try:
        return get_current_user(request, db)
    except HTTPException:
        return RedirectResponse(url="/login", status_code=302)
