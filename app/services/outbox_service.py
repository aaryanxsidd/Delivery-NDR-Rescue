import uuid
from datetime import datetime, timedelta

from app import database
from app.services import ndr_ingestion, reminder_service


def _ist_now(now: datetime | None = None) -> datetime:
    tz = database._ist_tz()
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        return now.replace(tzinfo=tz)
    return now.astimezone(tz)


def enqueue_initial_outreach(
    awb: str,
    conversation_id: str | None = None,
    language: str = "en",
    delay_minutes: int = 0,
    now: datetime | None = None,
) -> bool:
    """Enqueue an idempotent initial outreach job (Asia/Kolkata timestamp)."""
    run_at = (_ist_now(now) + timedelta(minutes=delay_minutes)).isoformat()
    return database.enqueue_outbox_job(
        job_id=f"job-{uuid.uuid4().hex[:12]}",
        job_type="initial_outreach",
        dedupe_key=f"initial_outreach:{awb}",
        run_after=run_at,
        conversation_id=conversation_id,
        awb=awb,
        payload={"language": language},
    )


def enqueue_reminder_delivery(
    conversation_id: str,
    awb: str,
    language: str = "en",
    delay_minutes: int = 30,
    now: datetime | None = None,
) -> bool:
    """Enqueue the one-time 30-minute reminder delivery job (Asia/Kolkata)."""
    run_at = (_ist_now(now) + timedelta(minutes=delay_minutes)).isoformat()
    return database.enqueue_outbox_job(
        job_id=f"job-{uuid.uuid4().hex[:12]}",
        job_type="reminder_deliver",
        dedupe_key=f"reminder_deliver:{conversation_id}",
        run_after=run_at,
        conversation_id=conversation_id,
        awb=awb,
        payload={"language": language},
    )


def enqueue_reminder_handoff(
    conversation_id: str,
    awb: str,
    delay_minutes: int = 30,
    now: datetime | None = None,
) -> bool:
    """Enqueue ops handoff after the 30-minute post-reminder grace period."""
    run_at = (_ist_now(now) + timedelta(minutes=delay_minutes)).isoformat()
    return database.enqueue_outbox_job(
        job_id=f"job-{uuid.uuid4().hex[:12]}",
        job_type="reminder_handoff",
        dedupe_key=f"reminder_handoff:{conversation_id}",
        run_after=run_at,
        conversation_id=conversation_id,
        awb=awb,
    )


def enqueue_human_handoff(
    conversation_id: str,
    awb: str,
    reason: str = "Escalated to operations",
    now: datetime | None = None,
) -> bool:
    """Enqueue an idempotent human-handoff job."""
    run_at = _ist_now(now).isoformat()
    return database.enqueue_outbox_job(
        job_id=f"job-{uuid.uuid4().hex[:12]}",
        job_type="human_handoff",
        dedupe_key=f"human_handoff:{conversation_id}",
        run_after=run_at,
        conversation_id=conversation_id,
        awb=awb,
        payload={"reason": reason},
    )


def _execute_job(job: dict, current_time: datetime):
    jtype = job["job_type"]
    cid = job.get("conversation_id")
    awb = job.get("awb")
    payload = job.get("payload") or {}

    if jtype == "initial_outreach":
        if awb:
            database.add_shipment_event(
                awb=awb,
                event_type="outreach_dispatched",
                actor="system",
                detail="Initial customer outreach job processed",
                metadata={"conversation_id": cid, "tz": "Asia/Kolkata"},
            )
        return

    if jtype == "reminder_deliver":
        if not cid or not awb:
            return
        convo = database.get_conversation(cid)
        if not convo:
            return
        if (
            database.is_opted_out(awb)
            or bool(convo.get("human_takeover"))
            or convo.get("resolution_status") != "open"
            or database.has_customer_reply(cid)
        ):
            database.cancel_reminder(cid)
            return

        rem = database.get_reminder(cid)
        if rem and rem.get("status") in {"delivered", "escalated", "cancelled"}:
            return

        now_iso = current_time.isoformat()
        text = reminder_service.get_reminder_text(
            payload.get("language") or convo.get("language") or "en"
        )
        database.update_reminder_stage(
            conversation_id=cid,
            status="generated",
            reminder_text=text,
            generated_at=now_iso,
        )
        database.save_message(cid, "assistant", text)
        database.update_reminder_stage(
            conversation_id=cid,
            status="delivered",
            delivered_at=now_iso,
        )
        database.add_shipment_event(
            awb=awb,
            event_type="reminder_delivered",
            actor="assistant",
            detail="Delivered one-time reminder in web-chat via outbox",
            metadata={"conversation_id": cid, "channel": "web_chat"},
        )
        enqueue_reminder_handoff(cid, awb, delay_minutes=30, now=current_time)
        return

    if jtype in {"reminder_handoff", "human_handoff"}:
        if not cid or not awb:
            return
        convo = database.get_conversation(cid)
        if not convo:
            return
        if (
            database.is_opted_out(awb)
            or convo.get("resolution_status") == "resolved"
            or (jtype == "reminder_handoff" and database.has_customer_reply(cid))
        ):
            return
        database.update_resolution_status(cid, "awaiting_action")
        if jtype == "reminder_handoff":
            database.update_reminder_stage(
                conversation_id=cid,
                status="escalated",
                escalated_at=current_time.isoformat(),
            )
        database.add_shipment_event(
            awb=awb,
            event_type="human_handoff",
            actor="system",
            detail=payload.get("reason") or "Handed off to operations after unanswered reminder",
            metadata={"conversation_id": cid},
        )
        return

    raise ValueError(f"Unknown outbox job_type: {jtype!r}")


def process_outbox_jobs(
    worker_id: str | None = None,
    now: datetime | None = None,
    limit: int = 20,
    lease_seconds: int = 60,
    retry_delay_seconds: int = 60,
) -> dict:
    """Claim and execute due outbox jobs atomically across worker instances."""
    wid = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    current_time = _ist_now(now)
    now_iso = current_time.isoformat()
    lease_exp_iso = (current_time + timedelta(seconds=lease_seconds)).isoformat()

    claimed = database.claim_due_outbox_jobs(
        worker_id=wid,
        now_iso=now_iso,
        lease_expires_iso=lease_exp_iso,
        limit=limit,
    )

    stats = {
        "worker_id": wid,
        "claimed": len(claimed),
        "completed": 0,
        "retried": 0,
        "failed": 0,
    }

    for job in claimed:
        try:
            _execute_job(job, current_time)
            database.complete_outbox_job(job["job_id"], wid)
            stats["completed"] += 1
        except Exception as exc:
            next_run = (current_time + timedelta(seconds=retry_delay_seconds)).isoformat()
            new_status = database.fail_outbox_job(
                job_id=job["job_id"],
                worker_id=wid,
                error_message=str(exc),
                next_run_after_iso=next_run,
            )
            if new_status == "pending":
                stats["retried"] += 1
            else:
                stats["failed"] += 1

    return stats


def process_worker_tick(
    worker_id: str | None = None,
    max_pages: int = 2,
    reserve_slots: int = 12,
    now: datetime | None = None,
    include_ingestion: bool = True,
) -> dict:
    """
    Unified idempotent worker tick for:
    - Local BackgroundWorker
    - Authenticated HTTP /api/cron/tick
    - Future external queue/scheduler triggers
    """
    current_time = _ist_now(now)
    outbox_stats = process_outbox_jobs(worker_id=worker_id, now=current_time)
    reminder_stats = (
        reminder_service.process_due_reminders(now=current_time)
        if now is not None
        else reminder_service.process_due_reminders()
    )
    ingestion_stats = None
    if include_ingestion:
        try:
            from app.config import settings
            if settings.TMS_API_KEY:
                ingestion_stats = ndr_ingestion.ingest_incremental_ndrs(
                    max_pages=max_pages,
                    reserve_slots=reserve_slots,
                )
        except Exception:
            ingestion_stats = {"error": "ingestion_failed"}

    return {
        "ok": True,
        "outbox": outbox_stats,
        "reminders": reminder_stats,
        "ingestion": ingestion_stats,
    }
