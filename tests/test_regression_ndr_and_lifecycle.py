from datetime import date, timedelta
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app import database
from app.config import settings
from app.main import app
from app.services.conversation_service import ConversationService
from app.services.tms_client import TMSClient
from tests.conftest import authenticate_client


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "reg_ndr_life.db")
    database.init_db()


def test_ndr_multipage_ingestion_filters_search_and_demo_isolation(monkeypatch):
    # Pre-seed an NDR-DEMO-* record (simulating old demo pollution) -> must NOT block TMS ingest
    database.upsert_ndr_records([
        {
            "ndr_id": "NDR-DEMO-OLD1",
            "awb": "AWB-DEMO-OLD1",
            "brand": "no_prepaid_brand",
            "reason_code": "COD_NOT_READY",
            "status": "open",
        }
    ])

    # Build 3 pages of TMS NDRs (120 unique + 1 duplicate across page boundary)
    all_pages = {
        1: {
            "data": [
                {
                    "ndr_id": f"NDR-{i:04d}",
                    "awb": f"AWB-{i:04d}",
                    "brand": "Wakefit" if i % 2 == 0 else "Plum",
                    "reason_code": "CUSTOMER_NOT_REACHABLE" if i % 3 == 0 else "ADDRESS_ISSUE",
                    "payment_mode": "COD" if i % 4 != 0 else "PREPAID",
                    "attempt_no": 1 if i <= 60 else 2,
                    "attempted_at": f"2026-12-23T04:{i % 60:02d}:00Z",
                    "courier_remark": "Remark alpha" if i == 10 else "Standard remark",
                }
                for i in range(1, 51)
            ],
            "page": 1,
            "per_page": 50,
            "total": 120,
            "next_page": 2,
        },
        2: {
            "data": [
                {
                    "ndr_id": f"NDR-{i:04d}",
                    "awb": f"AWB-{i:04d}",
                    "brand": "Wakefit" if i % 2 == 0 else "Plum",
                    "reason_code": "CUSTOMER_NOT_REACHABLE" if i % 3 == 0 else "ADDRESS_ISSUE",
                    "payment_mode": "COD" if i % 4 != 0 else "PREPAID",
                    "attempt_no": 1 if i <= 60 else 2,
                    "attempted_at": f"2026-12-23T05:{i % 60:02d}:00Z",
                    "courier_remark": "Standard remark",
                }
                for i in range(50, 101)  # NDR-0050 duplicated across pages
            ],
            "page": 2,
            "per_page": 50,
            "total": 120,
            "next_page": 3,
        },
        3: {
            "data": [
                {
                    "ndr_id": f"NDR-{i:04d}",
                    "awb": f"AWB-{i:04d}",
                    "brand": "no_prepaid_brand" if i > 115 else "Wakefit",
                    "reason_code": "COD_NOT_READY",
                    "payment_mode": "COD",
                    "attempt_no": 3,
                    "attempted_at": f"2026-12-23T06:{i % 60:02d}:00Z",
                    "courier_remark": "Cash not ready",
                }
                for i in range(101, 121)
            ],
            "page": 3,
            "per_page": 50,
            "total": 120,
            "next_page": None,
        },
    }

    calls = []

    def fake_get_ndrs_page(self, status="open", page=1, per_page=50, updated_since=None, reserve_slots=0):
        calls.append((page, reserve_slots))
        return all_pages[page]

    monkeypatch.setattr(TMSClient, "get_ndrs_page", fake_get_ndrs_page)
    monkeypatch.setattr(settings, "TMS_API_KEY", "test-tms-key")

    client = authenticate_client(TestClient(app))

    # 1. Initial GET triggers multi-page ingestion, deduplicates, and hides NDR-DEMO-*
    res = client.get("/api/ops/ndr?limit=25&offset=0")
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 120
    assert len(body["records"]) == 25
    assert all(not r["ndr_id"].startswith("NDR-DEMO-") for r in body["records"])
    assert [p for p, _ in calls] == [1, 2, 3]

    # 2. Brand, reason, payment_mode, attempt_no, search, and empty filters
    res_brand = client.get("/api/ops/ndr?brand=Plum")
    assert res_brand.status_code == 200
    assert res_brand.json()["total"] == 50
    assert all(r["brand"] == "Plum" for r in res_brand.json()["records"])

    res_reason = client.get("/api/ops/ndr?reason_code=COD_NOT_READY")
    assert res_reason.json()["total"] == 20

    res_pay = client.get("/api/ops/ndr?payment_mode=PREPAID")
    assert res_pay.json()["total"] == 25

    res_att = client.get("/api/ops/ndr?attempt_no=3")
    assert res_att.json()["total"] == 20

    res_search = client.get("/api/ops/ndr?search=Remark%20alpha")
    assert res_search.json()["total"] == 1
    assert res_search.json()["records"][0]["awb"] == "AWB-0010"

    res_empty = client.get("/api/ops/ndr?search=NONEXISTENT_XYZ")
    assert res_empty.status_code == 200
    assert res_empty.json()["total"] == 0
    assert res_empty.json()["records"] == []


def test_ndr_tms_failure_does_not_return_fake_two_records(monkeypatch):
    # Even if an NDR-DEMO-* row exists, real TMS failure with 0 real records must return 502
    database.upsert_ndr_records([
        {"ndr_id": "NDR-DEMO-1", "awb": "AWB-D1", "brand": "no_prepaid_brand", "status": "open"},
        {"ndr_id": "NDR-DEMO-2", "awb": "AWB-D2", "brand": "no_prepaid_brand", "status": "open"},
    ])
    monkeypatch.setattr(
        "app.services.ndr_ingestion.ingest_incremental_ndrs",
        MagicMock(side_effect=RuntimeError("TMS down")),
    )
    client = authenticate_client(TestClient(app))
    res = client.get("/api/ops/ndr")
    assert res.status_code == 502


@pytest.mark.parametrize(
    "lang,date_msg,slot_msg,confirm_msg",
    [
        ("en", "I was not at home. Please deliver tomorrow.", "Afternoon.", "YES"),
        ("hinglish", "Main ghar par nahi tha. Kal deliver kar do.", "dopahar", "Yes"),
        ("hi", "मैं घर पर नहीं था। कल डिलीवरी कर दें।", "दोपहर", "हाँ"),
    ],
)
def test_customer_chat_reattempt_does_not_resolve_until_slot_and_confirmation(
    monkeypatch, lang, date_msg, slot_msg, confirm_msg
):
    monkeypatch.setattr(settings, "ENABLE_DEMO_CHAT", True)
    # Use a deterministic non-Saturday/Sunday "today" inside ConversationAgent
    from app.agents.conversation_agent import ConversationAgent
    monkeypatch.setattr(ConversationAgent, "today", lambda self: date(2026, 12, 28))

    client = TestClient(app)
    start = client.post(
        "/api/chat/demo/start",
        json={"reason_code": "CUSTOMER_NOT_REACHABLE", "language": lang, "brand": "Wakefit"},
    )
    assert start.status_code == 200
    token = start.json()["token"]
    cid = start.json()["conversation_id"]
    headers = {"Authorization": f"Bearer {token}"}

    # Demo start must NOT insert NDR-DEMO-* into ndr_records
    _, ndr_total = database.list_ingested_ndrs()
    assert ndr_total == 0

    # Turn 1: Date only -> asks for slot, MUST NOT resolve
    r1 = client.post("/api/chat/messages", headers=headers, json={"text": date_msg})
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["resolution_status"] == "open"
    convo1 = database.get_conversation(cid)
    assert convo1["reattempt_date"] == "2026-12-29"
    assert convo1["reattempt_slot"] is None

    # Turn 1b: Invalid slot -> MUST NOT resolve or writeback
    r_bad = client.post("/api/chat/messages", headers=headers, json={"text": "midnight xyz"})
    assert r_bad.status_code == 200
    assert r_bad.json()["resolution_status"] == "open"

    # Turn 2: Valid slot -> asks for confirmation, MUST NOT resolve yet
    r2 = client.post("/api/chat/messages", headers=headers, json={"text": slot_msg})
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["resolution_status"] == "open"
    assert database.get_pending_reattempt(cid) is not None

    # Turn 3: Explicit confirmation -> schedules & marks resolved
    r3 = client.post("/api/chat/messages", headers=headers, json={"text": confirm_msg})
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3["resolution_status"] == "resolved"
    assert database.get_pending_reattempt(cid) is None


def test_customer_chat_reattempt_failure_and_ambiguous_verification(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_DEMO_CHAT", True)
    from app.agents.conversation_agent import ConversationAgent
    monkeypatch.setattr(ConversationAgent, "today", lambda self: date(2026, 12, 28))

    client = TestClient(app)
    start = client.post(
        "/api/chat/demo/start",
        json={"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "brand": "Wakefit"},
    )
    token = start.json()["token"]
    cid = start.json()["conversation_id"]
    headers = {"Authorization": f"Bearer {token}"}

    client.post("/api/chat/messages", headers=headers, json={"text": "Tomorrow"})
    client.post("/api/chat/messages", headers=headers, json={"text": "Afternoon"})

    # 1. Failed write + failed verification -> stays awaiting_action, pending_reattempt preserved
    from app.api import customer_chat
    monkeypatch.setattr(
        customer_chat._SyntheticDemoTMS,
        "reattempt_shipment",
        lambda *a, **kw: (_ for _ in ()).throw(httpx.TimeoutException("Lost")),
    )
    monkeypatch.setattr(
        customer_chat._SyntheticDemoTMS,
        "verify_write_outcome",
        lambda *a, **kw: False,
    )

    r_fail = client.post("/api/chat/messages", headers=headers, json={"text": "YES"})
    assert r_fail.status_code == 200
    assert r_fail.json()["resolution_status"] == "awaiting_action"
    assert database.get_pending_reattempt(cid) is not None

    # 2. Retry with ambiguous timeout where verify_write_outcome returns True -> resolves cleanly
    monkeypatch.setattr(
        customer_chat._SyntheticDemoTMS,
        "verify_write_outcome",
        lambda *a, **kw: True,
    )
    r_ok = client.post("/api/chat/messages", headers=headers, json={"text": "YES"})
    assert r_ok.status_code == 200
    assert r_ok.json()["resolution_status"] == "resolved"
    assert database.get_pending_reattempt(cid) is None


def test_preexisting_local_records_do_not_block_initial_tms_ingestion_and_retry(monkeypatch):
    # Pre-existing non-demo records (like NDR-BRAND-1, NDR-BRAND-2) without initial sync watermark
    database.upsert_ndr_records([
        {"ndr_id": "NDR-BRAND-1", "awb": "AWB-NOPREPAID", "brand": "no_prepaid_brand", "reason_code": "COD_NOT_READY", "status": "open"},
        {"ndr_id": "NDR-BRAND-2", "awb": "AWB-BRAND-OPS", "brand": "no_prepaid_brand", "reason_code": "COD_NOT_READY", "status": "open"},
    ])
    assert database.get_ingestion_state("ndr_initial_sync_completed") is None

    client = authenticate_client(TestClient(app))

    # 1. Failed initial ingestion -> returns stale warning with existing 2 records, watermark remains unset
    state = {"fail": True}

    def fake_page(self, status="open", page=1, per_page=50, updated_since=None, reserve_slots=0):
        if state["fail"]:
            raise RuntimeError("TMS timeout")
        return {
            "data": [
                {"ndr_id": f"NDR-TMS-{i}", "awb": f"AWB-TMS-{i}", "brand": "Wakefit", "reason_code": "CUSTOMER_NOT_REACHABLE", "status": "open"}
                for i in range(1, 6)
            ],
            "page": 1,
            "per_page": 50,
            "total": 5,
            "next_page": None,
        }

    monkeypatch.setattr(TMSClient, "get_ndrs_page", fake_page)
    monkeypatch.setattr(settings, "TMS_API_KEY", "test-key")

    res_fail = client.get("/api/ops/ndr")
    assert res_fail.status_code == 200
    assert res_fail.json()["total"] == 2
    assert res_fail.json()["data_stale"] is True
    assert database.get_ingestion_state("ndr_initial_sync_completed") is None

    # 2. Retry succeeds -> ingests TMS pages while preserving existing NDR-BRAND-* records
    state["fail"] = False

    res_retry = client.get("/api/ops/ndr")
    assert res_retry.status_code == 200
    assert res_retry.json()["total"] == 7  # 2 preserved local + 5 TMS
    assert res_retry.json()["data_stale"] is False
    assert database.get_ingestion_state("ndr_initial_sync_completed") == "true"


def test_partial_pagination_resumption_and_manual_refresh_param(monkeypatch):
    pages = {
        1: {
            "data": [{"ndr_id": f"NDR-P1-{i}", "awb": f"AWB-P1-{i}", "brand": "Wakefit", "status": "open"} for i in range(1, 4)],
            "page": 1,
            "per_page": 3,
            "total": 6,
            "next_page": 2,
        },
        2: {
            "data": [
                {"ndr_id": "NDR-P1-3", "awb": "AWB-P1-3", "brand": "Wakefit", "status": "open"},  # duplicate across pages
                {"ndr_id": "NDR-P2-1", "awb": "AWB-P2-1", "brand": "Wakefit", "status": "open"},
                {"ndr_id": "NDR-P2-2", "awb": "AWB-P2-2", "brand": "Wakefit", "status": "open"},
                {"ndr_id": "NDR-P2-3", "awb": "AWB-P2-3", "brand": "Wakefit", "status": "open"},
            ],
            "page": 2,
            "per_page": 3,
            "total": 6,
            "next_page": None,
        },
    }

    call_count = {"n": 0}

    def fake_page(self, status="open", page=1, per_page=50, updated_since=None, reserve_slots=0):
        call_count["n"] += 1
        if call_count["n"] == 2 and page == 2:
            return None  # simulate rate-limit headroom pause before page 2
        return pages[page]

    monkeypatch.setattr(TMSClient, "get_ndrs_page", fake_page)
    monkeypatch.setattr(settings, "TMS_API_KEY", "test-key")

    client = authenticate_client(TestClient(app))

    # First call pauses at page 2 -> partial warning shown, ndr_next_page == '2'
    res1 = client.get("/api/ops/ndr")
    assert res1.status_code == 200
    b1 = res1.json()
    assert b1["total"] == 3
    assert b1["data_stale"] is True
    assert "3 of 6" in (b1["data_warning"] or "")
    assert database.get_ingestion_state("ndr_next_page") == "2"

    # Manual refresh=true resumes from page 2, deduplicates NDR-P1-3, completes sync
    res2 = client.get("/api/ops/ndr?refresh=true")
    assert res2.status_code == 200
    b2 = res2.json()
    assert b2["total"] == 6
    assert b2["data_stale"] is False
    assert database.get_ingestion_state("ndr_next_page") == ""
    assert database.get_ingestion_state("ndr_initial_sync_completed") == "true"

    # Confirm frontend NDRManagement.jsx explicitly sends refresh=true
    from pathlib import Path
    jsx = Path("frontend/src/NDRManagement.jsx").read_text(encoding="utf-8")
    assert "params.set('refresh', 'true')" in jsx


def test_hinglish_address_issue_preserves_landmark_and_requires_confirmation(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_DEMO_CHAT", True)
    from app.api import customer_chat

    calls = []
    orig_update = customer_chat._SyntheticDemoTMS.update_address

    def spy_update(self, awb, line1, landmark, city, pincode, idempotency_key=None):
        calls.append({
            "awb": awb,
            "line1": line1,
            "landmark": landmark,
            "city": city,
            "pincode": pincode,
        })
        return orig_update(self, awb, line1, landmark, city, pincode, idempotency_key)

    monkeypatch.setattr(customer_chat._SyntheticDemoTMS, "update_address", spy_update)

    client = TestClient(app)
    start = client.post(
        "/api/chat/demo/start",
        json={"reason_code": "ADDRESS_ISSUE", "language": "hinglish", "brand": "Wakefit"},
    )
    assert start.status_code == 200
    cid = start.json()["conversation_id"]
    headers = {"Authorization": f"Bearer {start.json()['token']}"}

    # Turn 1: landmark with trailing 'hai.'
    r1 = client.post(
        "/api/chat/messages",
        headers=headers,
        json={"text": "Mera address sahi hai, lekin ghar mandir ke paas hai."},
    )
    assert r1.status_code == 200
    assert r1.json()["resolution_status"] == "awaiting_action"
    assert database.get_conversation(cid)["agent_address"]["landmark"] == "mandir ke paas"
    assert len(calls) == 0

    # Turn 2: synthetic address line, city, serviceable pincode 560001
    r2 = client.post(
        "/api/chat/messages",
        headers=headers,
        json={"text": "Flat 12, Sector 5, Bengaluru, 560001"},
    )
    assert r2.status_code == 200
    assert r2.json()["resolution_status"] == "awaiting_action"
    assert database.get_conversation(cid)["agent_state"] == "confirm_address"
    assert database.get_conversation(cid)["agent_address"]["landmark"] == "mandir ke paas"
    assert len(calls) == 0

    # Turn 3: explicit confirmation executes exactly 1 writeback with landmark + pincode
    r3 = client.post(
        "/api/chat/messages",
        headers=headers,
        json={"text": "Haan sahi hai"},
    )
    assert r3.status_code == 200
    assert r3.json()["resolution_status"] == "resolved"
    assert len(calls) == 1
    assert calls[0]["landmark"] == "mandir ke paas"
    assert calls[0]["pincode"] == "560001"
    assert calls[0]["city"] == "Bengaluru"


