# Architecture

## Components
1. **Conversation Engine (`app/agents/conversation_agent.py`, `app/services/conversation_service.py`):**
   - Deterministic state machine covering `CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `FUTURE_DELIVERY_REQUESTED`, `COD_NOT_READY`, and `CUSTOMER_REFUSED`.
   - Multilingual support: English (`en`), Hindi (`hi`), Hinglish (`hinglish`), Tamil (`ta`).
   - Enforces explicit confirmation before TMS writes, `STOP` opt-out suppression, serviceability checks, and no-promise safeguards.
2. **Brand Policy Layer (`app/services/brand_policy.py`):**
   - Enforces `allowed_actions`, `disabled_actions`, `supported_languages`, and `tone` across both `ConversationService` and `/api/ops/ndr/{awb}/*` endpoints.
3. **Database Abstraction (`app/db_driver.py`, `app/database.py`):**
   - Local mode (`TURSO_DATABASE_URL` unset): `sqlite3` with `WAL`, `busy_timeout=5000`, `foreign_keys=ON`.
   - Remote mode (`TURSO_DATABASE_URL` set): `LibsqlCompatConnection` (`libsql-py==1.0.0` on Python 3.12) or `TursoHttpConnection` (Hrana v2 `/v2/pipeline` `baton` streams with `PRAGMA foreign_keys = ON`, `BEGIN`/`COMMIT`/`ROLLBACK`, and `TursoAmbiguousWriteError` on post-dispatch write ambiguity).
4. **Serverless vs. Single-Process Considerations:**
   - Session revocation (`revoked_sessions`), login rate limiting (`login_attempts`), and idempotency claims (`idempotency_keys`) are persisted in the database so multi-instance serverless invocations share correctness-critical state.
   - **Remaining single-process / free-tier limits:** `TMSClient` 30 RPM rate limiting (`_SHARED_RATE_LIMITER`) is process-local. Vercel Hobby cron runs at most once per day, so a 30-minute SLA outreach cadence requires either single-process Docker (`ENABLE_BACKGROUND_WORKER=true`) or an external scheduler calling `/api/cron/tick` with `CRON_SECRET`.
