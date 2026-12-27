# Database Migration Guide (SQLite -> Turso Cloud libSQL)

## Safety Guarantees (`scripts/migrate_sqlite_to_turso.py`)
- Source SQLite is opened strictly read-only (`?mode=ro`); never modified.
- Fails fast by default if the target database is non-empty (`resume=False`).
- `--resume` verifies every existing target row's SHA-256 digest against the source by primary key and inserts only missing rows in batches.
- Verifies exact row counts, deterministic SHA-256 table hashes, foreign-key integrity, `reminders.conversation_id` uniqueness, and `sqlite_sequence` alignment.

## Commands
- **Dry run (inspect counts & hashes without writing):**
  `.\.venv\Scripts\python.exe scripts/migrate_sqlite_to_turso.py --dry-run`
- **Live migration (once `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are configured):**
  `.\.venv\Scripts\python.exe scripts/migrate_sqlite_to_turso.py`
- **Safe resume after interruption:**
  `.\.venv\Scripts\python.exe scripts/migrate_sqlite_to_turso.py --resume`

> Note: Live SQLite-to-Turso migration has **not** been executed against Turso Cloud in this environment.
