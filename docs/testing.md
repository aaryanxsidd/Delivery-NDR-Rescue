# Testing & Verification Guide

## Commands (PowerShell)
- **Backend tests:** `.\.venv\Scripts\python.exe -m pytest -v`
- **Dependency check:** `.\.venv\Scripts\python.exe -m pip check`
- **Frontend Node tests:** `node --test frontend/src/idempotency.test.mjs`
- **Frontend build:** `Push-Location frontend; npm run build; Pop-Location`
- **Offline evaluation harness (300 conversations):**
  `$env:PYTHONPATH="."; .\.venv\Scripts\python.exe scripts/evaluate_agent.py`

## Test Scope Distinction
- **Local SQLite tests:** Core DB, PII encryption/redaction, operations API, auth/CSRF, customer chat, brand policy, and serverless state persistence tests run against isolated temporary SQLite DBs.
- **Mocked / Simulated tests:** `TursoHttpConnection` tests use `httpx.MockTransport` with per-baton SQLite backing; `LibsqlCompatConnection` uses a mocked `_libsql` module locally (Python 3.14.4), while `libsql-py==1.0.0` wheel installation was verified in `python:3.12-slim` Docker.
- **Live Turso Cloud:** **NOT VERIFIED** (requires provisioned `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN`).
