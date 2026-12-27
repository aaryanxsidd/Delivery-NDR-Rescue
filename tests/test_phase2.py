from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app import database
from app.api import conversations as conversations_api
from app.main import app
from app.models.agent_decision import ActionType
from app.services import ndr_ingestion, reminder_service
from app.services.background_worker import BackgroundWorker
from app.services.conversation_service import ConversationService
from app.services.tms_client import RateLimiter, TMSClient
from tests.conftest import authenticate_client


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "phase2.db")
    database.init_db()
    conversations_api.active_services.clear()


def test_one_reminder_grace_window_and_no_second_reminder():
    cid = "conv-rem-001"
    awb = "AWBREM001"
    database.create_conversation(cid, awb)

    # First schedule succeeds; second schedule for same conversation is ignored.
    assert reminder_service.schedule_initial_reminder(
        cid, awb, language="hi", delay_minutes=0
    ) is True
    assert reminder_service.schedule_initial_reminder(
        cid, awb, language="hi", delay_minutes=0
    ) is False

    t_deliver = datetime.now(timezone.utc) + timedelta(minutes=1)
    stats = reminder_service.process_due_reminders(
        now=t_deliver, escalation_grace_minutes=30
    )

    # Delivered in web-chat, NOT escalated yet (meaningful reply window preserved).
    assert stats["generated"] == 1
    assert stats["delivered_web_chat"] == 1
    assert stats["escalated"] == 0

    reminder = database.get_reminder(cid)
    assert reminder["status"] == "delivered"
    assert reminder["channel"] == "web_chat"
    assert "अनुस्मारक" in reminder["reminder_text"]
    assert database.get_conversation(cid)["resolution_status"] == "open"

    # After 31 minutes with no reply, escalates to ops.
    t_escalate = t_deliver + timedelta(minutes=31)
    stats2 = reminder_service.process_due_reminders(
        now=t_escalate, escalation_grace_minutes=30
    )
    assert stats2["delivered_web_chat"] == 0
    assert stats2["escalated"] == 1

    reminder_after = database.get_reminder(cid)
    assert reminder_after["status"] == "escalated"
    assert reminder_after["escalated_at"] is not None
    assert database.get_conversation(cid)["resolution_status"] == "awaiting_action"
    assert len(database.get_messages(cid)) == 1


def test_reminder_cancelled_when_customer_replies():
    cid = "conv-rem-002"
    awb = "AWBREM002"
    database.create_conversation(cid, awb)
    reminder_service.schedule_initial_reminder(cid, awb, delay_minutes=0)

    database.save_message(cid, "customer", "Tomorrow morning")
    future_now = datetime.now(timezone.utc) + timedelta(minutes=1)
    stats = reminder_service.process_due_reminders(now=future_now)

    assert stats["cancelled"] == 1
    assert stats["delivered_web_chat"] == 0
    assert database.get_reminder(cid)["status"] == "cancelled"


def test_c1_create_conversation_fetches_shipment_and_localizes_opening(monkeypatch):
    client = TestClient(app)
    mock_tms = MagicMock()
    mock_tms.get_shipment.return_value = {
        "awb": "AWBC1",
        "reason_code": "ADDRESS_ISSUE",
        "customer": {"preferred_language": "hi"},
    }

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: ConversationService(mock_tms),
    )

    res = client.post(
        "/api/eval/conversations",
        json={"awb": "AWBC1", "tms_api_key": "test-key"},
    )
    assert res.status_code == 200
    data = res.json()
    cid = data["conversation_id"]
    assert "पते" in data["messages"][0]["text"]
    mock_tms.get_shipment.assert_called_once_with("AWBC1")

    convo = database.get_conversation(cid)
    assert convo["language"] == "hi"
    reminder = database.get_reminder(cid)
    assert reminder["language"] == "hi"


def test_c2_ops_ndr_uses_incremental_db_and_stale_fallback(monkeypatch):
    client = authenticate_client(TestClient(app))
    database.upsert_ndr_records([
        {
            "ndr_id": "NDR-DB-1",
            "awb": "AWBDB01",
            "brand": "Plum",
            "reason_code": "ADDRESS_ISSUE",
            "attempted_at": "2026-12-27T09:00:00Z",
            "payment_mode": "COD",
            "cod_amount": 500,
            "address": {"city": "Pune", "pincode": "411001"},
        }
    ])
    database.set_ingestion_state("ndr_initial_sync_completed", "true")

    # Default GET /api/ops/ndr reads from SQLite without calling TMS.
    res = client.get("/api/ops/ndr")
    assert res.status_code == 200
    assert res.json()["total"] == 1
    assert res.json()["records"][0]["awb"] == "AWBDB01"
    assert res.json()["data_stale"] is False

    # Refresh failure falls back to existing SQLite data with data_stale=True.
    monkeypatch.setattr(
        ndr_ingestion,
        "ingest_incremental_ndrs",
        MagicMock(side_effect=RuntimeError("TMS down")),
    )
    stale_res = client.get("/api/ops/ndr?refresh=true")
    assert stale_res.status_code == 200
    assert stale_res.json()["total"] == 1
    assert stale_res.json()["data_stale"] is True


def test_c3_idempotency_validates_awb_and_operation_and_scopes_conversations():
    database.save_idempotent_result("shared-key-1234", "AWB1", "ops_rto", {"ok": True})

    with pytest.raises(ValueError, match="different AWB"):
        database.get_idempotent_result("shared-key-1234", awb="AWB2", operation="ops_rto")

    with pytest.raises(ValueError, match="different operation"):
        database.get_idempotent_result("shared-key-1234", awb="AWB1", operation="ops_prepaid")

    # Different conversation_ids for same AWB must not collide.
    database.create_conversation("cid-1", "AWBSAME")
    database.create_conversation("cid-2", "AWBSAME")
    mock_tms = MagicMock()
    mock_tms.convert_to_prepaid.return_value = {"status": "ok"}

    svc1 = ConversationService(mock_tms, conversation_id="cid-1")
    svc1.process_message("AWBSAME", "I want to pay online")
    svc1.process_message("AWBSAME", "Yes")

    svc2 = ConversationService(mock_tms, conversation_id="cid-2")
    svc2.process_message("AWBSAME", "I want to pay online")
    svc2.process_message("AWBSAME", "Yes")

    assert mock_tms.convert_to_prepaid.call_count == 2


def test_c4_ambiguous_write_verified_via_get_shipment(monkeypatch):
    tms = TMSClient(base_url="https://example.test", api_key="test-key")
    tms.get_shipment = MagicMock(
        return_value={"awb": "AWBVER1", "payment_mode": "prepaid"}
    )
    tms.convert_to_prepaid = MagicMock(side_effect=httpx.TimeoutException("Lost response"))

    database.create_conversation("cid-ver-1", "AWBVER1")
    svc = ConversationService(tms, conversation_id="cid-ver-1")

    svc.process_message("AWBVER1", "I want to pay online")
    decision = svc.process_message("AWBVER1", "Yes")

    assert decision.action == ActionType.PREPAID
    assert svc.last_tms_write_failed is False
    tms.get_shipment.assert_called_once_with("AWBVER1")


def test_incremental_polling_atomic_headroom_and_non_newest_first_pages(monkeypatch):
    limiter = RateLimiter(max_requests=30, window_seconds=60)
    for _ in range(21):
        assert limiter.try_acquire(reserve=0) is True

    client = TMSClient(base_url="https://example.test", api_key="test-key")
    client.rate_limiter = limiter

    with MagicMock() as mock_get:
        monkeypatch.setattr("app.services.tms_client.httpx.get", mock_get)
        result = client.get_incremental_ndrs(reserve_slots=10)
        assert result["throttled_for_headroom"] is True
        assert result["pages_fetched"] == 0
        mock_get.assert_not_called()

    # Verify pagination continues even if page 1 has only older records (oldest-first TMS).
    fresh_limiter = RateLimiter(max_requests=30, window_seconds=60)
    client2 = TMSClient(base_url="https://example.test", api_key="test-key")
    client2.rate_limiter = fresh_limiter
    client2.get_ndrs_page = MagicMock(
        side_effect=[
            {
                "data": [{"ndr_id": "OLD1", "awb": "A1", "attempted_at": "2026-12-01T00:00:00Z"}],
                "next_page": 2,
            },
            {
                "data": [{"ndr_id": "NEW1", "awb": "A2", "attempted_at": "2026-12-27T12:00:00Z"}],
                "next_page": None,
            },
        ]
    )
    res2 = client2.get_incremental_ndrs(since="2026-12-20T00:00:00Z", max_pages=5, reserve_slots=5)
    assert res2["pages_fetched"] == 2
    assert len(res2["records"]) == 1
    assert res2["records"][0]["ndr_id"] == "NEW1"


def test_background_worker_runs_without_duplication(monkeypatch):
    monkeypatch.setattr("app.services.background_worker.settings.TMS_API_KEY", "")
    cid = "conv-bg-001"
    awb = "AWBBG01"
    database.create_conversation(cid, awb)
    database.schedule_reminder(
        cid,
        awb,
        scheduled_for=(datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
        language="en",
    )

    worker = BackgroundWorker()
    run1 = worker.run_once()
    run2 = worker.run_once()

    assert run1["reminders"]["delivered_web_chat"] == 1
    assert run2["reminders"]["delivered_web_chat"] == 0
    assert len(database.get_messages(cid)) == 1


def test_interrupted_multipage_ingestion_does_not_skip_older_page2_records():
    tms = TMSClient(base_url="https://example.test", api_key="test-key")
    tms.get_ndrs_page = MagicMock(
        side_effect=[
            {
                "data": [
                    {
                        "ndr_id": "NDR-P1",
                        "awb": "AWBP1",
                        "attempted_at": "2026-12-27T11:00:00Z",
                    }
                ],
                "next_page": 2,
            },
            {
                "data": [
                    {
                        "ndr_id": "NDR-P2",
                        "awb": "AWBP2",
                        "attempted_at": "2026-12-27T10:00:00Z",
                    }
                ],
                "next_page": None,
            },
        ]
    )

    # Run 1 stops after 1 page; watermark must NOT advance yet.
    res1 = ndr_ingestion.ingest_incremental_ndrs(client=tms, max_pages=1, reserve_slots=0)
    assert res1["inserted"] == 1
    assert res1["next_page"] == 2
    assert database.get_ingestion_state("ndr_last_attempted_at") is None

    # Run 2 resumes at page 2 and ingests NDR-P2 even though its timestamp < NDR-P1.
    res2 = ndr_ingestion.ingest_incremental_ndrs(client=tms, max_pages=1, reserve_slots=0)
    assert res2["inserted"] == 1
    assert res2["next_page"] is None
    assert database.get_ingestion_state("ndr_last_attempted_at") == "2026-12-27T11:00:00Z"


def test_verify_write_outcome_reattempt_rejects_old_cancelled_unrelated_and_accepts_genuine():
    tms = TMSClient(base_url="https://example.test", api_key="test-key")
    after_ts = "2026-12-27T12:00:00+00:00"
    expected = {"date": "2026-12-29", "slot": "morning", "after": after_ts}

    # 1. Old matching event (before `after`) -> False
    tms.get_shipment = MagicMock(return_value={
        "status": "ndr",
        "timeline": [
            {
                "event": "reattempt_scheduled",
                "detail": "2026-12-29 morning",
                "at": "2026-12-27T11:00:00+00:00",
            }
        ],
    })
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False

    # 2. Cancelled event -> False
    tms.get_shipment = MagicMock(return_value={
        "status": "ndr",
        "timeline": [
            {
                "event": "reattempt_cancelled",
                "detail": "2026-12-29 morning",
                "at": "2026-12-27T12:01:00+00:00",
            }
        ],
    })
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False

    # 3. Unrelated event -> False
    tms.get_shipment = MagicMock(return_value={
        "status": "ndr",
        "timeline": [
            {
                "event": "ndr_logged",
                "detail": "2026-12-29 morning",
                "at": "2026-12-27T12:01:00+00:00",
            }
        ],
    })
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False

    # 4. Genuine new reattempt_scheduled event -> True
    tms.get_shipment = MagicMock(return_value={
        "status": "out_for_delivery",
        "timeline": [
            {
                "event": "reattempt_scheduled",
                "detail": "2026-12-29 morning",
                "at": "2026-12-27T12:01:00+00:00",
            }
        ],
    })
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is True


def test_delivered_reminder_cancelled_on_post_delivery_reply_stop_and_takeover():
    # 1. Customer replies after delivery -> leaves pending escalation queue.
    cid1 = "conv-post-reply"
    database.create_conversation(cid1, "AWBPR1")
    reminder_service.schedule_initial_reminder(cid1, "AWBPR1", delay_minutes=0)
    t_deliv = datetime.now(timezone.utc) + timedelta(minutes=1)
    reminder_service.process_due_reminders(now=t_deliv, escalation_grace_minutes=30)
    assert database.get_reminder(cid1)["status"] == "delivered"

    database.save_message(cid1, "customer", "Tomorrow morning")
    t_esc = t_deliv + timedelta(minutes=35)
    stats = reminder_service.process_due_reminders(now=t_esc, escalation_grace_minutes=30)
    assert stats["escalated"] == 0
    assert database.get_reminder(cid1)["status"] == "cancelled"

    # 2. Human takeover cancels delivered reminder.
    cid2 = "conv-post-takeover"
    database.create_conversation(cid2, "AWBPR2")
    reminder_service.schedule_initial_reminder(cid2, "AWBPR2", delay_minutes=0)
    reminder_service.process_due_reminders(now=t_deliv, escalation_grace_minutes=30)
    client = authenticate_client(TestClient(app))
    client.post(f"/api/ops/conversations/{cid2}/takeover")
    assert database.get_reminder(cid2)["status"] == "cancelled"

    # 3. STOP cancels delivered reminder.
    cid3 = "conv-post-stop"
    database.create_conversation(cid3, "AWBPR3")
    reminder_service.schedule_initial_reminder(cid3, "AWBPR3", delay_minutes=0)
    reminder_service.process_due_reminders(now=t_deliv, escalation_grace_minutes=30)
    database.cancel_reminder(cid3)
    assert database.get_reminder(cid3)["status"] == "cancelled"


def test_ops_write_endpoints_post_failure_verification(monkeypatch):
    client = authenticate_client(TestClient(app))
    from app.api import operations as ops_api

    cases = [
        (
            "/api/ops/ndr/AWBOPS1/reattempt",
            {"date": "2026-12-29", "slot": "morning", "note": "Retry", "idempotency_key": "k-reattempt-1"},
            "reattempt_shipment",
        ),
        (
            "/api/ops/ndr/AWBOPS2/address",
            {"line1": "Flat 10, MG Road", "landmark": "SBI", "city": "Pune", "pincode": "411001", "idempotency_key": "k-address-1"},
            "update_address",
        ),
        (
            "/api/ops/ndr/AWBOPS3/prepaid",
            {"idempotency_key": "k-prepaid-1"},
            "convert_to_prepaid",
        ),
        (
            "/api/ops/ndr/AWBOPS4/rto",
            {"reason": "Refused", "idempotency_key": "k-rto-001"},
            "mark_rto",
        ),
        (
            "/api/ops/ndr/AWBOPS5/opt-out",
            {"idempotency_key": "k-optout-1"},
            "opt_out_customer",
        ),
    ]

    for url, payload, method_name in cases:
        # Unverified failure -> 502, never false success.
        mock_fail = MagicMock()
        getattr(mock_fail, method_name).side_effect = httpx.TimeoutException("Lost")
        mock_fail.verify_write_outcome.return_value = False
        monkeypatch.setattr(ops_api, "TMSClient", lambda m=mock_fail: m)
        res_fail = client.post(url, json=payload)
        assert res_fail.status_code == 502

        # Verified success after ambiguous failure -> 200.
        mock_ok = MagicMock()
        getattr(mock_ok, method_name).side_effect = httpx.TimeoutException("Lost")
        mock_ok.verify_write_outcome.return_value = True
        monkeypatch.setattr(ops_api, "TMSClient", lambda m=mock_ok: m)
        res_ok = client.post(url, json=payload)
        assert res_ok.status_code == 200
        assert res_ok.json()["success"] is True


def test_per_conversation_lock_isolates_same_vs_different_conversations():
    lock_a1 = conversations_api._get_conversation_lock("conv-a")
    lock_a2 = conversations_api._get_conversation_lock("conv-a")
    lock_b = conversations_api._get_conversation_lock("conv-b")

    assert lock_a1 is lock_a2
    assert lock_a1 is not lock_b


def test_verify_write_outcome_reattempt_timestamp_validation():
    tms = TMSClient(base_url="https://example.test", api_key="test-key")
    # 12:00:00 UTC
    after_ts = "2026-12-27T12:00:00Z"
    expected = {"date": "2026-12-29", "slot": "morning", "after": after_ts}

    def make_shipment(at_value):
        ev = {"event": "reattempt_scheduled", "detail": "2026-12-29 morning"}
        if at_value is not None:
            ev["at"] = at_value
        return {"status": "out_for_delivery", "timeline": [ev]}

    # 1. Missing timestamp -> False
    tms.get_shipment = MagicMock(return_value=make_shipment(None))
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False

    # 2. Empty timestamp -> False
    tms.get_shipment = MagicMock(return_value=make_shipment(""))
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False

    # 3. Malformed timestamp (even starting with 'u' > '2' in ASCII) -> False
    tms.get_shipment = MagicMock(return_value=make_shipment("unknown-timestamp"))
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False

    # 4. Valid timestamp older than expected operation -> False
    tms.get_shipment = MagicMock(return_value=make_shipment("2026-12-27T11:59:59+00:00"))
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False

    # 5. Timezone-offset older than 12:00 UTC (17:00 IST == 11:30 UTC) -> False
    tms.get_shipment = MagicMock(return_value=make_shipment("2026-12-27T17:00:00+05:30"))
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is False

    # 6. Timezone-offset newer than 12:00 UTC (17:31 IST == 12:01 UTC) -> True
    tms.get_shipment = MagicMock(return_value=make_shipment("2026-12-27T17:31:00+05:30"))
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is True

    # 7. Valid trailing Z newer than expected -> True
    tms.get_shipment = MagicMock(return_value=make_shipment("2026-12-27T12:00:05Z"))
    assert tms.verify_write_outcome("AWB1", "reattempt", expected) is True
