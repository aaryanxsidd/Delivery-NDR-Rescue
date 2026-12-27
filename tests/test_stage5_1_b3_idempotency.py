import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app import database
from app.api import operations as ops_api
from app.main import create_app
from app.models.agent_decision import ActionType
from app.services.conversation_service import ConversationService
from tests.conftest import authenticate_client


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "b3_idem.db")
    database.init_db()


def test_concurrent_ops_requests_with_same_key_serialize_and_call_tms_once(monkeypatch):
    app = create_app()
    c1 = authenticate_client(TestClient(app))
    c2 = authenticate_client(TestClient(app))

    call_count = 0
    call_lock = threading.Lock()
    entered = threading.Event()

    mock_tms = MagicMock()

    def slow_prepaid(awb, idempotency_key):
        nonlocal call_count
        with call_lock:
            call_count += 1
        entered.set()
        time.sleep(0.15)
        return {"awb": awb, "payment_mode": "PREPAID_PENDING"}

    mock_tms.convert_to_prepaid.side_effect = slow_prepaid
    monkeypatch.setattr(ops_api, "TMSClient", lambda: mock_tms)

    payload = {"idempotency_key": "concurrent-key-001"}

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(lambda: c1.post("/api/ops/ndr/AWBCONC1/prepaid", json=payload))
        assert entered.wait(timeout=2.0)
        f2 = pool.submit(lambda: c2.post("/api/ops/ndr/AWBCONC1/prepaid", json=payload))
        r1 = f1.result(timeout=5.0)
        r2 = f2.result(timeout=5.0)

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert call_count == 1
    assert any(r.json().get("deduplicated") is True for r in (r1, r2))
    # Ref-counted lock must be cleaned up after completion (no unbounded growth).
    assert "concurrent-key-001" not in ops_api._idempotency_locks


def test_ops_idempotency_replay_and_409_conflict_across_all_five_operations(monkeypatch):
    client = authenticate_client(TestClient(create_app()))
    mock_tms = MagicMock()
    mock_tms.reattempt_shipment.return_value = {"status": "REATTEMPT_SCHEDULED"}
    mock_tms.update_address.return_value = {"status": "NDR"}
    mock_tms.convert_to_prepaid.return_value = {"payment_mode": "PREPAID_PENDING"}
    mock_tms.mark_rto.return_value = {"status": "RTO_CONFIRMED"}
    mock_tms.opt_out_customer.return_value = {"opted_out": True}
    monkeypatch.setattr(ops_api, "TMSClient", lambda: mock_tms)

    ops_cases = [
        (
            "/api/ops/ndr/AWBOP1/reattempt",
            {"date": "2026-12-28", "slot": "morning", "note": "Retry", "idempotency_key": "k-all-reattempt"},
            "reattempt_shipment",
            "/api/ops/ndr/AWBOP1/prepaid",
            {"idempotency_key": "k-all-reattempt"},
        ),
        (
            "/api/ops/ndr/AWBOP2/address",
            {"line1": "Unit 10, Test", "landmark": "Park", "city": "Pune", "pincode": "411001", "idempotency_key": "k-all-address"},
            "update_address",
            "/api/ops/ndr/AWBOP2/rto",
            {"reason": "Refused", "idempotency_key": "k-all-address"},
        ),
        (
            "/api/ops/ndr/AWBOP3/prepaid",
            {"idempotency_key": "k-all-prepaid"},
            "convert_to_prepaid",
            "/api/ops/ndr/AWBOP3/opt-out",
            {"idempotency_key": "k-all-prepaid"},
        ),
        (
            "/api/ops/ndr/AWBOP4/rto",
            {"reason": "Refused", "idempotency_key": "k-all-rto"},
            "mark_rto",
            "/api/ops/ndr/AWBOP4/prepaid",
            {"idempotency_key": "k-all-rto"},
        ),
        (
            "/api/ops/ndr/AWBOP5/opt-out",
            {"idempotency_key": "k-all-optout"},
            "opt_out_customer",
            "/api/ops/ndr/AWBOP5/rto",
            {"reason": "Refused", "idempotency_key": "k-all-optout"},
        ),
    ]

    for url, payload, method_name, conflict_url, conflict_payload in ops_cases:
        r1 = client.post(url, json=payload)
        r2 = client.post(url, json=payload)
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r2.json().get("deduplicated") is True
        assert getattr(mock_tms, method_name).call_count == 1

        # Reusing key on a different operation -> 409
        r_op_conflict = client.post(conflict_url, json=conflict_payload)
        assert r_op_conflict.status_code == 409

        # Reusing key on a different AWB -> 409
        diff_awb_url = url.replace("AWBOP", "AWBOTHER")
        r_awb_conflict = client.post(diff_awb_url, json=payload)
        assert r_awb_conflict.status_code == 409


def test_conversation_service_opt_out_post_failure_verification():
    database.create_conversation("cid-opt-1", "AWBOPT1")

    # 1. Ambiguous failure + verify_write_outcome True -> succeeds without duplicate write
    mock_ok = MagicMock()
    mock_ok.opt_out_customer.side_effect = httpx.TimeoutException("Lost response")
    mock_ok.verify_write_outcome.return_value = True
    svc_ok = ConversationService(mock_ok, conversation_id="cid-opt-1")
    d_ok = svc_ok.process_message("AWBOPT1", "STOP")
    assert d_ok.action == ActionType.OPT_OUT
    assert svc_ok.last_tms_write_failed is False
    mock_ok.opt_out_customer.assert_called_once()
    mock_ok.verify_write_outcome.assert_called_once_with("AWBOPT1", "opt_out", {})

    # 2. Ambiguous failure + verify_write_outcome False -> fails safely
    database.create_conversation("cid-opt-2", "AWBOPT2")
    mock_fail = MagicMock()
    mock_fail.opt_out_customer.side_effect = httpx.TimeoutException("Lost response")
    mock_fail.verify_write_outcome.return_value = False
    svc_fail = ConversationService(mock_fail, conversation_id="cid-opt-2")
    d_fail = svc_fail.process_message("AWBOPT2", "STOP")
    assert d_fail.action == ActionType.OPT_OUT
    assert svc_fail.last_tms_write_failed is True
    assert "couldn't complete" in d_fail.response.lower()

    # 3. Ambiguous failure + verify_write_outcome returns False when GET fails
    # (In real TMSClient, verify_write_outcome catches get_shipment exceptions and returns False)
    database.create_conversation("cid-opt-3", "AWBOPT3")
    from app.services.tms_client import TMSClient
    tms_real = TMSClient(base_url="https://example.test", api_key="test-key")
    tms_real.opt_out_customer = MagicMock(side_effect=httpx.TimeoutException("Lost response"))
    tms_real.get_shipment = MagicMock(side_effect=httpx.ConnectError("GET failed"))
    svc_err = ConversationService(tms_real, conversation_id="cid-opt-3")
    d_err = svc_err.process_message("AWBOPT3", "STOP")
    assert d_err.action == ActionType.OPT_OUT
    assert svc_err.last_tms_write_failed is True
    assert "couldn't complete" in d_err.response.lower()


def test_send_message_opt_out_api_resolution_status_for_verified_failed_and_get_error(monkeypatch):
    from app.api import conversations as conversations_api
    from app.services.tms_client import TMSClient

    client = TestClient(create_app())

    # Case 1: Verified opt-out after ambiguous POST failure -> resolved + {"messages": []}
    tms_ok = TMSClient(base_url="https://example.test", api_key="test-key")
    tms_ok.get_shipment = MagicMock(return_value={"awb": "AWB-OPT-OK", "status": "NDR", "opted_out": True})
    tms_ok.get_ndr_by_awb = MagicMock(return_value=None)
    tms_ok.opt_out_customer = MagicMock(side_effect=httpx.TimeoutException("Lost"))

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: ConversationService(tms_ok),
    )
    cid1 = client.post(
        "/api/eval/conversations",
        json={"awb": "AWB-OPT-OK", "tms_api_key": "k"},
    ).json()["conversation_id"]
    res1 = client.post(f"/api/eval/conversations/{cid1}/messages", json={"text": "STOP"})
    assert res1.status_code == 200
    assert res1.json() == {"messages": []}
    assert database.get_conversation(cid1)["resolution_status"] == "resolved"
    assert database.is_opted_out("AWB-OPT-OK") is True
    tms_ok.opt_out_customer.assert_called_once()
    # Local suppression active for future messages
    assert client.post(f"/api/eval/conversations/{cid1}/messages", json={"text": "hi"}).json() == {"messages": []}

    # Case 2: Failed opt-out verification (opted_out=False) -> awaiting_action + local suppression
    tms_fail = TMSClient(base_url="https://example.test", api_key="test-key")
    tms_fail.get_shipment = MagicMock(return_value={"awb": "AWB-OPT-FAIL", "status": "NDR", "opted_out": False})
    tms_fail.get_ndr_by_awb = MagicMock(return_value=None)
    tms_fail.opt_out_customer = MagicMock(side_effect=httpx.TimeoutException("Lost"))

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: ConversationService(tms_fail),
    )
    cid2 = client.post(
        "/api/eval/conversations",
        json={"awb": "AWB-OPT-FAIL", "tms_api_key": "k"},
    ).json()["conversation_id"]
    res2 = client.post(f"/api/eval/conversations/{cid2}/messages", json={"text": "STOP"})
    assert res2.status_code == 200
    assert res2.json() == {"messages": []}
    assert database.get_conversation(cid2)["resolution_status"] == "awaiting_action"
    assert database.is_opted_out("AWB-OPT-FAIL") is True
    tms_fail.opt_out_customer.assert_called_once()
    assert client.post(f"/api/eval/conversations/{cid2}/messages", json={"text": "hi"}).json() == {"messages": []}

    # Case 3: GET verification exception -> awaiting_action + local suppression
    tms_err = TMSClient(base_url="https://example.test", api_key="test-key")
    tms_err.get_shipment = MagicMock(side_effect=httpx.ConnectError("GET failed"))
    tms_err.get_ndr_by_awb = MagicMock(return_value=None)
    tms_err.opt_out_customer = MagicMock(side_effect=httpx.TimeoutException("Lost"))

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: ConversationService(tms_err),
    )
    cid3 = client.post(
        "/api/eval/conversations",
        json={"awb": "AWB-OPT-ERR", "tms_api_key": "k"},
    ).json()["conversation_id"]
    res3 = client.post(f"/api/eval/conversations/{cid3}/messages", json={"text": "STOP"})
    assert res3.status_code == 200
    assert res3.json() == {"messages": []}
    assert database.get_conversation(cid3)["resolution_status"] == "awaiting_action"
    assert database.is_opted_out("AWB-OPT-ERR") is True
    tms_err.opt_out_customer.assert_called_once()
    assert client.post(f"/api/eval/conversations/{cid3}/messages", json={"text": "hi"}).json() == {"messages": []}
