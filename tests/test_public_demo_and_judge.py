import logging
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app import database
from app.api import conversations as conv_api
from app.config import settings
from app.main import app
from app.services.conversation_service import ConversationService
from tests.conftest import authenticate_client


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "public_demo.db")
    database.init_db()


def test_public_demo_endpoints_are_anonymous_readonly_and_labelled(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_PUBLIC_DEMO", True)
    client = TestClient(app)

    # All read-only demo endpoints succeed without login
    m = client.get("/api/demo/metrics")
    assert m.status_code == 200
    assert m.json()["demo_mode"] is True
    assert "DEMO DATA" in m.json()["label"]

    a = client.get("/api/demo/analytics")
    assert a.status_code == 200
    assert a.json()["demo_mode"] is True

    n = client.get("/api/demo/ndr?brand=Wakefit")
    assert n.status_code == 200
    assert n.json()["demo_mode"] is True
    assert all(r["awb"].startswith("DLV-DEMO-") for r in n.json()["records"])

    s = client.get("/api/demo/shipments/DLV-DEMO-0001")
    assert s.status_code == 200
    assert s.json()["shipment"]["awb"] == "DLV-DEMO-0001"

    convs = client.get("/api/demo/conversations")
    assert convs.status_code == 200
    langs = {c["language"] for c in convs.json()["conversations"]}
    assert {"en", "hi", "hinglish", "ta"}.issubset(langs)

    cdet = client.get("/api/demo/conversations/demo-conv-hinglish-2")
    assert cdet.status_code == 200
    assert len(cdet.json()["messages"]) >= 3

    brands = client.get("/api/demo/brands")
    assert brands.status_code == 200

    # Demo routes reject write methods and real /api/ops/* remains 401 without admin login
    assert client.post("/api/demo/ndr/DLV-DEMO-0001/reattempt", json={}).status_code in (404, 405)
    assert client.post("/api/ops/ndr/DLV-DEMO-0001/reattempt", json={}).status_code == 401
    assert client.post("/api/ops/conversations/demo-conv-en-1/takeover").status_code == 401

    # Disabling ENABLE_PUBLIC_DEMO returns 404
    monkeypatch.setattr(settings, "ENABLE_PUBLIC_DEMO", False)
    assert client.get("/api/demo/metrics").status_code == 404


def test_admin_login_still_works_alongside_public_demo():
    ops_client = authenticate_client(TestClient(app))
    assert ops_client.get("/api/ops/auth/me").status_code == 200
    assert ops_client.get("/api/ops/metrics").status_code == 200


def test_judge_eval_anonymous_access_rate_limit_and_no_secret_leak(monkeypatch, caplog):
    client = TestClient(app)
    secret_judge_key = "judge-secret-tms-key-999"

    # Disabled -> 404
    monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", False)
    assert client.post(
        "/api/eval/conversations",
        json={"awb": "AWB-J1", "tms_api_key": secret_judge_key},
    ).status_code == 404

    # Enabled -> works anonymously without dashboard login
    monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", True)
    mock_tms = MagicMock()
    mock_tms.get_ndr_by_awb.return_value = {"ndr_id": "NDR-J1", "awb": "AWB-J1", "reason_code": "COD_NOT_READY"}
    mock_tms.get_shipment.return_value = {"awb": "AWB-J1", "status": "NDR"}
    monkeypatch.setattr(conv_api, "create_conversation_service", lambda _k: ConversationService(mock_tms))

    with caplog.at_level(logging.DEBUG):
        res_start = client.post(
            "/api/eval/conversations",
            json={"awb": "AWB-J1", "tms_api_key": secret_judge_key},
        )
        assert res_start.status_code == 200
        start_body = res_start.json()
        assert set(start_body.keys()) == {"conversation_id", "messages"}
        assert secret_judge_key not in res_start.text

        cid = start_body["conversation_id"]
        res_msg = client.post(
            f"/api/eval/conversations/{cid}/messages",
            json={"text": "Switch to prepaid"},
        )
        assert res_msg.status_code == 200
        assert set(res_msg.json().keys()) == {"messages"}

    assert secret_judge_key not in caplog.text

    # Rate limit triggers 429 when DB slots reach _EVAL_RATE_MAX
    from app import database
    database.clear_eval_rate_limit_slots_db()
    monkeypatch.setattr(conv_api, "_EVAL_RATE_MAX", 2)
    with conv_api._eval_rate_lock:
        conv_api._eval_rate_buckets.clear()
    assert client.post("/api/eval/conversations", json={"awb": "A1", "tms_api_key": "k"}).status_code == 200
    assert client.post("/api/eval/conversations", json={"awb": "A2", "tms_api_key": "k"}).status_code == 200
    assert client.post("/api/eval/conversations", json={"awb": "A3", "tms_api_key": "k"}).status_code == 429


def test_judge_conversation_continuity_across_serverless_instances(monkeypatch, caplog):
    from app import database
    database.clear_eval_rate_limit_slots_db()
    client = TestClient(app)
    secret_judge_key = "judge-serverless-secret-42"

    monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", True)
    mock_tms = MagicMock()
    mock_tms.get_ndr_by_awb.return_value = {
        "ndr_id": "NDR-CONT-1",
        "awb": "AWB-CONT-1",
        "reason_code": "COD_NOT_READY",
    }
    mock_tms.get_shipment.return_value = {"awb": "AWB-CONT-1", "status": "NDR"}

    captured_keys = []

    def _make_service(api_key: str):
        captured_keys.append(api_key)
        return ConversationService(mock_tms)

    monkeypatch.setattr(conv_api, "create_conversation_service", _make_service)

    with caplog.at_level(logging.DEBUG):
        res_start = client.post(
            "/api/eval/conversations",
            json={"awb": "AWB-CONT-1", "tms_api_key": secret_judge_key},
        )
        assert res_start.status_code == 200
        cid = res_start.json()["conversation_id"]

        # Verify encrypted storage and non-exposure in get_conversation()
        with database.get_connection() as conn:
            row = conn.execute(
                "SELECT tms_api_key_encrypted FROM conversations WHERE conversation_id = ?",
                (cid,),
            ).fetchone()
        assert row is not None
        assert row["tms_api_key_encrypted"].startswith("enc:v1:")
        assert secret_judge_key not in row["tms_api_key_encrypted"]
        conv_dict = database.get_conversation(cid)
        assert "tms_api_key_encrypted" not in conv_dict

        # Simulate cold serverless instance B: clear in-memory services and global TMS_API_KEY
        conv_api.active_services.clear()
        monkeypatch.setattr(settings, "TMS_API_KEY", "")

        res_msg = client.post(
            f"/api/eval/conversations/{cid}/messages",
            json={"text": "Switch to prepaid"},
        )
        assert res_msg.status_code == 200
        assert set(res_msg.json().keys()) == {"messages"}
        assert secret_judge_key not in res_msg.text

    assert captured_keys == [secret_judge_key, secret_judge_key]
    assert secret_judge_key not in caplog.text


def test_eval_rate_limit_persists_in_db_and_ignores_spoofed_xff(monkeypatch):
    from app import database
    database.clear_eval_rate_limit_slots_db()
    client = TestClient(app)

    monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", True)
    monkeypatch.setattr(conv_api, "_EVAL_RATE_MAX", 2)
    mock_tms = MagicMock()
    mock_tms.get_ndr_by_awb.return_value = None
    mock_tms.get_shipment.return_value = {"awb": "AWB-RL", "status": "NDR"}
    monkeypatch.setattr(conv_api, "create_conversation_service", lambda _k: ConversationService(mock_tms))

    for i, xff in enumerate(["1.1.1.1", "2.2.2.2"], start=1):
        with conv_api._eval_rate_lock:
            conv_api._eval_rate_buckets.clear()
        res = client.post(
            "/api/eval/conversations",
            json={"awb": f"AWB-RL-{i}", "tms_api_key": "k"},
            headers={"X-Forwarded-For": xff},
        )
        assert res.status_code == 200

    with conv_api._eval_rate_lock:
        conv_api._eval_rate_buckets.clear()
    res_blocked = client.post(
        "/api/eval/conversations",
        json={"awb": "AWB-RL-3", "tms_api_key": "k"},
        headers={"X-Forwarded-For": "3.3.3.3"},
    )
    assert res_blocked.status_code == 429


def test_eval_rate_limit_db_unavailable_returns_503_in_production_and_falls_back_locally(monkeypatch):
    from app import database
    client = TestClient(app)
    monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", True)
    monkeypatch.setattr(conv_api, "_EVAL_RATE_MAX", 2)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("DB unreachable")

    monkeypatch.setattr(database, "check_and_record_eval_rate_limit", _boom)

    # Production mode -> fail closed with 503, never fall back to process-local memory
    monkeypatch.setattr(settings, "REQUIRE_PRODUCTION_CONFIG", True)
    res_prod = client.post(
        "/api/eval/conversations",
        json={"awb": "AWB-PROD-1", "tms_api_key": "k"},
    )
    assert res_prod.status_code == 503

    # Local development/test mode -> isolated in-memory fallback still enforces 429
    monkeypatch.setattr(settings, "REQUIRE_PRODUCTION_CONFIG", False)
    monkeypatch.delenv("VERCEL", raising=False)
    with conv_api._eval_rate_lock:
        conv_api._eval_rate_buckets.clear()
    mock_tms = MagicMock()
    mock_tms.get_ndr_by_awb.return_value = None
    mock_tms.get_shipment.return_value = {"awb": "AWB-LOC", "status": "NDR"}
    monkeypatch.setattr(conv_api, "create_conversation_service", lambda _k: ConversationService(mock_tms))

    assert client.post("/api/eval/conversations", json={"awb": "AWB-LOC-1", "tms_api_key": "k"}).status_code == 200
    assert client.post("/api/eval/conversations", json={"awb": "AWB-LOC-2", "tms_api_key": "k"}).status_code == 200
    assert client.post("/api/eval/conversations", json={"awb": "AWB-LOC-3", "tms_api_key": "k"}).status_code == 429


def test_stateless_public_demo_chat_completes_without_database_and_rejects_tampering(monkeypatch):
    from app import database
    client = TestClient(app)

    monkeypatch.setattr(settings, "ENABLE_PUBLIC_DEMO", True)
    monkeypatch.setattr(settings, "ENABLE_DEMO_CHAT", False)

    # Simulate database completely unavailable
    def _db_down(*_args, **_kwargs):
        raise database.DatabaseUnavailableError("operational_error_ebusy")

    monkeypatch.setattr(database, "get_connection", _db_down)

    status_res = client.get("/api/demo/chat/status")
    assert status_res.status_code == 200
    assert status_res.json()["demo_enabled"] is True
    assert status_res.json()["ephemeral"] is True

    start_res = client.post(
        "/api/demo/chat/start",
        json={"reason_code": "COD_NOT_READY", "language": "en", "brand": "Wakefit"},
    )
    assert start_res.status_code == 200
    start_body = start_res.json()
    assert start_body["ephemeral"] is True
    assert start_body["awb_masked"] == "****0001"
    state_token = start_body["state_token"]

    # Tampered token rejected with 401
    bad_res = client.post(
        "/api/demo/chat/message",
        json={"state_token": state_token + "tamper", "text": "Switch to prepaid"},
    )
    assert bad_res.status_code == 401

    # Valid multi-turn synthetic conversation completes without DB
    msg1_res = client.post(
        "/api/demo/chat/message",
        json={"state_token": state_token, "text": "Switch to prepaid"},
    )
    assert msg1_res.status_code == 200
    msg1_body = msg1_res.json()
    assert len(msg1_body["messages"]) == 3

    msg2_res = client.post(
        "/api/demo/chat/message",
        json={"state_token": msg1_body["state_token"], "text": "Yes"},
    )
    assert msg2_res.status_code == 200
    msg2_body = msg2_res.json()
    assert msg2_body["action"] == "prepaid"
    assert msg2_body["resolution_status"] == "resolved"
    assert len(msg2_body["messages"]) == 5

    # Real customer chat token validation remains enforced
    assert client.get("/api/chat/session").status_code == 401

    # Disabled public demo -> 404
    monkeypatch.setattr(settings, "ENABLE_PUBLIC_DEMO", False)
    assert client.get("/api/demo/chat/status").status_code == 404
