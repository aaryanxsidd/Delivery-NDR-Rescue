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


def test_vercel_python_dependency_manifest_and_entrypoint():
    import json
    import tomllib
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]

    assert project["requires-python"] == ">=3.12,<3.13"
    deps = project.get("dependencies", [])
    assert deps, "pyproject.toml [project].dependencies must not be empty for Vercel uv builds"

    def _norm(dep: str) -> str:
        return dep.strip().replace('"', "'").replace(" ", "")

    normalized_deps = [_norm(d) for d in deps]
    req_lines = [
        _norm(line)
        for line in (root / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert set(normalized_deps) == set(req_lines)

    joined = "\n".join(normalized_deps)
    for pkg in ("fastapi==", "uvicorn[standard]==", "httpx==", "python-dotenv==", "cryptography==", "pydantic==", "libsql-py=="):
        assert pkg in joined
    assert "libsql-py==1.0.0;python_version<'3.14'" in normalized_deps

    vercel_cfg = json.loads((root / "vercel.json").read_text(encoding="utf-8"))
    rewrites = {(r["source"], r["destination"]) for r in vercel_cfg.get("rewrites", [])}
    assert ("/api/(.*)", "https://dellivery-ndr-rescue-api-3rd0.onrender.com/api/$1") in rewrites
    assert ("/health", "https://dellivery-ndr-rescue-api-3rd0.onrender.com/health") in rewrites

    from api.index import app as vercel_app
    assert vercel_app.title == "Dellivery NDR Rescue"


def test_lifespan_isolates_db_failure_and_reports_health_and_503(tmp_path, monkeypatch):
    import httpx
    from app.main import create_app

    database.reset_db_init_state()
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "isolated_fail.db")

    def _failing_init():
        req = httpx.Request("POST", "https://secret-db.turso.io/v2/pipeline")
        raise httpx.ConnectError("[Errno 16] Device or resource busy", request=req)

    monkeypatch.setattr(database, "_run_init_db", _failing_init)

    test_app = create_app()
    with TestClient(test_app) as client:
        # 1. App starts cleanly; /health and /api/demo/* remain available
        health = client.get("/health")
        assert health.status_code == 200
        h_body = health.json()
        assert h_body == {
            "status": "healthy",
            "database_status": "unavailable",
            "database_error": "connect_error_ebusy",
        }
        assert "secret-db.turso.io" not in health.text

        demo = client.get("/api/demo/metrics")
        assert demo.status_code == 200

        # 2. DB-dependent endpoint returns 503 instead of fabricated success
        monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", True)
        eval_res = client.post(
            "/api/eval/conversations",
            json={"awb": "AWB-DB-DOWN", "tms_api_key": "k"},
        )
        assert eval_res.status_code == 503
        assert eval_res.json()["error_category"] == "connect_error_ebusy"
        assert "secret-db.turso.io" not in eval_res.text

        # 3. Diagnostic endpoint is protected without auth (401)
        assert client.get("/api/ops/diagnostics/db").status_code == 401

        # 4. Authenticated /api/ops/ndr preserves HTTP 503 on DB unavailability (never 502)
        ops_client = authenticate_client(client)
        ndr_res = ops_client.get("/api/ops/ndr")
        assert ndr_res.status_code == 503
        assert ndr_res.json()["error_category"] == "connect_error_ebusy"


def test_concurrent_db_initialization_runs_once_and_recovers_health(tmp_path, monkeypatch):
    import threading
    from app.main import create_app

    database.reset_db_init_state()
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "concurrent.db")

    call_count = 0
    count_lock = threading.Lock()
    orig_run_init = database._run_init_db

    def _counting_init():
        nonlocal call_count
        with count_lock:
            call_count += 1
        return orig_run_init()

    monkeypatch.setattr(database, "_run_init_db", _counting_init)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: database.ensure_db_initialized(), range(6)))

    assert all(results)
    assert call_count == 1

    with TestClient(create_app()) as client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json() == {
            "status": "healthy",
            "database_status": "available",
            "database_error": None,
        }


def test_ops_db_diagnostics_endpoint_sanitizes_secrets(monkeypatch):
    from app import db_driver

    secret_url = "libsql://my-secret-db-org.turso.io"
    secret_token = "super-secret-turso-token-xyz"
    monkeypatch.setattr(settings, "TURSO_DATABASE_URL", secret_url)
    monkeypatch.setattr(settings, "TURSO_AUTH_TOKEN", secret_token)
    monkeypatch.setattr(
        db_driver.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [("family", "type", "proto", "canon", ("1.2.3.4", 443))],
    )

    class _FakeResp:
        status_code = 200

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return _FakeResp()

    monkeypatch.setattr(db_driver.httpx, "Client", _FakeClient)

    client = authenticate_client(TestClient(app))
    res = client.get("/api/ops/diagnostics/db")
    assert res.status_code == 200
    body = res.json()
    assert body["connectivity"]["configured"] is True
    assert body["connectivity"]["dns_ok"] is True
    assert body["connectivity"]["https_ok"] is True
    assert body["connectivity"]["https_status"] == 200
    assert "my-secret-db-org" not in res.text
    assert secret_token not in res.text
