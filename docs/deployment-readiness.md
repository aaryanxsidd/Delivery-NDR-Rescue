# Deployment Readiness Summary

## What Is Complete (Verified Locally)
- Deterministic multilingual agent (`en`, `hi`, `hinglish`, `ta`) with `300/300` action accuracy, `55/55` address/pincode extraction, `44/55` landmark extraction, and `11/11` unserviceable-pincode rejection.
- Mandatory evaluation endpoints (`POST /api/eval/conversations`, `POST /api/eval/conversations/{id}/messages`) gated by `ENABLE_EVAL_ENDPOINTS`.
- Customer-facing `/chat` UI with HMAC-SHA256 conversation-scoped tokens and gated synthetic demo mode (`ENABLE_DEMO_CHAT`).
- Operations Console (`/`, `/ndr`, `/conversations`, `/analytics`, `/evaluation`, `/settings`) with scrypt auth, HttpOnly cookies, CSRF/Origin checks, PII masking/encryption, and read-only `/api/ops/brands` view.
- Durable database-backed `outbox_jobs`, `conversation_locks`, `tms_rate_limit_slots`, `revoked_sessions`, `login_attempts`, and `idempotency_keys` claims.
- Docker multi-stage `python:3.12-slim` image with non-root `appuser` and `--workers 1`.

## What Was Tested Only With Mocks / Simulations
- `TursoHttpConnection` Hrana v2 `/v2/pipeline` transactions, retries, and `TursoAmbiguousWriteError` (`httpx.MockTransport` with per-baton SQLite backing).
- `LibsqlCompatConnection` (`_libsql` mocked locally on Python 3.14.4; real `libsql-py==1.0.0` wheel installation verified in `python:3.12-slim` Docker).
- Live TMS writebacks during automated tests (mocked `TMSClient` / `_SyntheticDemoTMS`).

## What Remains Unverified
- Live connection, queries, and `scripts/migrate_sqlite_to_turso.py` execution against a provisioned Turso Cloud database.
- Multi-instance live deployment under external scheduler traffic.
- Outbound Meta WhatsApp Business API delivery (currently web-chat only).

## Required Deployment Environment Variables (Names Only)
- `TMS_BASE_URL`, `TMS_API_KEY`
- `PII_ENCRYPTION_KEY`
- `OPS_OPERATOR_USERNAME`, `OPS_OPERATOR_PASSWORD_HASH`, `OPS_SESSION_SECRET`, `OPS_SESSION_TTL_SECONDS`, `OPS_COOKIE_SECURE`
- `ENABLE_EVAL_ENDPOINTS`, `ENABLE_BACKGROUND_WORKER`, `ENABLE_DEMO_CHAT`, `REQUIRE_PRODUCTION_CONFIG`
- `DATABASE_PATH` (single-container SQLite) or `TURSO_DATABASE_URL` + `TURSO_AUTH_TOKEN` (remote libSQL)
- `CRON_SECRET`, `CORS_ALLOWED_ORIGINS`, `BRAND_POLICIES_JSON`, `PORT`

## Hosting Limitations & Cost Risks
- **Vercel Hobby:** Legacy `vercel.json` cron runs at most once per day (cannot guarantee 30-min SLA without an external 5-minute scheduler calling `/api/cron/tick`).
- **Render Free:** Spins down after 15 minutes of inactivity and wipes local disk (cannot host SQLite).
- **WhatsApp Production Messaging:** Meta India Utility rate is ~₹0.1150/msg (~₹0.1357 incl. 18% GST), well under the ₹10/rescued-shipment ceiling, while hackathon web-chat demo is ₹0.
