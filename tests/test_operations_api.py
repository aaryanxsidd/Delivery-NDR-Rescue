from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app import database
from app.api import operations as ops_api
from app.main import app
from tests.conftest import authenticate_client


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "ops_api.db")
    database.init_db()


@pytest.fixture
def client():
    return authenticate_client(TestClient(app))


def test_ops_conversations_list_filter_search_and_detail(client):
    database.create_conversation("cid-1", "AWB1001")
    database.create_conversation("cid-2", "AWB2002")
    database.update_resolution_status("cid-1", "resolved")
    database.save_message("cid-1", "customer", "Hello")

    res_all = client.get("/api/ops/conversations")
    assert res_all.status_code == 200
    assert res_all.json()["count"] == 2

    res_filtered = client.get("/api/ops/conversations?status=resolved&search=AWB1001")
    assert res_filtered.status_code == 200
    assert res_filtered.json()["count"] == 1
    assert res_filtered.json()["conversations"][0]["conversation_id"] == "cid-1"

    res_bad = client.get("/api/ops/conversations?status=invalid")
    assert res_bad.status_code == 400

    detail = client.get("/api/ops/conversations/cid-1")
    assert detail.status_code == 200
    assert len(detail.json()["messages"]) == 1

    assert client.get("/api/ops/conversations/missing").status_code == 404


def test_ops_takeover_operator_message_and_status_update(client):
    database.create_conversation("cid-op", "AWBOP1")

    # Cannot send operator message before takeover -> 409
    pre_msg = client.post(
        "/api/ops/conversations/cid-op/messages",
        json={"text": "Hi from ops"},
    )
    assert pre_msg.status_code == 409

    assert client.post("/api/ops/conversations/cid-op/takeover").status_code == 200
    ok_msg = client.post(
        "/api/ops/conversations/cid-op/messages",
        json={"text": "Hi from ops"},
    )
    assert ok_msg.status_code == 200
    assert ok_msg.json()["sender"] == "operator"

    assert client.post("/api/ops/conversations/cid-op/release").status_code == 200

    status_res = client.patch(
        "/api/ops/conversations/cid-op/status",
        json={"status": "resolved"},
    )
    assert status_res.status_code == 200
    assert status_res.json()["resolution_status"] == "resolved"

    bad_status = client.patch(
        "/api/ops/conversations/cid-op/status",
        json={"status": "unknown"},
    )
    assert bad_status.status_code == 400


def test_ops_metrics_and_analytics_compute_real_sqlite_values(client):
    database.create_conversation("cid-a1", "AWBA1")
    database.create_conversation("cid-a2", "AWBA2")
    database.update_resolution_status("cid-a1", "resolved")
    database.set_human_takeover("cid-a2", True)

    database.add_shipment_event(
        awb="AWBA1",
        event_type="reattempt_scheduled",
        actor="assistant",
        detail="Reattempt scheduled",
    )

    metrics_res = client.get("/api/ops/metrics")
    assert metrics_res.status_code == 200
    assert metrics_res.json()["total_conversations"] == 2
    assert metrics_res.json()["resolved_conversations"] == 1
    assert metrics_res.json()["human_takeovers"] == 1

    analytics_res = client.get("/api/ops/analytics")
    assert analytics_res.status_code == 200
    data = analytics_res.json()
    assert data["total_contacted"] == 2
    assert data["resolved"] == 1
    assert data["rescued_shipments"] == 1
    assert data["rescue_rate_percent"] == 50.0
    assert data["median_resolution_minutes"] is not None
    assert len(data["recent_events"]) == 1
    assert any(item["name"] == "Reattempt" and item["count"] == 1 for item in data["outcome_breakdown"])


def test_ops_ndr_filters_and_ingest_and_reminders_endpoints(client, monkeypatch):
    database.upsert_ndr_records([
        {
            "ndr_id": "NDR-F1",
            "awb": "AWBF1",
            "brand": "Wakefit",
            "reason_code": "ADDRESS_ISSUE",
            "courier_remark": "Wrong pin",
            "attempt_no": 1,
            "attempted_at": "2026-12-27T10:00:00Z",
            "payment_mode": "COD",
            "cod_amount": 499,
            "address": {"city": "Bengaluru", "pincode": "560001"},
        },
        {
            "ndr_id": "NDR-F2",
            "awb": "AWBF2",
            "brand": "Plum",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "courier_remark": "No answer",
            "attempt_no": 2,
            "attempted_at": "2026-12-27T11:00:00Z",
            "payment_mode": "PREPAID",
            "cod_amount": 0,
            "address": {"city": "Mumbai", "pincode": "400001"},
        },
    ])
    database.set_ingestion_state("ndr_initial_sync_completed", "true")

    filtered = client.get("/api/ops/ndr?brand=Wakefit&attempt_no=1&payment_mode=COD")
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["records"][0]["awb"] == "AWBF1"

    monkeypatch.setattr(
        ops_api.ndr_ingestion,
        "ingest_incremental_ndrs",
        lambda max_pages, reserve_slots: {"inserted": 0, "updated": 0, "pages_fetched": 1},
    )
    ingest_res = client.post("/api/ops/ndr/ingest")
    assert ingest_res.status_code == 200
    assert ingest_res.json()["success"] is True

    database.create_conversation("cid-rem", "AWBF1")
    database.schedule_reminder(
        "cid-rem",
        "AWBF1",
        scheduled_for=(datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
    )
    rem_proc = client.post("/api/ops/reminders/process")
    assert rem_proc.status_code == 200
    assert rem_proc.json()["delivered_web_chat"] == 1

    rem_get = client.get("/api/ops/reminders/cid-rem")
    assert rem_get.status_code == 200
    assert rem_get.json()["reminder"]["status"] == "delivered"


def test_ops_shipment_detail_includes_local_events_and_idempotency_conflict_returns_409(client, monkeypatch):
    mock_tms = MagicMock()
    mock_tms.get_shipment.return_value = {
        "awb": "AWBSHP1",
        "status": "ndr",
        "timeline": [{"event": "ndr_logged", "detail": "Door closed", "at": "2026-12-27T09:00:00Z"}],
    }
    mock_tms.convert_to_prepaid.return_value = {"status": "ok"}
    monkeypatch.setattr(ops_api, "TMSClient", lambda: mock_tms)

    prepaid_res = client.post(
        "/api/ops/ndr/AWBSHP1/prepaid",
        json={"idempotency_key": "shared-ops-key-99"},
    )
    assert prepaid_res.status_code == 200

    # Reusing same idempotency_key for a different AWB -> 409 Conflict
    conflict_awb = client.post(
        "/api/ops/ndr/AWBOTHER/prepaid",
        json={"idempotency_key": "shared-ops-key-99"},
    )
    assert conflict_awb.status_code == 409

    # Reusing same idempotency_key for a different operation -> 409 Conflict
    conflict_op = client.post(
        "/api/ops/ndr/AWBSHP1/rto",
        json={"reason": "Refused", "idempotency_key": "shared-ops-key-99"},
    )
    assert conflict_op.status_code == 409

    ship_res = client.get("/api/ops/shipments/AWBSHP1")
    assert ship_res.status_code == 200
    assert ship_res.json()["shipment"]["awb"] == "AWBSHP1"
    assert len(ship_res.json()["local_events"]) == 1
    assert ship_res.json()["local_events"][0]["event_type"] == "prepaid_converted"


def test_analytics_outcome_breakdown_and_rescue_rate_denominator(client):
    # Multiple conversations for the same AWB (AWB-DUP) should count as 1 tracked AWB.
    database.create_conversation("cid-dup-1", "AWB-DUP")
    database.create_conversation("cid-dup-2", "AWB-DUP")
    # Both agent and operator address events for AWB-DUP -> counted once.
    database.add_shipment_event("AWB-DUP", "address_update_completed", "assistant", "Agent updated")
    database.add_shipment_event("AWB-DUP", "address_updated", "operator", "Operator updated")

    # Different AWB (AWB-OP-ONLY) rescued by operator WITHOUT any conversation.
    database.add_shipment_event("AWB-OP-ONLY", "address_updated", "operator", "Operator updated")

    # Another AWB (AWB-OPEN) with conversation but no rescue event.
    database.create_conversation("cid-open-1", "AWB-OPEN")

    res = client.get("/api/ops/analytics")
    assert res.status_code == 200
    data = res.json()

    # 3 distinct AWBs tracked: AWB-DUP, AWB-OP-ONLY, AWB-OPEN
    assert data["total_contacted"] == 3
    assert data["total_shipments_tracked"] == 3
    assert data["rescued_shipments"] == 2
    assert data["rescue_rate_percent"] == 66.7

    addr_entry = next(i for i in data["outcome_breakdown"] if i["name"] == "Address Updated")
    assert addr_entry["count"] == 2
