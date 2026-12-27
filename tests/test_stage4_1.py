import logging
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app import database
from app.api import conversations as conversations_api
from app.config import parse_bool_env, parse_cors_origins, settings
from app.main import create_app


def test_eval_endpoints_disabled_returns_404(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", False)
    test_app = create_app()
    client = TestClient(test_app)

    res1 = client.post(
        "/api/eval/conversations",
        json={"awb": "AWB123", "tms_api_key": "judge-key"},
    )
    res2 = client.post(
        "/api/eval/conversations/some-id/messages",
        json={"text": "hello"},
    )

    assert res1.status_code == 404
    assert res2.status_code == 404


def test_eval_endpoints_enabled_preserves_exact_contract(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "eval_enabled.db")
    database.init_db()
    conversations_api.active_services.clear()
    monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", True)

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
            response="How can I help?",
            reason=None,
            date=None,
            slot=None,
        ),
    )
    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: fake_service,
    )

    client = TestClient(create_app())
    create_res = client.post(
        "/api/eval/conversations",
        json={"awb": "AWB-EVAL-1", "tms_api_key": "judge-key"},
    )
    assert create_res.status_code == 200
    create_data = create_res.json()
    assert set(create_data.keys()) == {"conversation_id", "messages"}
    assert isinstance(create_data["messages"][0]["text"], str)

    msg_res = client.post(
        f"/api/eval/conversations/{create_data['conversation_id']}/messages",
        json={"text": "Hello"},
    )
    assert msg_res.status_code == 200
    assert msg_res.json() == {"messages": [{"text": "How can I help?"}]}


def test_default_database_path_and_custom_path_creation(tmp_path, monkeypatch):
    assert database.DEFAULT_DATABASE_PATH == (
        database.PROJECT_ROOT / "data" / "dellivery.db"
    )

    custom_db = tmp_path / "nested" / "subdir" / "custom.db"
    monkeypatch.setattr(database, "DATABASE_PATH", custom_db)
    database.init_db()

    assert custom_db.exists()
    with database.get_connection() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    assert str(mode).lower() == "wal"
    assert timeout == 5000


def test_config_parsing_defaults_and_invalid_values(monkeypatch):
    monkeypatch.delenv("TEST_BOOL_VAR", raising=False)
    assert parse_bool_env("TEST_BOOL_VAR", default=False) is False

    monkeypatch.setenv("TEST_BOOL_VAR", "invalid-bool")
    with pytest.raises(ValueError, match="Invalid boolean"):
        parse_bool_env("TEST_BOOL_VAR", default=False)

    assert parse_cors_origins("") == []
    assert parse_cors_origins("http://localhost:5173, https://app.example.com/") == [
        "http://localhost:5173",
        "https://app.example.com",
    ]
    with pytest.raises(ValueError, match="Wildcard"):
        parse_cors_origins("*")
    with pytest.raises(ValueError, match="Invalid CORS origin"):
        parse_cors_origins("localhost:5173")


def test_cors_allows_explicit_origin_and_blocks_disallowed(monkeypatch):
    monkeypatch.setattr(
        settings,
        "CORS_ALLOWED_ORIGINS",
        ["http://localhost:5173"],
    )
    client = TestClient(create_app())

    allowed = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"

    disallowed = client.options(
        "/health",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert disallowed.headers.get("access-control-allow-origin") is None


def test_tms_client_logs_without_secrets_or_pii(caplog, monkeypatch):
    from app.services.tms_client import TMSClient

    client = TMSClient(base_url="https://example.test", api_key="SUPER-SECRET-KEY-999")
    monkeypatch.setattr("app.services.tms_client.time.sleep", lambda s: None)

    def mock_get(*args, **kwargs):
        return httpx.Response(
            500,
            json={"error": "server error"},
            request=httpx.Request("GET", "https://example.test/v1/ndr"),
        )

    monkeypatch.setattr("app.services.tms_client.httpx.get", mock_get)

    with caplog.at_level(logging.WARNING):
        with pytest.raises(httpx.HTTPStatusError):
            client.get_all_ndrs()

    assert "SUPER-SECRET-KEY-999" not in caplog.text
    assert "HTTP 500" in caplog.text
