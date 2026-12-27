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

    # Rate limit triggers 429 when bucket reaches _EVAL_RATE_MAX
    monkeypatch.setattr(conv_api, "_EVAL_RATE_MAX", 2)
    with conv_api._eval_rate_lock:
        conv_api._eval_rate_buckets.clear()
    assert client.post("/api/eval/conversations", json={"awb": "A1", "tms_api_key": "k"}).status_code == 200
    assert client.post("/api/eval/conversations", json={"awb": "A2", "tms_api_key": "k"}).status_code == 200
    assert client.post("/api/eval/conversations", json={"awb": "A3", "tms_api_key": "k"}).status_code == 429
