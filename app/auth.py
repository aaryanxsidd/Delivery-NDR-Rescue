import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import deque
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app import database
from app.config import settings


SESSION_COOKIE_NAME = "dellivery_ops_session"
CSRF_COOKIE_NAME = "dellivery_ops_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32

# Login brute-force protection: max 5 failed attempts per 300s per client IP.
_MAX_LOGIN_ATTEMPTS = 5
_LOGIN_WINDOW_SECONDS = 300
_login_failures: dict[str, deque[float]] = {}
_login_lock = threading.Lock()

# Revoked session JTIs (logout invalidates token server-side as well as clearing cookies).
_revoked_jtis: dict[str, float] = {}
_revoked_lock = threading.Lock()


auth_router = APIRouter(prefix="/api/ops/auth", tags=["Operator Auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


def hash_operator_password(password: str) -> str:
    """Generate a salted scrypt password hash string for OPS_OPERATOR_PASSWORD_HASH."""
    if not password:
        raise ValueError("Password cannot be empty.")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_operator_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored scrypt hash using constant-time comparison."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False

    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    padding = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode((raw + padding).encode("ascii"))


def _get_session_secret() -> bytes:
    secret = settings.OPS_SESSION_SECRET
    if not secret or len(secret) < 16:
        raise RuntimeError("OPS_SESSION_SECRET is not configured securely.")
    return secret.encode("utf-8")


def create_session_token(username: str) -> tuple[str, str]:
    """Create a signed, expiring session token and paired CSRF token."""
    secret = _get_session_secret()
    now = int(time.time())
    ttl = max(60, int(settings.OPS_SESSION_TTL_SECONDS))
    csrf_token = secrets.token_urlsafe(24)
    payload = {
        "sub": username,
        "iat": now,
        "exp": now + ttl,
        "jti": secrets.token_hex(16),
        "csrf": csrf_token,
    }
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    sig = hmac.new(secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
    token = f"{payload_b64}.{_b64url_encode(sig)}"
    return token, csrf_token


def verify_session_token(token: str) -> dict | None:
    """Verify signature, expiration, and revocation status of a session token."""
    if not token or "." not in token:
        return None
    try:
        secret = _get_session_secret()
    except RuntimeError:
        return None

    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts

    expected_sig = hmac.new(
        secret, payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    try:
        provided_sig = _b64url_decode(sig_b64)
    except Exception:
        return None

    if not hmac.compare_digest(expected_sig, provided_sig):
        return None

    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        return None

    if not isinstance(payload, dict):
        return None

    now = int(time.time())
    exp = payload.get("exp")
    if not isinstance(exp, int) or exp <= now:
        return None

    jti = payload.get("jti")
    if not jti:
        return None

    try:
        if database.is_session_jti_revoked(jti):
            return None
    except Exception:
        pass

    with _revoked_lock:
        # Prune expired revocations lazily.
        expired_keys = [k for k, v in _revoked_jtis.items() if v <= now]
        for k in expired_keys:
            _revoked_jtis.pop(k, None)
        if jti in _revoked_jtis:
            return None

    return payload


def _client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _check_login_rate_limit(ip: str):
    try:
        db_attempts = database.get_active_login_failures(ip, _LOGIN_WINDOW_SECONDS)
        if len(db_attempts) >= _MAX_LOGIN_ATTEMPTS:
            now_epoch = time.time()
            retry_after = int(max(1, _LOGIN_WINDOW_SECONDS - (now_epoch - db_attempts[0])))
            raise HTTPException(
                status_code=429,
                detail="Too many failed login attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )
        return
    except HTTPException:
        raise
    except Exception:
        pass

    now = time.monotonic()
    with _login_lock:
        attempts = _login_failures.setdefault(ip, deque())
        while attempts and now - attempts[0] >= _LOGIN_WINDOW_SECONDS:
            attempts.popleft()
        if len(attempts) >= _MAX_LOGIN_ATTEMPTS:
            retry_after = int(
                max(1, _LOGIN_WINDOW_SECONDS - (now - attempts[0]))
            )
            raise HTTPException(
                status_code=429,
                detail="Too many failed login attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )


def _record_login_failure(ip: str):
    try:
        database.record_login_failure_db(ip, _LOGIN_WINDOW_SECONDS)
        return
    except Exception:
        pass
    now = time.monotonic()
    with _login_lock:
        attempts = _login_failures.setdefault(ip, deque())
        attempts.append(now)


def _clear_login_failures(ip: str):
    try:
        database.clear_login_failures_db(ip)
    except Exception:
        pass
    with _login_lock:
        _login_failures.pop(ip, None)


def _extract_origin(header_value: str) -> str | None:
    parsed = urlparse(header_value.strip())
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    return None


def _validate_origin_and_csrf(request: Request, session_payload: dict):
    """Enforce Origin/Referer check and CSRF token match on state-changing requests."""
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return

    allowed_origins = set(settings.CORS_ALLOWED_ORIGINS)
    base_origin = _extract_origin(str(request.base_url))
    if base_origin:
        allowed_origins.add(base_origin)

    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    if origin:
        extracted = _extract_origin(origin)
        if not extracted or extracted not in allowed_origins:
            raise HTTPException(status_code=403, detail="Origin not allowed")
    elif referer:
        extracted = _extract_origin(referer)
        if not extracted or extracted not in allowed_origins:
            raise HTTPException(status_code=403, detail="Referer origin not allowed")

    header_csrf = request.headers.get(CSRF_HEADER_NAME, "")
    token_csrf = session_payload.get("csrf", "")
    if not header_csrf or not token_csrf or not hmac.compare_digest(header_csrf, token_csrf):
        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token")


def require_operator_auth(request: Request) -> dict:
    """FastAPI dependency protecting all /api/ops/* endpoints."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(token) if token else None
    if not payload:
        raise HTTPException(
            status_code=401,
            detail="Operator authentication required",
        )

    _validate_origin_and_csrf(request, payload)
    return payload


@auth_router.post("/login")
def operator_login(
    body: LoginRequest,
    request: Request,
    response: Response,
):
    """Authenticate operator credentials and issue signed HttpOnly session cookie."""
    ip = _client_ip(request)
    _check_login_rate_limit(ip)

    configured_user = settings.OPS_OPERATOR_USERNAME
    configured_hash = settings.OPS_OPERATOR_PASSWORD_HASH

    if not configured_user or not configured_hash or not settings.OPS_SESSION_SECRET:
        raise HTTPException(
            status_code=503,
            detail="Operator authentication is not configured on the server.",
        )

    user_ok = hmac.compare_digest(body.username.strip(), configured_user)
    pass_ok = verify_operator_password(body.password, configured_hash)

    if not (user_ok and pass_ok):
        _record_login_failure(ip)
        raise HTTPException(
            status_code=401,
            detail="Invalid operator credentials",
        )

    _clear_login_failures(ip)
    token, csrf_token = create_session_token(configured_user)
    max_age = max(60, int(settings.OPS_SESSION_TTL_SECONDS))

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=settings.OPS_COOKIE_SECURE,
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        samesite="lax",
        secure=settings.OPS_COOKIE_SECURE,
        path="/",
    )

    return {
        "authenticated": True,
        "username": configured_user,
        "csrf_token": csrf_token,
    }


@auth_router.post("/logout")
def operator_logout(request: Request, response: Response):
    """Invalidate the current operator session and clear cookies."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(token) if token else None
    if payload:
        _validate_origin_and_csrf(request, payload)
        jti = payload.get("jti")
        exp = payload.get("exp")
        if jti and isinstance(exp, int):
            try:
                database.revoke_session_jti(jti, exp)
            except Exception:
                pass
            with _revoked_lock:
                _revoked_jtis[jti] = exp

    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/")
    return {"authenticated": False}


@auth_router.get("/me")
def operator_me(request: Request):
    """Check whether the caller holds a valid operator session."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(token) if token else None
    if not payload:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
        )
    return {
        "authenticated": True,
        "username": payload.get("sub"),
        "csrf_token": payload.get("csrf"),
    }
