from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app import database
from app.api import conversations as conversations_api
from app.main import create_app
from app.models.agent_decision import ActionType
from app.services import ndr_ingestion
from app.services.conversation_service import ConversationService
from app.services.tms_client import TMSClient


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "stage5_1.db")
    database.init_db()
    conversations_api.active_services.clear()


# TASK 1: Prepaid verification tests
def test_prepaid_state_classification_and_verification():
    tms = TMSClient(base_url="https://example.test", api_key="test-key")

    # PREPAID_PENDING with payment_link -> pending_payment (verified True)
    tms.get_shipment = MagicMock(return_value={
        "awb": "AWB1",
        "payment_mode": "PREPAID_PENDING",
        "payment_link": "https://pay.example.test/abc",
    })
    assert tms.classify_prepaid_state(tms.get_shipment("AWB1")) == "pending_payment"
    assert tms.verify_write_outcome("AWB1", "prepaid", {}) is True

    # PREPAID -> paid (verified True)
    tms.get_shipment = MagicMock(return_value={
        "awb": "AWB1",
        "payment_mode": "PREPAID",
    })
    assert tms.classify_prepaid_state(tms.get_shipment("AWB1")) == "paid"
    assert tms.verify_write_outcome("AWB1", "prepaid", {}) is True

    # PREPAID_PENDING missing payment_link -> unverified (False)
    tms.get_shipment = MagicMock(return_value={
        "awb": "AWB1",
        "payment_mode": "PREPAID_PENDING",
        "payment_link": "",
    })
    assert tms.classify_prepaid_state(tms.get_shipment("AWB1")) == "unverified"
    assert tms.verify_write_outcome("AWB1", "prepaid", {}) is False

    # Missing payment_mode -> unverified (False)
    tms.get_shipment = MagicMock(return_value={
        "awb": "AWB1",
        "payment_link": "https://pay.example.test/abc",
    })
    assert tms.classify_prepaid_state(tms.get_shipment("AWB1")) == "unverified"
    assert tms.verify_write_outcome("AWB1", "prepaid", {}) is False

    # Failed get_shipment -> False
    tms.get_shipment = MagicMock(side_effect=RuntimeError("TMS down"))
    assert tms.verify_write_outcome("AWB1", "prepaid", {}) is False


# TASK 2: Reattempt verification with next_attempt
def test_reattempt_verification_next_attempt_semantics():
    tms = TMSClient(base_url="https://example.test", api_key="test-key")
    expected = {"date": "2026-12-29", "slot": "morning", "after": "2026-12-27T12:00:00Z"}

    # Correct next_attempt date + slot -> True
    tms.get_shipment = MagicMock(return_value={
        "status": "NDR",
        "next_attempt": {"date": "2026-12-29", "slot": "morning"},
        "timeline": [],
    })
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is True

    # Incorrect date -> False
    tms.get_shipment = MagicMock(return_value={
        "status": "NDR",
        "next_attempt": {"date": "2026-12-30", "slot": "morning"},
        "timeline": [],
    })
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False

    # Incorrect slot -> False
    tms.get_shipment = MagicMock(return_value={
        "status": "NDR",
        "next_attempt": {"date": "2026-12-29", "slot": "evening"},
        "timeline": [],
    })
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False

    # Missing / non-dict next_attempt and no valid timeline -> False
    tms.get_shipment = MagicMock(return_value={
        "status": "NDR",
        "next_attempt": None,
        "timeline": [{"event": "REATTEMPT_SCHEDULED", "detail": "2026-12-29 morning", "at": "bad-ts"}],
    })
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False


# TASK 3: Initial NDR context retrieval
def test_create_conversation_uses_local_ndr_then_tms_ndr_fallback(monkeypatch):
    client = TestClient(create_app())

    # 1. NDR found locally -> no extra get_ndr_by_awb call needed
    database.upsert_ndr_records([{
        "ndr_id": "NDR-LOC-1",
        "awb": "AWBLOCAL",
        "reason_code": "COD_NOT_READY",
        "attempted_at": "2026-12-27T10:00:00Z",
        "customer": {"preferred_language": "hi"},
    }])

    mock_tms_local = MagicMock()
    mock_tms_local.get_shipment.return_value = {"awb": "AWBLOCAL", "status": "NDR"}
    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: ConversationService(mock_tms_local),
    )

    res1 = client.post(
        "/api/eval/conversations",
        json={"awb": "AWBLOCAL", "tms_api_key": "judge-key"},
    )
    assert res1.status_code == 200
    assert "COD" in res1.json()["messages"][0]["text"]
    mock_tms_local.get_ndr_by_awb.assert_not_called()

    # 2. NDR not found locally -> fetches GET /v1/ndr?awb=...
    mock_tms_remote = MagicMock()
    mock_tms_remote.get_ndr_by_awb.return_value = {
        "ndr_id": "NDR-REM-1",
        "awb": "AWBREMOTE",
        "reason_code": "ADDRESS_ISSUE",
        "attempted_at": "2026-12-27T10:00:00Z",
        "customer": {"preferred_language": "ta"},
    }
    mock_tms_remote.get_shipment.return_value = {"awb": "AWBREMOTE", "status": "NDR"}
    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: ConversationService(mock_tms_remote),
    )

    res2 = client.post(
        "/api/eval/conversations",
        json={"awb": "AWBREMOTE", "tms_api_key": "judge-key"},
    )
    assert res2.status_code == 200
    assert "முகவரி" in res2.json()["messages"][0]["text"]
    mock_tms_remote.get_ndr_by_awb.assert_called_once_with("AWBREMOTE")

    # 3. Unknown reason_code & missing preferred_language -> safe DEFAULT/en fallback
    mock_tms_unknown = MagicMock()
    mock_tms_unknown.get_ndr_by_awb.return_value = {
        "ndr_id": "NDR-UNK-1",
        "awb": "AWBUNK",
        "reason_code": "SOME_NEW_CODE",
        "attempted_at": "2026-12-27T10:00:00Z",
        "customer": {"preferred_language": None},
    }
    mock_tms_unknown.get_shipment.return_value = {"awb": "AWBUNK", "status": "NDR"}
    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: ConversationService(mock_tms_unknown),
    )
    res3 = client.post(
        "/api/eval/conversations",
        json={"awb": "AWBUNK", "tms_api_key": "judge-key"},
    )
    assert res3.status_code == 200
    assert "delivery assistant" in res3.json()["messages"][0]["text"]


# TASK 4: Pincode validation with live response shape (pincode, serviceable, valid; no city)
def test_pincode_validation_with_live_response_shape():
    mock_tms = MagicMock()
    mock_tms.check_pincode_serviceability.return_value = {
        "pincode": "560038",
        "serviceable": True,
        "valid": True,
    }
    svc = ConversationService(mock_tms)
    svc.process_message("AWBPIN1", "My address is wrong")
    check = svc.process_message(
        "AWBPIN1",
        "Flat 10, Indiranagar, Bangalore, near Metro, 560038",
    )
    assert check.action == ActionType.REDIRECT
    assert svc.agent.state == "confirm_address"
    assert svc.agent.address["city"] == "Bengaluru"

    # valid=False must reject even if serviceable were True
    mock_tms.check_pincode_serviceability.return_value = {
        "pincode": "000000",
        "serviceable": True,
        "valid": False,
    }
    svc2 = ConversationService(mock_tms)
    svc2.process_message("AWBPIN2", "My address is wrong")
    bad = svc2.process_message("AWBPIN2", "Flat 10, 123456")
    assert svc2.agent.state == "idle"
    assert bad.reason == "Pincode is not serviceable"


# TASK 5: Incremental ingestion with ignored updated_since & mixed ordering
def test_incremental_ingestion_handles_ignored_updated_since_and_mixed_order():
    database.set_ingestion_state("ndr_last_attempted_at", "2026-12-27T10:00:00Z")

    tms = TMSClient(base_url="https://example.test", api_key="test-key")
    # Simulate live sandbox ignoring updated_since and returning mixed-order pages
    tms.get_ndrs_page = MagicMock(side_effect=[
        {
            "data": [
                {"ndr_id": "OLD1", "awb": "A1", "attempted_at": "2026-12-26T08:00:00Z"},
                {"ndr_id": "NEW1", "awb": "A2", "attempted_at": "2026-12-27T11:00:00Z"},
            ],
            "next_page": 2,
        },
        {
            "data": [
                {"ndr_id": "NEW2", "awb": "A3", "attempted_at": "2026-12-27T10:30:00Z"},
                {"ndr_id": "OLD2", "awb": "A4", "attempted_at": "2026-12-25T09:00:00Z"},
            ],
            "next_page": None,
        },
    ])

    stats = ndr_ingestion.ingest_incremental_ndrs(client=tms, max_pages=5, reserve_slots=0)
    assert stats["inserted"] == 2
    assert stats["pages_fetched"] == 2
    assert database.get_ingestion_state("ndr_last_attempted_at") == "2026-12-27T11:00:00Z"

    records, total = database.list_ingested_ndrs()
    assert total == 2
    assert {r["ndr_id"] for r in records} == {"NEW1", "NEW2"}
