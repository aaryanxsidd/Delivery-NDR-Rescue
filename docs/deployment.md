# Dellivery NDR Rescue — Deployment & Operations Guide

> **Single-Process Architecture Requirement:** This application **must** run with `--workers 1` (one Python process). The TMS 30 req/min `RateLimiter`, `BackgroundWorker`, `active_services`, per-conversation locks, and auth revocation/rate-limit stores are process-local, and SQLite WAL is configured for single-node concurrency. Scaling beyond one process requires migrating shared state, rate limiting, and session/revocation stores to external infrastructure (e.g., Redis + PostgreSQL).

---

## 1. Environment Variable Reference

Copy `.env.example` to `.env` (never commit `.env`).

| Variable | Required | Default | Description |
|---|---|---|---|
| `TMS_BASE_URL` | Optional | `https://d2fx6o52qv8n2b.cloudfront.net` | Base URL for the Dellivery TMS API. |
| `TMS_API_KEY` | Required for live TMS | `""` | Bearer token for TMS sandbox/production. |
| `PII_ENCRYPTION_KEY` | **Required** | `""` | Fernet key (`enc:v1:`) for encrypting customer addresses at rest. **Never regenerate if an encrypted DB already exists.** |
| `OPS_OPERATOR_USERNAME` | **Required** | `operator` | Operator login username for `/api/ops/*`. |
| `OPS_OPERATOR_PASSWORD_HASH` | **Required** | `""` | Salted `scrypt` hash of the operator password. |
| `OPS_SESSION_SECRET` | **Required** | `""` | Random secret (min 16 chars, recommended 32+ bytes) for HMAC-SHA256 session cookies. |
| `OPS_SESSION_TTL_SECONDS` | Optional | `28800` | Operator session lifetime in seconds (8 hours). |
| `OPS_COOKIE_SECURE` | Optional | `false` | Set `true` behind HTTPS in production; keep `false` for local HTTP. |
| `ENABLE_EVAL_ENDPOINTS` | Optional | `false` | Set `true` on judge deployments to enable unauthenticated `/api/eval/*` hooks. |
| `ENABLE_BACKGROUND_WORKER` | Optional | `false` | Set `true` to run periodic reminders and incremental NDR ingestion. |
| `DATABASE_PATH` | Optional | `<root>/data/dellivery.db` | Explicit SQLite path (e.g., `/data/dellivery.db` in Docker). |
| `TURSO_DATABASE_URL` | Optional (Required for serverless/Vercel) | `""` | Remote Turso Cloud libSQL URL (`libsql://...` or `https://...`). |
| `TURSO_AUTH_TOKEN` | Required if `TURSO_DATABASE_URL` is set | `""` | Authentication token for Turso Cloud libSQL. |
| `CORS_ALLOWED_ORIGINS` | Optional | `""` | Comma-separated explicit origins (e.g., `http://localhost:5173`). `*` is rejected. |
| `PORT` | Optional | `8000` | Listening port for Uvicorn in container startup. |
| `REQUIRE_PRODUCTION_CONFIG` | Optional | `false` | Set `true` in production so startup fails fast if required secrets are missing. |

---

## 2. Operator Credential & Secret Setup

Generate secrets locally without committing or logging them:

```bash
# 1. Generate a Fernet PII encryption key (only for a brand-new database)
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# 2. Generate a salted scrypt operator password hash
python -c "from app.auth import hash_operator_password; print(hash_operator_password('REPLACE_WITH_STRONG_PASSWORD'))"

# 3. Generate a 32-byte URL-safe session secret
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

---

## 3. Local Development Startup

```bash
# Terminal 1: Backend (single worker)
.venv\Scripts\uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1

# Terminal 2: Frontend dev server (proxies /api -> http://127.0.0.1:8000)
cd frontend && npm run dev
```

To run the production frontend bundle directly from FastAPI locally:

```bash
cd frontend && npm run build && cd ..
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

---

## 4. Production Docker Build & Local Container Startup

```bash
# Build multi-stage image (builds frontend/dist inside Node stage; excludes .env and local DBs)
docker build -t dellivery-ndr-rescue:local .

# Run container with persistent /data volume and env file
docker run -d \
  --name dellivery-ndr \
  -p 8000:8000 \
  -v dellivery_data:/data \
  --env-file .env \
  -e DATABASE_PATH=/data/dellivery.db \
  -e REQUIRE_PRODUCTION_CONFIG=true \
  dellivery-ndr-rescue:local
```

Verify health without requiring operator login:

```bash
curl -fsS http://127.0.0.1:8000/health
# Expected: {"status":"healthy"}
```

---

## 5. SQLite Persistence, Backup & Recovery (WAL-Safe)

SQLite runs with `PRAGMA journal_mode = WAL`, `PRAGMA busy_timeout = 5000`, and `PRAGMA foreign_keys = ON`. **Never copy a live `.db` file with `cp` while WAL is active** without also checkpointing/using the SQLite backup API, or transactions in `-wal` will be lost/corrupted.

### Safe Online Backup (Using Python `sqlite3.Connection.backup`)

```bash
python -c "
import sqlite3
src = sqlite3.connect('/data/dellivery.db')
dst = sqlite3.connect('/data/backups/dellivery-backup.db')
with dst:
    src.backup(dst)
dst.close()
src.close()
"
```

### Verify Backup Integrity

```bash
python -c "
import sqlite3
conn = sqlite3.connect('/data/backups/dellivery-backup.db')
print(conn.execute('PRAGMA integrity_check').fetchone()[0])
conn.close()
"
# Must output: ok
```

### Restoration Procedure

1. Stop the running single-process application/container so no writers hold `/data/dellivery.db`.
2. Remove stale `-wal` and `-shm` sidecar files if replacing the main database file (`dellivery.db-wal`, `dellivery.db-shm`).
3. Restore the verified backup file to `DATABASE_PATH` (e.g., `/data/dellivery.db`).
4. **Critical:** Ensure `PII_ENCRYPTION_KEY` in the restored environment is **identical** to the key used when the backup was created; otherwise stored `enc:v1:` customer addresses cannot be decrypted.
5. Start the container with `--workers 1`.

---

## 6. Evaluation Endpoints (Judge Mode)

- Set `ENABLE_EVAL_ENDPOINTS=true` for judge evaluation.
- `POST /api/eval/conversations` and `POST /api/eval/conversations/{id}/messages` remain unauthenticated and preserve the exact judge schema while `/api/ops/*` remains protected by operator authentication.
- Set `ENABLE_EVAL_ENDPOINTS=false` (default) outside evaluation to return `404`.

---

## 7. Troubleshooting & Security Limitations

- **`503 Operator authentication is not configured`**: Ensure `OPS_OPERATOR_USERNAME`, `OPS_OPERATOR_PASSWORD_HASH`, and `OPS_SESSION_SECRET` (≥ 16 chars) are set.
- **Startup fails with `Missing required production configuration`**: `REQUIRE_PRODUCTION_CONFIG=true` detected missing `PII_ENCRYPTION_KEY` or auth secrets.
- **Process-local state**: Session revocations (`_revoked_jtis`), login rate limits (`_login_failures`), and `BackgroundWorker` timers reset on container restart.
## 8. Remote Turso Cloud (libSQL) & Vercel Serverless Compatibility

- **Driver Architecture (`app/db_driver.py`):**
  - When `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are set, `app/database.py` routes all queries to Turso Cloud's traditional **libSQL** engine (`libsql-py` on Python ≤ 3.13 / Linux Docker / Vercel Python 3.12, with an automatic pure-Python `httpx` Hrana v2 `/v2/pipeline` fallback on Python 3.14).
  - When `TURSO_DATABASE_URL` is unset, local `sqlite3` (WAL + `busy_timeout=5000`) is used.
- **Safe SQLite → Turso Migration:**
  ```bash
  # Dry run (read-only inspection of source SQLite row counts)
  python -m scripts.migrate_sqlite_to_turso --dry-run

  # Live migration (opens source SQLite strictly read-only; verifies counts, FKs, timestamps)
  python -m scripts.migrate_sqlite_to_turso
  ```
- **Note:** Never print or commit `TURSO_AUTH_TOKEN`. Remote Turso integration requires a live Turso account/token and is marked **NOT VERIFIED** until executed against a live Turso database.
