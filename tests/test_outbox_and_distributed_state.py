from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import database
from app.config import settings
from app.main import app
from app.services import outbox_service
from app.services.tms_client import RateLimiter


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "outbox_dist.db")
    database.init_db()


def test_outbox_ist_timezone_dedupe_and_concurrent_claiming():
    now_ist = outbox_service._ist_now()
    assert now_ist.utcoffset() == timedelta(hours=5, minutes=30)

    assert outbox_service.enqueue_initial_outreach("AWB-OB-1", "cid-ob-1", now=now_ist) is True
    # Duplicate enqueue with same dedupe_key is ignored
    assert outbox_service.enqueue_initial_outreach("AWB-OB-1", "cid-ob-1", now=now_ist) is False

    claimed_counts = []

    def try_claim(idx):
        res = outbox_service.process_outbox_jobs(worker_id=f"w-{idx}", now=now_ist)
        claimed_counts.append(res["claimed"])

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(try_claim, range(4)))

    assert sum(claimed_counts) == 1
    assert database.get_outbox_stats().get("completed") == 1


def test_outbox_lease_expiry_recovery_and_retry_dead_letter():
    now_ist = outbox_service._ist_now()
    # Insert a job that simulates a crashed worker whose lease expired
    database.enqueue_outbox_job(
        job_id="job-crash-1",
        job_type="initial_outreach",
        dedupe_key="initial_outreach:AWB-CRASH",
        run_after=(now_ist - timedelta(minutes=5)).isoformat(),
        awb="AWB-CRASH",
        max_attempts=2,
    )
    first_claim = database.claim_due_outbox_jobs(
        worker_id="dead-worker",
        now_iso=now_ist.isoformat(),
        lease_expires_iso=(now_ist - timedelta(seconds=5)).isoformat(),
        limit=5,
    )
    assert len(first_claim) == 1

    # Another worker recovers the expired lease and completes it
    stats = outbox_service.process_outbox_jobs(worker_id="live-worker", now=now_ist)
    assert stats["completed"] == 1

    # Unknown job_type fails -> retries -> dead-letters at max_attempts=2
    database.enqueue_outbox_job(
        job_id="job-bad-1",
        job_type="unknown_type",
        dedupe_key="bad:1",
        run_after=now_ist.isoformat(),
        max_attempts=2,
    )
    s1 = outbox_service.process_outbox_jobs(worker_id="w1", now=now_ist, retry_delay_seconds=0)
    assert s1["retried"] == 1
    s2 = outbox_service.process_outbox_jobs(
        worker_id="w2", now=now_ist + timedelta(seconds=1), retry_delay_seconds=0
    )
    assert s2["failed"] == 1
    assert database.get_outbox_stats().get("failed") == 1


def test_outbox_reminder_delivery_and_30min_handoff_idempotent():
    t0 = outbox_service._ist_now()
    database.create_conversation("cid-rem-ob", "AWB-REM-OB")
    database.schedule_reminder("cid-rem-ob", "AWB-REM-OB", (t0 + timedelta(minutes=30)).isoformat())
    outbox_service.enqueue_reminder_delivery("cid-rem-ob", "AWB-REM-OB", delay_minutes=30, now=t0)

    # Before 30m: nothing runs
    r_early = outbox_service.process_outbox_jobs(worker_id="w1", now=t0 + timedelta(minutes=10))
    assert r_early["claimed"] == 0

    # At +31m: reminder delivered and handoff enqueued for +61m
    r_due = outbox_service.process_outbox_jobs(worker_id="w1", now=t0 + timedelta(minutes=31))
    assert r_due["completed"] == 1
    assert database.get_reminder("cid-rem-ob")["status"] == "delivered"

    # Duplicate tick at +35m does NOT re-deliver reminder or escalate early
    r_dup = outbox_service.process_outbox_jobs(worker_id="w2", now=t0 + timedelta(minutes=35))
    assert r_dup["claimed"] == 0
    assert database.get_conversation("cid-rem-ob")["resolution_status"] == "open"

    # At +62m: handoff executes -> awaiting_action + escalated
    r_esc = outbox_service.process_outbox_jobs(worker_id="w3", now=t0 + timedelta(minutes=62))
    assert r_esc["completed"] == 1
    assert database.get_conversation("cid-rem-ob")["resolution_status"] == "awaiting_action"
    assert database.get_reminder("cid-rem-ob")["status"] == "escalated"


def test_db_conversation_lock_and_cross_instance_rate_limiter():
    assert database.acquire_conversation_lock_db("cid-lock-1", "inst-A", ttl_seconds=30) is True
    # Second instance cannot acquire while lease is active
    assert database.acquire_conversation_lock_db("cid-lock-1", "inst-B", ttl_seconds=30) is False
    database.release_conversation_lock_db("cid-lock-1", "inst-A")
    assert database.acquire_conversation_lock_db("cid-lock-1", "inst-B", ttl_seconds=30) is True
    database.release_conversation_lock_db("cid-lock-1", "inst-B")

    # Two separate RateLimiter instances share the same 30 RPM DB budget
    rl_a = RateLimiter(max_requests=5, window_seconds=60, use_db=True)
    rl_b = RateLimiter(max_requests=5, window_seconds=60, use_db=True)
    assert rl_a.try_acquire(reserve=0) is True
    assert rl_b.try_acquire(reserve=0) is True
    assert rl_a.try_acquire(reserve=0) is True
    # Reserve=2 leaves 2 slots protected -> blocked!
    assert rl_b.try_acquire(reserve=2) is False


def test_cron_tick_endpoint_tolerates_duplicate_calls(monkeypatch):
    monkeypatch.setattr(settings, "CRON_SECRET", "cron-sec-xyz")
    monkeypatch.setattr(settings, "TMS_API_KEY", "")
    client = TestClient(app)
    headers = {"Authorization": "Bearer cron-sec-xyz"}

    r1 = client.post("/api/cron/tick", headers=headers)
    r2 = client.post("/api/cron/tick", headers=headers)
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json()["ok"] is True
    assert r2.json()["ok"] is True
