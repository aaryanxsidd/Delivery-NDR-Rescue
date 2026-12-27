# Deployment Readiness — Dellivery NDR Rescue

This document describes the deployment architecture, verification status, environment configuration, security model, and operational limitations for deploying **Dellivery NDR Rescue** on **Vercel Hobby** (frontend + FastAPI serverless) and **Turso Cloud** (libSQL) for a zero-cost personal hackathon submission and judging environment.

---

## 1. Current Architecture

- **Frontend (Static SPA):** React + Vite (`frontend/`), built into `frontend/dist` via `cd frontend && npm ci && npm run build`.
- **Backend (Serverless FastAPI):** Exported from `api/index.py` (`from app.main import app`), running on Vercel Python 3.12 (`pyproject.toml` pins `requires-python = ">=3.12,<3.13"`).
- **Routing (`vercel.json`):**
  - `/api/(.*)` -> `/api/index.py`
  - `/health` -> `/api/index.py`
  - `/((?!api/|health$|assets/|favicon\.svg|icons\.svg).*)` -> `/index.html` (SPA fallback without intercepting API calls, health check, or static Vite assets).
- **Database:**
  - **Cloud / Serverless:** Turso Cloud (traditional libSQL engine) via `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` (`app/db_driver.py` with `libsql-py` or Hrana v2 HTTP fallback).
  - **Local / Single-Container:** SQLite (`DATABASE_PATH`, defaulting to `data/dellivery.db`) with WAL mode and `busy_timeout`.
- **Durable State Across Serverless Invocations:**
  - `conversations.tms_api_key_encrypted`: Judge-supplied `tms_api_key` is Fernet-encrypted (`PII_ENCRYPTION_KEY`) on `POST /api/eval/conversations` and decrypted only inside `restore_conversation_service()` (24-hour TTL) so subsequent `POST /api/eval/conversations/{id}/messages` calls succeed across cold invocations without re-sending the key.
  - `eval_rate_limit_slots`: Shared DB-backed evaluation rate limiter keyed by SHA-256 hash of `request.client.host` (ignores spoofable `X-Forwarded-For`). Fails closed with HTTP `503` in production (`REQUIRE_PRODUCTION_CONFIG=true` or `VERCEL=1`) if the DB is unavailable.
  - `outbox_jobs`, `conversation_locks`, `tms_rate_limit_slots`, `revoked_sessions`, `login_attempts`, and `idempotency_keys` are all persisted in the database.

---

## 2. Verification Status

### Verified Locally (Automated Tests & Local Builds)
- **Multilingual Deterministic Agent (`en`, `hi`, `hinglish`, `ta`):** `300/300` offline action accuracy, `55/55` address `line1` and pincode extraction, `44/55` landmark extraction, `11/11` unserviceable-pincode rejection (`scripts/evaluate_agent.py`).
- **Backend Unit & Integration Suite:** Full `pytest` suite covering evaluation endpoints, judge continuity across simulated cold instances, DB-backed rate limiting (including 503 fail-closed in production and local test fallback), `POST`-only `/api/cron/tick`, public/private separation, operator auth/CSRF, PII masking/encryption, idempotency, and Turso HTTP driver/migration mocks.
- **Frontend Tests & Production Build:** Node unit tests (`idempotency.test.mjs`, `brandSettings.test.mjs`) and `npm run build` (`vite build` -> `frontend/dist`).
- **ASGI Entrypoint & Docker Build:** `api/index.py` import check (`app.title == "Dellivery NDR Rescue"`) and multi-stage `python:3.12-slim` Docker image build (`--workers 1`, non-root `appuser`).

### Not Verified (Requires Provisioned Cloud Resources)
- **Vercel CLI Local Build (`vercel build`):** Vercel CLI is not installed in the local environment; Vercel's serverless bundling was verified against official Vercel FastAPI + Vite documentation and local Vite + ASGI checks, not `vercel build`.
- **Live Vercel Cloud Deployment:** No deployment to Vercel has been executed.
- **Live Turso Cloud Database:** `TursoHttpConnection` and `LibsqlCompatConnection` were tested locally using `httpx.MockTransport` and mocked `_libsql`; live Turso Cloud connectivity and `scripts/migrate_sqlite_to_turso.py` against a real Turso database remain unverified.
- **External Scheduler & Live WhatsApp:** No external 5-minute scheduler is configured, and outbound Meta WhatsApp Business API delivery is not active (web-chat demonstration only).

---

## 3. Public vs. Protected Endpoints

| Endpoint / Route | Access | Purpose & Data Scope |
|---|---|---|
| `/`, `/ndr`, `/conversations`, `/analytics`, `/evaluation`, `/settings`, `/chat` | Public (SPA) | Frontend UI routes served from `frontend/dist/index.html`. Operations UI shows read-only demo data unless authenticated. |
| `GET /health` | Public | Unauthenticated health check (`{"status": "healthy"}`). |
| `GET /api/demo/*` | Public (`ENABLE_PUBLIC_DEMO=true`) | Strictly read-only synthetic demo dataset (`DLV-DEMO-*`); rejects write methods and never touches operational DB/TMS. |
| `POST /api/eval/conversations`, `POST /api/eval/conversations/{id}/messages` | Public when `ENABLE_EVAL_ENDPOINTS=true` (404 when false) | Judge evaluation contract. DB-backed rate limiting; encrypted per-conversation TMS key persistence. |
| `POST /api/chat/*` | Public (`ENABLE_DEMO_CHAT=true`) | Customer-facing web chat using HMAC-SHA256 conversation-scoped tokens. |
| `POST /api/ops/auth/login`, `POST /api/ops/auth/logout`, `GET /api/ops/auth/me` | Public / Session | Operator authentication endpoints (scrypt verification, HttpOnly cookie, CSRF token). |
| `/api/ops/*` (all other routes) | Protected (Operator session + CSRF + Origin) | Real operational NDRs, shipments, TMS writebacks, analytics, and brand settings. Returns `401` when unauthenticated. |
| `POST /api/cron/tick` | Protected (`Authorization: Bearer <CRON_SECRET>`) | `POST`-only scheduled tick for incremental NDR ingestion and reminder processing (`404`/`405` on `GET`). |

---

## 4. Required Deployment Environment Variables

Set these in Vercel Project Settings (never commit secret values):

| Variable | Purpose | Mandatory | Secret | Scope |
|---|---|---|---|---|
| `REQUIRE_PRODUCTION_CONFIG` | Enforces required secrets at startup and fail-closed eval rate limiter | Yes (`true`) | No | All |
| `PII_ENCRYPTION_KEY` | Fernet key for encrypting customer addresses and judge `tms_api_key` at rest | Yes | Yes | Database / Judge API |
| `TURSO_DATABASE_URL` | Turso Cloud libSQL database URL (`libsql://...`) | Yes (Vercel) | No | Database |
| `TURSO_AUTH_TOKEN` | Turso Cloud authentication token | Yes (when `TURSO_DATABASE_URL` set) | Yes | Database |
| `OPS_OPERATOR_USERNAME` | Operator console login username | Yes | No | Admin (`/api/ops/*`) |
| `OPS_OPERATOR_PASSWORD_HASH` | Scrypt password hash for operator login | Yes | Yes | Admin (`/api/ops/*`) |
| `OPS_SESSION_SECRET` | HMAC signing secret for operator cookies (min 16 chars) | Yes | Yes | Admin (`/api/ops/*`) |
| `OPS_COOKIE_SECURE` | Sets `Secure` flag on session cookies (`true` for HTTPS on Vercel) | Yes (`true`) | No | Admin (`/api/ops/*`) |
| `OPS_SESSION_TTL_SECONDS` | Operator session lifetime in seconds (default `28800`) | No | No | Admin (`/api/ops/*`) |
| `ENABLE_PUBLIC_DEMO` | Enables read-only synthetic `/api/demo/*` endpoints (default `true`) | Recommended (`true`) | No | Public Demo |
| `ENABLE_EVAL_ENDPOINTS` | Enables `/api/eval/*` judge endpoints (default `false`; set `true` for judging) | For Judging | No | Judge APIs |
| `ENABLE_DEMO_CHAT` | Enables `/chat` synthetic demo chat launcher | Optional (`true`) | No | Public Demo |
| `ENABLE_BACKGROUND_WORKER` | In-process worker thread (must be `false` on Vercel serverless) | Yes (`false`) | No | Serverless |
| `CRON_SECRET` | Bearer token required by `POST /api/cron/tick` | Yes (if using external scheduler) | Yes | Scheduler |
| `TMS_BASE_URL` | Dellivery TMS base URL (defaults to sandbox URL) | Recommended | No | TMS / Judge fallback |
| `TMS_API_KEY` | Default operator/fallback TMS API key | For Ops / Fallback | Yes | Admin / Fallback |
| `CORS_ALLOWED_ORIGINS` | Explicit comma-separated allowed origins (no `*`); optional when same-origin | Optional | No | CORS |
| `BRAND_POLICIES_JSON` | Optional JSON overrides for per-brand action/language policies | Optional | No | Agent / Ops |

---

## 5. Turso Setup & Vercel Deployment Steps

1. **Create a Free Turso Cloud Database (traditional libSQL):**
   - Create a database on Turso's free tier and generate an auth token.
   - Optionally migrate local SQLite schema/data using `scripts/migrate_sqlite_to_turso.py` (or let `init_db()` initialize tables on first request).
2. **Configure Vercel Project (Hobby Tier):**
   - Connect the GitHub repository (`deployment/public-demo` branch).
   - Leave Root Directory as `.` (project root); `vercel.json` handles building `frontend/` and routing `/api/*` + `/health` to `api/index.py`.
   - Add all required environment variables from Section 4 (`ENABLE_BACKGROUND_WORKER=false`, `REQUIRE_PRODUCTION_CONFIG=true`, `OPS_COOKIE_SECURE=true`).
3. **Post-Deploy Smoke Checks:**
   - `GET /health` -> `200 {"status": "healthy"}`
   - `GET /` and `GET /chat` -> `200` HTML
   - `GET /api/demo/metrics` -> `200` with `demo_mode: true`
   - `GET /api/ops/metrics` (unauthenticated) -> `401`
   - `POST /api/eval/conversations` + follow-up `POST /api/eval/conversations/{id}/messages` (when `ENABLE_EVAL_ENDPOINTS=true`) -> `200`

---

## 6. Scheduler Limitations (30-Minute SLA)

- **Vercel Hobby Plan:** Vercel Hobby only permits cron jobs running at most once per day, so `vercel.json` intentionally does **not** include a `crons` block.
- **30-Minute Outreach SLA:** Because Vercel serverless functions are stateless and have no background threads (`ENABLE_BACKGROUND_WORKER=false`), the 30-minute reminder/escalation SLA is **not operationally guaranteed** unless an external free scheduler (such as GitHub Actions or cron-job.org) is configured to send `POST /api/cron/tick` every 5 minutes with `Authorization: Bearer <CRON_SECRET>`.
- Locally, `POST /api/cron/tick` and `background_worker` have been tested with mocks.

---

## 7. Security Considerations & Rollback

- **Security:**
  - Operator endpoints require scrypt-verified login, HttpOnly/SameSite cookies, `X-CSRF-Token`, and `Origin`/`Referer` validation.
  - No operator credentials or TMS secrets are embedded in `frontend/dist`.
  - Customer addresses and judge `tms_api_key` values are Fernet-encrypted at rest; customer messages are redacted before storage.
  - Evaluation rate limiting does not trust `X-Forwarded-For` and fails closed (`503`) in production if the shared DB is unreachable.
- **Rollback:**
  - **Immediate disable of judge endpoints:** Set `ENABLE_EVAL_ENDPOINTS=false` in Vercel and redeploy (or promote the previous deployment in Vercel Dashboard).
  - **Code rollback:** Revert the commit on `deployment/public-demo` (`git revert <sha> && git push origin deployment/public-demo`) or roll back to the previous Vercel deployment.
