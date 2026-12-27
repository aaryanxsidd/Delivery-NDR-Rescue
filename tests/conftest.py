import pytest

from app import auth
from app.config import settings
from app.services.tms_client import _SHARED_RATE_LIMITER


TEST_OPERATOR_USERNAME = "test-operator"
TEST_OPERATOR_PASSWORD = "test-operator-password-123"
TEST_OPERATOR_HASH = auth.hash_operator_password(TEST_OPERATOR_PASSWORD)
TEST_SESSION_SECRET = "test-session-secret-at-least-32-chars"


@pytest.fixture(autouse=True)
def configure_test_environment(monkeypatch):
    """Configure test-only settings and isolate auth rate-limit/revocation state."""
    monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", True)
    monkeypatch.setattr(settings, "OPS_OPERATOR_USERNAME", TEST_OPERATOR_USERNAME)
    monkeypatch.setattr(settings, "OPS_OPERATOR_PASSWORD_HASH", TEST_OPERATOR_HASH)
    monkeypatch.setattr(settings, "OPS_SESSION_SECRET", TEST_SESSION_SECRET)
    monkeypatch.setattr(settings, "OPS_COOKIE_SECURE", False)
    auth._login_failures.clear()
    auth._revoked_jtis.clear()
    with _SHARED_RATE_LIMITER.lock:
        _SHARED_RATE_LIMITER.request_times.clear()
    from app.api import conversations as conv_api
    with conv_api._eval_rate_lock:
        conv_api._eval_rate_buckets.clear()
    try:
        from app import database
        database.clear_tms_rate_limit_slots_db()
        database.clear_eval_rate_limit_slots_db()
    except Exception:
        pass


def authenticate_client(client):
    """Log in a TestClient via /api/ops/auth/login and attach X-CSRF-Token header."""
    res = client.post(
        "/api/ops/auth/login",
        json={
            "username": TEST_OPERATOR_USERNAME,
            "password": TEST_OPERATOR_PASSWORD,
        },
    )
    assert res.status_code == 200
    csrf = res.json()["csrf_token"]
    client.headers.update({auth.CSRF_HEADER_NAME: csrf})
    return client
