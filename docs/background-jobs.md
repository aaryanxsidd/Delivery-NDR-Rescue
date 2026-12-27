# Background Jobs & Outbox Design

## `outbox_jobs` Schema & Lifecycle
- **Timezone:** All `run_after`, `lease_expires_at`, `created_at`, and `updated_at` timestamps use `Asia/Kolkata` (`+05:30`).
- **Deduplication:** `dedupe_key` (`UNIQUE`) prevents duplicate enqueues (`initial_outreach:<awb>`, `reminder_deliver:<cid>`, `reminder_handoff:<cid>`, `human_handoff:<cid>`).
- **Atomic Claiming & Lease Recovery:** `claim_due_outbox_jobs()` uses compare-and-set `UPDATE ... WHERE status = ? AND ...` so two workers never claim the same job. Crashed `running` jobs whose `lease_expires_at <= now` are automatically reclaimed.
- **Retries & Dead-Letter:** Failed executions increment `attempts` and reschedule until `attempts >= max_attempts`, at which point `status` becomes `failed` (never silently dropped).

## 30-Minute Outreach & One-Reminder SLA
1. Initial outreach is enqueued for immediate dispatch (`Asia/Kolkata`).
2. `reminder_deliver` is scheduled for `+30 minutes`; cancels automatically if opted out, taken over, resolved, or replied to.
3. Upon delivery in `web_chat`, `reminder_handoff` is enqueued for `+30 minutes` grace; if still unanswered, the conversation moves to `awaiting_action` with a `human_handoff` timeline event.
4. **Scheduler Requirement:** Meeting a 30-minute SLA in serverless mode requires an external scheduler (e.g. every 5 minutes) calling `/api/cron/tick` with `CRON_SECRET`. Vercel Hobby's daily cron alone does **not** meet this SLA.
