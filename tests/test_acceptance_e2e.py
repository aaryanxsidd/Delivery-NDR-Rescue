from datetime import date
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app import database
from app.agents.conversation_agent import ConversationAgent
from app.config import settings
from app.main import app
from tests.conftest import authenticate_client


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "acceptance_e2e.db")
    database.init_db()


@pytest.mark.parametrize(
    "reason_code,lang",
    [
        ("CUSTOMER_NOT_REACHABLE", "en"),
        ("ADDRESS_ISSUE", "hi"),
        ("FUTURE_DELIVERY_REQUESTED", "hinglish"),
        ("COD_NOT_READY", "ta"),
        ("CUSTOMER_REFUSED", "en"),
    ],
)
def test_acceptance_all_five_ndr_reasons_and_four_languages(monkeypatch, reason_code, lang):
    monkeypatch.setattr(settings, "ENABLE_DEMO_CHAT", True)
    client = TestClient(app)
    res = client.post(
        "/api/chat/demo/start",
        json={"reason_code": reason_code, "language": lang, "brand": "Wakefit"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["language"] == lang
    assert body["resolution_status"] == "open"
    assert len(body["messages"]) == 1
    assert len(body["messages"][0]["text"]) > 15


def test_acceptance_address_prepaid_rto_and_ops_console_consistency(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_DEMO_CHAT", True)
    monkeypatch.setattr(ConversationAgent, "today", lambda self: date(2026, 12, 28))

    cust = TestClient(app)
    ops = authenticate_client(TestClient(app))

    # 1a. Address issue: unserviceable pincode is rejected and never resolves
    s1_uns = cust.post(
        "/api/chat/demo/start",
        json={"reason_code": "ADDRESS_ISSUE", "language": "en", "brand": "Wakefit"},
    ).json()
    h1_uns = {"Authorization": f"Bearer {s1_uns['token']}"}
    r_uns = cust.post(
        "/api/chat/messages",
        headers=h1_uns,
        json={"text": "Flat 10, MG Road, Pune, 999999"},
    )
    assert r_uns.status_code == 200
    assert r_uns.json()["resolution_status"] != "resolved"

    # 1b. Address issue: serviceable pincode + YES resolves
    s1 = cust.post(
        "/api/chat/demo/start",
        json={"reason_code": "ADDRESS_ISSUE", "language": "en", "brand": "Wakefit"},
    ).json()
    h1 = {"Authorization": f"Bearer {s1['token']}"}

    r_srv = cust.post(
        "/api/chat/messages",
        headers=h1,
        json={"text": "Flat 10, MG Road, Bengaluru, 560001"},
    )
    assert r_srv.status_code == 200
    assert r_srv.json()["resolution_status"] == "awaiting_action"

    r_conf = cust.post("/api/chat/messages", headers=h1, json={"text": "YES"})
    assert r_conf.status_code == 200
    assert r_conf.json()["resolution_status"] == "resolved"

    # 2. COD_NOT_READY -> prepaid conversion -> resolved
    s2 = cust.post(
        "/api/chat/demo/start",
        json={"reason_code": "COD_NOT_READY", "language": "en", "brand": "Wakefit"},
    ).json()
    h2 = {"Authorization": f"Bearer {s2['token']}"}
    assert cust.post("/api/chat/messages", headers=h2, json={"text": "I want to pay online"}).json()["resolution_status"] == "awaiting_action"
    assert cust.post("/api/chat/messages", headers=h2, json={"text": "YES"}).json()["resolution_status"] == "resolved"

    # 3. CUSTOMER_REFUSED -> RTO -> resolved
    s3 = cust.post(
        "/api/chat/demo/start",
        json={"reason_code": "CUSTOMER_REFUSED", "language": "en", "brand": "Wakefit"},
    ).json()
    h3 = {"Authorization": f"Bearer {s3['token']}"}
    assert cust.post("/api/chat/messages", headers=h3, json={"text": "Cancel this order"}).json()["resolution_status"] == "resolved"

    # 4. Human takeover in Operations Console suppresses AI replies
    s4 = cust.post(
        "/api/chat/demo/start",
        json={"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "brand": "Wakefit"},
    ).json()
    h4 = {"Authorization": f"Bearer {s4['token']}"}
    cid4 = s4["conversation_id"]

    assert ops.post(f"/api/ops/conversations/{cid4}/takeover").status_code == 200
    r_take = cust.post("/api/chat/messages", headers=h4, json={"text": "Deliver tomorrow"})
    assert r_take.status_code == 200
    assert r_take.json()["human_takeover"] is True
    assert r_take.json()["messages"][-1]["sender"] == "customer"

    # 5. Verify Operations Console metrics, analytics, conversations, and brands reflect DB state
    convs = ops.get("/api/ops/conversations").json()
    assert len(convs["conversations"]) == 5

    metrics = ops.get("/api/ops/metrics").json()
    assert metrics["total_conversations"] == 5
    assert metrics["resolved_conversations"] == 3

    analytics = ops.get("/api/ops/analytics").json()
    assert analytics["total_contacted"] == 5
    assert analytics["resolved"] == 3
    assert analytics["human_takeovers"] == 1

    brands = ops.get("/api/ops/brands").json()
    assert any(b["brand_id"] == "no_prepaid_brand" for b in brands["brands"])


def test_acceptance_mandatory_eval_endpoints_contract_and_gating(monkeypatch):
    client = TestClient(app)

    # Disabled -> 404
    monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", False)
    assert client.post("/api/eval/conversations", json={"awb": "A1", "tms_api_key": "k"}).status_code == 404

    # Enabled -> exact judge contract
    monkeypatch.setattr(settings, "ENABLE_EVAL_ENDPOINTS", True)
    mock_tms = MagicMock()
    mock_tms.get_ndr_by_awb.return_value = {
        "ndr_id": "NDR-EVAL-1",
        "awb": "AWB-EVAL-1",
        "reason_code": "COD_NOT_READY",
        "customer": {"preferred_language": "en"},
    }
    mock_tms.get_shipment.return_value = {"awb": "AWB-EVAL-1", "status": "NDR"}
    mock_tms.convert_to_prepaid.side_effect = httpx.TimeoutException("Lost response")
    mock_tms.verify_write_outcome.return_value = True

    from app.api import conversations as conv_api
    from app.services.conversation_service import ConversationService

    monkeypatch.setattr(
        conv_api,
        "create_conversation_service",
        lambda _k: ConversationService(mock_tms),
    )

    c_res = client.post(
        "/api/eval/conversations",
        json={"awb": "AWB-EVAL-1", "tms_api_key": "judge-key"},
    )
    assert c_res.status_code == 200
    cid = c_res.json()["conversation_id"]

    m1 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Switch to prepaid"})
    assert m1.status_code == 200
    assert "messages" in m1.json() and len(m1.json()["messages"]) == 1

    m2 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "YES"})
    assert m2.status_code == 200
    assert len(m2.json()["messages"]) == 1
    assert database.get_conversation(cid)["resolution_status"] == "resolved"

    # STOP returns {"messages": []}
    m_stop = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
    assert m_stop.status_code == 200
    assert m_stop.json() == {"messages": []}
