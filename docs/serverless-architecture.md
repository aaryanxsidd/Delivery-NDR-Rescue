# Serverless Architecture

## Shared State Migration
All correctness-critical state has been moved out of process memory into durable SQLite/Turso tables:
- **Session revocation:** `revoked_sessions (jti, expires_at)`
- **Login brute-force protection:** `login_attempts (ip, attempts_json, updated_at)`
- **Manual ops idempotency:** `idempotency_keys` with atomic `__IN_PROGRESS__` claim (`claim_idempotency_key`)
- **Conversation turn serialization:** `conversation_locks (conversation_id, owner_id, expires_at)` with TTL lease expiry
- **Global TMS 30 RPM rate limiting:** `tms_rate_limit_slots (id, ts)` with `reserve` headroom
- **Scheduled jobs:** `outbox_jobs` with `Asia/Kolkata` `run_after`, atomic compare-and-set claiming, lease expiry recovery, and retry limits

## Worker Entry Points
- **Local dev:** `BackgroundWorker` (`ENABLE_BACKGROUND_WORKER=true`) calls `outbox_service.process_worker_tick()`.
- **Serverless / External scheduler:** `GET` / `POST /api/cron/tick` authenticated via `Authorization: Bearer <CRON_SECRET>`.
