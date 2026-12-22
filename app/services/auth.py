"""Authentication and RBAC service using stdlib ``scrypt`` and HMAC-signed sessions.

Why ``scrypt`` + HMAC-signed DB sessions:
- Zero extra C-extension dependency (works identically on macOS, Linux, and Docker).
- Random per-user salt + constant-time digest comparison protects against timing attacks.
- Storing active ``token_id`` rows in ``auth_sessions`` makes logout/revocation immediate.

Mode separation:
- ``dev_local``: seeds local demo accounts (admin, recruiter, reviewer) with a documented
  dev-only password and permits unauthenticated local browsing when explicitly enabled.
- ``production``: rejects the default secret, seeds zero default passwords, and fails
  closed with HTTP 401/403 on every protected ``/api/v1`` endpoint.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
from fastapi import HTTPException, Request, status

from app.config import DEFAULT_DEV_AUTH_SECRET, Settings
from app.database.platform_store import initialize_platform_schema
from app.models.platform import AuthUser, UserRole

SESSION_TTL_HOURS = 12
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32

DEV_LOCAL_USERS: tuple[tuple[str, str, str, UserRole], ...] = (
    ("USR-ADMIN", "admin@antbox.local", "Local Admin", "admin"),
    ("USR-RECRUITER", "recruiter@antbox.local", "Local Recruiter", "recruiter"),
    ("USR-REVIEWER", "reviewer@antbox.local", "Local Reviewer", "reviewer"),
)
# Clearly marked dev-local credential (never seeded in production mode).
DEV_LOCAL_PASSWORD = "AntBoxDev!2026"


def hash_password(password: str) -> str:
    """Hash a password with random salt and ``hashlib.scrypt``."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a candidate password against a stored ``scrypt`` hash in constant time."""
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n_val, r_val, p_val = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
    except ValueError:
        return False
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n_val,
        r=r_val,
        p=p_val,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


def _sign_token(token_id: str, user_id: str, secret: str) -> str:
    payload = f"{token_id}.{user_id}".encode()
    encoded = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{encoded}.{sig}"


def _verify_token_signature(token: str, secret: str) -> tuple[str, str] | None:
    if "." not in token:
        return None
    encoded, provided_sig = token.rsplit(".", 1)
    expected_sig = hmac.new(
        secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        return None
    padding = "=" * (-len(encoded) % 4)
    try:
        raw = base64.urlsafe_b64decode(encoded + padding).decode("utf-8")
        token_id, user_id = raw.split(".", 1)
        return token_id, user_id
    except (ValueError, UnicodeDecodeError):
        return None


def validate_auth_settings(settings: Settings) -> None:
    """Fail fast in production if an operator left the default dev auth secret."""
    if settings.auth_mode == "production" and settings.auth_secret == DEFAULT_DEV_AUTH_SECRET:
        raise ValueError(
            "Production mode requires ANTBOX_AUTH_SECRET to be set to a strong random secret."
        )


def ensure_dev_users_seeded(db_path: Path, settings: Settings) -> None:
    """Seed local dev accounts ONLY when running in ``dev_local`` mode."""
    if settings.auth_mode != "dev_local" or not db_path.exists():
        return
    con = duckdb.connect(str(db_path))
    try:
        initialize_platform_schema(con)
        for uid, email, display_name, role in DEV_LOCAL_USERS:
            exists = con.execute("SELECT 1 FROM users WHERE email = ?", [email]).fetchone()
            if exists is None:
                con.execute(
                    """
                    INSERT INTO users (user_id, email, display_name, role, password_hash, is_active, created_at)
                    VALUES (?, ?, ?, ?, ?, TRUE, ?)
                    """,
                    [
                        uid,
                        email,
                        display_name,
                        role,
                        hash_password(DEV_LOCAL_PASSWORD),
                        datetime.now(UTC),
                    ],
                )
    finally:
        con.close()


def authenticate_user(
    db_path: Path,
    email: str,
    password: str,
    settings: Settings,
) -> tuple[str, datetime, AuthUser] | None:
    """Authenticate email/password and issue a signed DB-backed session token."""
    ensure_dev_users_seeded(db_path, settings)
    con = duckdb.connect(str(db_path))
    try:
        initialize_platform_schema(con)
        row = con.execute(
            """
            SELECT user_id, email, display_name, role, password_hash, is_active
            FROM users
            WHERE lower(email) = lower(?)
            """,
            [email.strip()],
        ).fetchone()
        if row is None or not bool(row[5]):
            return None
        if not verify_password(password, str(row[4])):
            return None

        user = AuthUser(
            user_id=str(row[0]),
            email=str(row[1]),
            display_name=str(row[2]),
            role=str(row[3]),  # type: ignore[arg-type]
            is_active=True,
        )
        token_id = f"TOK-{uuid.uuid4().hex}"
        now = datetime.now(UTC)
        expires = now + timedelta(hours=SESSION_TTL_HOURS)
        con.execute(
            """
            INSERT INTO auth_sessions (token_id, user_id, issued_at, expires_at, revoked)
            VALUES (?, ?, ?, ?, FALSE)
            """,
            [token_id, user.user_id, now, expires],
        )
        token = _sign_token(token_id, user.user_id, settings.auth_secret)
        return token, expires, user
    finally:
        con.close()


def revoke_session_token(db_path: Path, token: str, settings: Settings) -> bool:
    """Revoke a session token immediately so subsequent requests fail with 401."""
    parsed = _verify_token_signature(token, settings.auth_secret)
    if parsed is None or not db_path.exists():
        return False
    token_id, _ = parsed
    con = duckdb.connect(str(db_path))
    try:
        initialize_platform_schema(con)
        con.execute("UPDATE auth_sessions SET revoked = TRUE WHERE token_id = ?", [token_id])
        return True
    finally:
        con.close()


def resolve_bearer_user(db_path: Path, token: str, settings: Settings) -> AuthUser | None:
    """Validate token signature, revocation flag, expiry, and active user status."""
    parsed = _verify_token_signature(token, settings.auth_secret)
    if parsed is None or not db_path.exists():
        return None
    token_id, user_id = parsed
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
        if not {"auth_sessions", "users"}.issubset(tables):
            return None
        row = con.execute(
            """
            SELECT u.user_id, u.email, u.display_name, u.role, u.is_active,
                   s.expires_at, s.revoked
            FROM auth_sessions s
            JOIN users u ON u.user_id = s.user_id
            WHERE s.token_id = ? AND s.user_id = ?
            """,
            [token_id, user_id],
        ).fetchone()
        if row is None or bool(row[6]) or not bool(row[4]):
            return None
        expires_at: datetime = row[5]
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at < datetime.now(UTC):
            return None
        return AuthUser(
            user_id=str(row[0]),
            email=str(row[1]),
            display_name=str(row[2]),
            role=str(row[3]),  # type: ignore[arg-type]
            is_active=True,
        )
    finally:
        con.close()


def get_current_user(
    request: Request,
    *,
    db_path: Path,
    settings: Settings,
    allowed_roles: tuple[UserRole, ...] | None = None,
) -> AuthUser:
    """Extract and authorize the caller according to ``auth_mode`` and ``allowed_roles``.

    In ``production`` mode a valid Bearer token is strictly required for every request.
    In ``dev_local`` mode a Bearer token is honored when sent; when omitted on a local
    dev workstation, an explicit ``dev-local`` admin identity is returned so local
    exploration works smoothly while still letting tests and the UI switch roles.
    """
    auth_header = request.headers.get("Authorization", "")
    token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""

    if token:
        user = resolve_bearer_user(db_path, token, settings)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session token.",
            )
    elif settings.auth_mode == "dev_local":
        user = AuthUser(
            user_id="USR-DEV-LOCAL",
            email="dev-local@antbox.local",
            display_name="Local Dev Operator",
            role="admin",
            is_active=True,
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Sign in via POST /api/v1/auth/login.",
        )

    if allowed_roles is not None and user.role not in allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{user.role}' is not permitted for this action (requires {', '.join(allowed_roles)}).",
        )
    return user
