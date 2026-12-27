import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app import auth, database
from app.api import conversations as conversations_api
from app.api import operations as ops_api
from app.config import settings
from app.main import create_app
from tests.conftest import (
    TEST_OPERATOR_PASSWORD,
    TEST_OPERATOR_USERNAME,
    authenticate_client,
)


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "phase4_sec.db")
    database.init_db()
    conversations_api.active_services.clear()


def test_every_protected_ops_endpoint_rejects_unauthenticated_with_401():
    client = TestClient(create_app())

    protected_calls = [
        ("GET", "/api/ops/conversations"),
        ("GET", "/api/ops/conversations/cid-1"),
        ("GET", "/api/ops/metrics"),
        ("GET", "/api/ops/analytics"),
        ("POST", "/api/ops/conversations/cid-1/takeover"),
        ("POST", "/api/ops/conversations/cid-1/release"),
        ("POST", "/api/ops/conversations/cid-1/messages"),
        ("PATCH", "/api/ops/conversations/cid-1/status"),
        ("GET", "/api/ops/shipments/AWB1"),
        ("GET", "/api/ops/shipments/AWB1/timeline"),
        ("POST", "/api/ops/ndr/ingest"),
        ("POST", "/api/ops/reminders/process"),
        ("GET", "/api/ops/reminders/cid-1"),
        ("GET", "/api/ops/ndr"),
        ("POST", "/api/ops/ndr/AWB1/reattempt"),
        ("POST", "/api/ops/ndr/AWB1/address"),
        ("POST", "/api/ops/ndr/AWB1/prepaid"),
        ("POST", "/api/ops/ndr/AWB1/rto"),
        ("POST", "/api/ops/ndr/AWB1/opt-out"),
    ]

    for method, path in protected_calls:
        res = client.request(method, path)
        assert res.status_code == 401, f"{method} {path} returned {res.status_code}"


def test_auth_routes_accessible_without_session_and_login_logout_me_flow():
    client = TestClient(create_app())

    # /me returns 401 when unauthenticated, not 500
    assert client.get("/api/ops/auth/me").status_code == 401

    # Invalid credentials fail safely
    bad_login = client.post(
        "/api/ops/auth/login",
        json={"username": TEST_OPERATOR_USERNAME, "password": "wrong-password"},
    )
    assert bad_login.status_code == 401
    assert auth.SESSION_COOKIE_NAME not in bad_login.cookies

    # Valid login sets HttpOnly cookie and grants access
    ok_login = client.post(
        "/api/ops/auth/login",
        json={
            "username": TEST_OPERATOR_USERNAME,
            "password": TEST_OPERATOR_PASSWORD,
        },
    )
    assert ok_login.status_code == 200
    assert ok_login.json()["authenticated"] is True
    assert ok_login.json()["username"] == TEST_OPERATOR_USERNAME
    csrf = ok_login.json()["csrf_token"]

    set_cookie_headers = ok_login.headers.get_list("set-cookie")
    session_cookie_header = next(
        h for h in set_cookie_headers if h.startswith(f"{auth.SESSION_COOKIE_NAME}=")
    )
    assert "HttpOnly" in session_cookie_header
    assert "SameSite=lax" in session_cookie_header or "samesite=lax" in session_cookie_header.lower()

    assert client.get("/api/ops/auth/me").status_code == 200
    assert client.get("/api/ops/metrics").status_code == 200

    # Logout invalidates session even if old cookie is replayed
    saved_cookie = client.cookies.get(auth.SESSION_COOKIE_NAME)
    logout_res = client.post(
        "/api/ops/auth/logout",
        headers={auth.CSRF_HEADER_NAME: csrf},
    )
    assert logout_res.status_code == 200
    assert client.get("/api/ops/metrics").status_code == 401

    # Replaying the logged-out cookie must still be rejected
    replay_client = TestClient(create_app())
    replay_client.cookies.set(auth.SESSION_COOKIE_NAME, saved_cookie)
    assert replay_client.get("/api/ops/metrics").status_code == 401


def test_expired_and_tampered_sessions_are_rejected(monkeypatch):
    client = TestClient(create_app())
    token, _ = auth.create_session_token(TEST_OPERATOR_USERNAME)

    # Tampered signature -> 401
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    client.cookies.set(auth.SESSION_COOKIE_NAME, tampered)
    assert client.get("/api/ops/metrics").status_code == 401

    # Expired token -> 401
    future_time = int(time.time()) + 999999
    monkeypatch.setattr(auth.time, "time", lambda: future_time)
    client.cookies.set(auth.SESSION_COOKIE_NAME, token)
    assert client.get("/api/ops/metrics").status_code == 401


def test_login_rate_limiting_blocks_after_repeated_failures():
    client = TestClient(create_app())
    for _ in range(5):
        res = client.post(
            "/api/ops/auth/login",
            json={"username": TEST_OPERATOR_USERNAME, "password": "bad"},
        )
        assert res.status_code == 401

    blocked = client.post(
        "/api/ops/auth/login",
        json={"username": TEST_OPERATOR_USERNAME, "password": TEST_OPERATOR_PASSWORD},
    )
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers


def test_csrf_and_origin_protection_blocks_unauthorized_state_changes():
    client = authenticate_client(TestClient(create_app()))
    database.create_conversation("cid-csrf", "AWBCSRF")

    # Missing CSRF header -> 403
    no_csrf_client = TestClient(create_app())
    no_csrf_client.cookies.set(
        auth.SESSION_COOKIE_NAME,
        client.cookies.get(auth.SESSION_COOKIE_NAME),
    )
    res_no_csrf = no_csrf_client.post("/api/ops/conversations/cid-csrf/takeover")
    assert res_no_csrf.status_code == 403

    # Disallowed Origin header -> 403
    res_bad_origin = client.post(
        "/api/ops/conversations/cid-csrf/takeover",
        headers={"Origin": "https://evil.example.com"},
    )
    assert res_bad_origin.status_code == 403

    # Valid CSRF + same-origin -> 200
    res_ok = client.post("/api/ops/conversations/cid-csrf/takeover")
    assert res_ok.status_code == 200


def test_missing_server_auth_secrets_fails_safely(monkeypatch):
    monkeypatch.setattr(settings, "OPS_SESSION_SECRET", "")
    client = TestClient(create_app())

    login_res = client.post(
        "/api/ops/auth/login",
        json={"username": TEST_OPERATOR_USERNAME, "password": TEST_OPERATOR_PASSWORD},
    )
    assert login_res.status_code == 503
    assert client.get("/api/ops/metrics").status_code == 401


def test_eval_endpoints_remain_unauthenticated_when_enabled():
    client = TestClient(create_app())
    fake_service = SimpleNamespace(
        agent=SimpleNamespace(
            state="idle",
            language="en",
            reattempt_date=None,
            reattempt_slot=None,
            address={"line1": None, "landmark": None, "city": None, "pincode": None},
        ),
        pending_reattempt=None,
        process_message=lambda awb, message: SimpleNamespace(
            action=conversations_api.ActionType.REDIRECT,
            response="Hello",
            reason=None,
            date=None,
            slot=None,
        ),
    )
    orig = conversations_api.create_conversation_service
    conversations_api.create_conversation_service = lambda api_key: fake_service
    try:
        res = client.post(
            "/api/eval/conversations",
            json={"awb": "AWB-JUDGE", "tms_api_key": "judge-key"},
        )
        assert res.status_code == 200
        cid = res.json()["conversation_id"]
        msg = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Hi"})
        assert msg.status_code == 200
    finally:
        conversations_api.create_conversation_service = orig


def test_shipment_phone_and_email_masked_and_conversation_address_protected(monkeypatch):
    unauth_client = TestClient(create_app())
    database.create_conversation("cid-pii", "AWBPII")
    database.update_agent_state(
        "cid-pii",
        "confirm_address",
        {"line1": "Secret Flat 99", "landmark": "Temple", "city": "Pune", "pincode": "411001"},
    )

    # Unauthenticated cannot read decrypted conversation address
    assert unauth_client.get("/api/ops/conversations/cid-pii").status_code == 401

    auth_client = authenticate_client(TestClient(create_app()))
    convo_res = auth_client.get("/api/ops/conversations/cid-pii")
    assert convo_res.status_code == 200
    assert convo_res.json()["conversation"]["agent_address"]["city"] == "Pune"

    mock_tms = MagicMock()
    mock_tms.get_shipment.return_value = {
        "awb": "AWBPII",
        "status": "ndr",
        "payment_mode": "COD",
        "customer": {
            "name": "Asha",
            "phone": "+91 9876543210",
            "email": "asha.sharma@example.com",
        },
        "address": {"line1": "House 1", "city": "Pune", "pincode": "411001"},
        "timeline": [{"event": "ndr_logged", "detail": "Door closed", "at": "2026-12-27T10:00:00Z"}],
    }
    monkeypatch.setattr(ops_api, "TMSClient", lambda: mock_tms)

    ship_res = auth_client.get("/api/ops/shipments/AWBPII")
    assert ship_res.status_code == 200
    shipment = ship_res.json()["shipment"]
    assert shipment["customer"]["phone"].endswith("3210")
    assert "987654" not in shipment["customer"]["phone"]
    assert shipment["customer"]["email"] == "a***@example.com"
    assert shipment["address"]["city"] == "Pune"
    assert shipment["address"]["pincode"] == "411001"
    assert len(shipment["timeline"]) == 1
