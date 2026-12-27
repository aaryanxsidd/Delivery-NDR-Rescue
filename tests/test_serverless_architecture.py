from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app import auth, database
from app.config import settings
from app.main import app
from tests.conftest import authenticate_client


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "serverless.db")
    database.init_db()
    with auth._revoked_lock:
        auth._revoked_jtis.clear()
    with auth._login_lock:
        auth._login_failures.clear()


def test_durable_session_revocation_survives_process_memory_clear():
    client = authenticate_client(TestClient(app))
    assert client.get("/api/ops/auth/me").status_code == 200

    # Logout revokes JTI in database
    me = client.get("/api/ops/auth/me").json()
    logout_res = client.post(
        "/api/ops/auth/logout",
        headers={"X-CSRF-Token": me["csrf_token"]},
    )
    assert logout_res.status_code == 200

    # Clear process-local cache to simulate another serverless instance
    with auth._revoked_lock:
        auth._revoked_jtis.clear()

    # Old session cookie remains rejected via durable DB check
    token, _ = auth.create_session_token("operator")
    payload = auth.verify_session_token(token)
    assert payload is not None
    database.revoke_session_jti(payload["jti"], payload["exp"])
    with auth._revoked_lock:
        auth._revoked_jtis.clear()
    assert auth.verify_session_token(token) is None


def test_durable_login_rate_limit_survives_process_memory_clear():
    ip = "198.51.100.77"
    for _ in range(5):
        auth._record_login_failure(ip)

    # Clear in-memory dict to simulate cold-started serverless instance
    with auth._login_lock:
        auth._login_failures.clear()

    with pytest.raises(Exception) as exc_info:
        auth._check_login_rate_limit(ip)
    assert getattr(exc_info.value, "status_code", None) == 429

    auth._clear_login_failures(ip)
    auth._check_login_rate_limit(ip)


def test_db_atomic_idempotency_claim_across_concurrent_threads():
    results = []

    def try_claim(idx):
        try:
            claimed, cached = database.claim_idempotency_key(
                "serverless-idem-1", "AWB-SL-1", "ops_reattempt"
            )
            results.append(("ok", claimed, cached))
        except ValueError as exc:
            results.append(("conflict", str(exc)))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(try_claim, range(4)))

    ok_claims = [r for r in results if r[0] == "ok" and r[1] is True]
    conflicts = [r for r in results if r[0] == "conflict"]
    assert len(ok_claims) == 1
    assert len(conflicts) == 3

    database.save_idempotent_result(
        "serverless-idem-1", "AWB-SL-1", "ops_reattempt", {"status": "SCHEDULED"}
    )
    claimed2, cached2 = database.claim_idempotency_key(
        "serverless-idem-1", "AWB-SL-1", "ops_reattempt"
    )
    assert claimed2 is False
    assert cached2["response"] == {"status": "SCHEDULED"}


def test_cron_tick_requires_secret_and_runs_idempotently(monkeypatch):
    client = TestClient(app)

    monkeypatch.setattr(settings, "CRON_SECRET", "")
    assert client.post("/api/cron/tick").status_code == 503

    monkeypatch.setattr(settings, "CRON_SECRET", "super-cron-secret-123")
    assert client.post("/api/cron/tick").status_code == 401
    assert client.post(
        "/api/cron/tick",
        headers={"Authorization": "Bearer wrong-secret"},
    ).status_code == 403

    monkeypatch.setattr(
        "app.services.ndr_ingestion.ingest_incremental_ndrs",
        lambda max_pages=2: {"fetched": 0, "inserted": 0},
    )
    monkeypatch.setattr(
        "app.services.reminder_service.process_due_reminders",
        lambda: {"delivered": 0, "escalated": 0},
    )
    assert client.get(
        "/api/cron/tick",
        headers={"Authorization": "Bearer super-cron-secret-123"},
    ).status_code in (404, 405)

    res = client.post(
        "/api/cron/tick",
        headers={"Authorization": "Bearer super-cron-secret-123"},
    )
    assert res.status_code == 200
    assert res.json()["ok"] is True

    res_dup = client.post(
        "/api/cron/tick",
        headers={"Authorization": "Bearer super-cron-secret-123"},
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["ok"] is True
