# Turso (libSQL) Compatibility

## Driver Implementation (`app/db_driver.py`)
- **Primary Driver (Python <= 3.13 / Docker `python:3.12-slim`):** `LibsqlCompatConnection` wrapping `libsql-py==1.0.0`.
- **HTTP Fallback (Python 3.14 local / pure-Python):** `TursoHttpConnection` using Turso Hrana v2 `/v2/pipeline` `baton` streams:
  - Prepends `PRAGMA foreign_keys = ON` per stream.
  - Wraps write statements in `BEGIN` / `COMMIT` / `ROLLBACK` (`__exit__` rolls back on exceptions).
  - Raises `TursoAmbiguousWriteError` on post-dispatch transport/5xx/malformed errors and **never** retries writes.
  - Retries only pure read-only queries (`SELECT`/`PRAGMA`/`EXPLAIN`) outside active write transactions.

## Migration & Verification (`scripts/migrate_sqlite_to_turso.py`)
- Covers all 14 persistent tables (`conversations`, `messages`, `opt_outs`, `pending_reattempts`, `ndr_records`, `ingestion_state`, `reminders`, `shipment_events`, `idempotency_keys`, `revoked_sessions`, `login_attempts`, `outbox_jobs`, `conversation_locks`, `tms_rate_limit_slots`).
- Source SQLite is opened strictly read-only (`?mode=ro`).
- Fails by default on non-empty targets; `--resume` verifies SHA-256 row digests before inserting missing rows.
- **Rollback Procedure:** Original local SQLite is never modified during migration; rolling back to SQLite simply unsets `TURSO_DATABASE_URL` and points `DATABASE_PATH` to the preserved SQLite file.
- **Live Verification Status:** **NOT VERIFIED** against Turso Cloud (mocked Hrana + local SQLite only).
