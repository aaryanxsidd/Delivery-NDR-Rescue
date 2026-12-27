import argparse
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from app import database
from app.db_driver import is_turso_configured


TABLES_IN_ORDER = [
    ("conversations", "conversation_id", [
        "conversation_id", "awb", "created_at", "agent_state",
        "agent_address", "human_takeover", "resolution_status",
        "language", "reattempt_date", "reattempt_slot", "resolved_at", "brand",
        "tms_api_key_encrypted",
    ]),
    ("messages", "id", ["id", "conversation_id", "sender", "message_text", "created_at"]),
    ("opt_outs", "awb", ["awb", "created_at"]),
    ("pending_reattempts", "conversation_id", [
        "conversation_id", "awb", "reattempt_date", "reattempt_slot", "created_at",
    ]),
    ("ndr_records", "ndr_id", [
        "ndr_id", "awb", "brand", "reason_code", "courier_remark",
        "attempt_no", "attempted_at", "payment_mode", "cod_amount",
        "city", "pincode", "preferred_language", "status", "ingested_at",
    ]),
    ("ingestion_state", "key", ["key", "value", "updated_at"]),
    ("reminders", "id", [
        "id", "conversation_id", "awb", "status", "channel", "language",
        "scheduled_for", "generated_at", "delivered_at", "escalated_at",
        "reminder_text", "created_at",
    ]),
    ("shipment_events", "id", [
        "id", "awb", "event_type", "actor", "detail", "metadata_json", "created_at",
    ]),
    ("idempotency_keys", "idempotency_key", [
        "idempotency_key", "awb", "operation", "response_json", "created_at",
    ]),
    ("revoked_sessions", "jti", ["jti", "expires_at"]),
    ("login_attempts", "ip", ["ip", "attempts_json", "updated_at"]),
    ("outbox_jobs", "job_id", [
        "job_id", "job_type", "dedupe_key", "conversation_id", "awb",
        "payload_json", "status", "attempts", "max_attempts", "run_after",
        "lease_owner", "lease_expires_at", "last_error", "created_at", "updated_at",
    ]),
    ("conversation_locks", "conversation_id", ["conversation_id", "owner_id", "expires_at"]),
    ("tms_rate_limit_slots", "id", ["id", "ts"]),
    ("eval_rate_limit_slots", "id", ["id", "client_key", "ts"]),
]

AUTOINCREMENT_TABLES = ("messages", "reminders", "shipment_events")


def _encode_value_for_hash(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        return {"__blob_hex__": bytes(value).hex()}
    return value


def _row_digest(row_tuple: tuple[Any, ...]) -> str:
    payload = json.dumps(
        [_encode_value_for_hash(v) for v in row_tuple],
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _table_digest(rows: list[tuple[Any, ...]]) -> str:
    hasher = hashlib.sha256()
    for row_tuple in rows:
        hasher.update(_row_digest(row_tuple).encode("ascii"))
        hasher.update(b"\n")
    return hasher.hexdigest()


def open_source_readonly(source_path: Path) -> sqlite3.Connection:
    """Open the source SQLite database strictly read-only so it can never be modified."""
    resolved = source_path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Source SQLite database not found: {resolved}")
    uri = f"{resolved.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_target_schema(target_conn):
    """Create all required tables and indexes on the target libSQL/Turso database."""
    target_conn.execute("PRAGMA foreign_keys = ON")
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            conversation_id TEXT PRIMARY KEY,
            awb TEXT NOT NULL,
            created_at TEXT NOT NULL,
            agent_state TEXT NOT NULL DEFAULT 'idle',
            agent_address TEXT,
            human_takeover INTEGER NOT NULL DEFAULT 0,
            resolution_status TEXT NOT NULL DEFAULT 'open',
            language TEXT NOT NULL DEFAULT 'en',
            reattempt_date TEXT,
            reattempt_slot TEXT,
            resolved_at TEXT,
            brand TEXT,
            tms_api_key_encrypted TEXT
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            sender TEXT NOT NULL,
            message_text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(conversation_id)
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS opt_outs (
            awb TEXT PRIMARY KEY,
            created_at TEXT NOT NULL
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS pending_reattempts (
            conversation_id TEXT PRIMARY KEY,
            awb TEXT NOT NULL,
            reattempt_date TEXT NOT NULL,
            reattempt_slot TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(conversation_id) ON DELETE CASCADE
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS ndr_records (
            ndr_id TEXT PRIMARY KEY,
            awb TEXT NOT NULL,
            brand TEXT,
            reason_code TEXT,
            courier_remark TEXT,
            attempt_no INTEGER,
            attempted_at TEXT,
            payment_mode TEXT,
            cod_amount REAL,
            city TEXT,
            pincode TEXT,
            preferred_language TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            ingested_at TEXT NOT NULL
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS ingestion_state (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT NOT NULL
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL UNIQUE,
            awb TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled',
            channel TEXT NOT NULL DEFAULT 'web_chat',
            language TEXT NOT NULL DEFAULT 'en',
            scheduled_for TEXT NOT NULL,
            generated_at TEXT,
            delivered_at TEXT,
            escalated_at TEXT,
            reminder_text TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(conversation_id) ON DELETE CASCADE
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS shipment_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            awb TEXT NOT NULL,
            event_type TEXT NOT NULL,
            actor TEXT NOT NULL,
            detail TEXT NOT NULL,
            metadata_json TEXT,
            created_at TEXT NOT NULL
        )
    """)
    target_conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_shipment_events_awb
        ON shipment_events(awb, id)
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS idempotency_keys (
            idempotency_key TEXT PRIMARY KEY,
            awb TEXT NOT NULL,
            operation TEXT NOT NULL,
            response_json TEXT,
            created_at TEXT NOT NULL
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS revoked_sessions (
            jti TEXT PRIMARY KEY,
            expires_at INTEGER NOT NULL
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS login_attempts (
            ip TEXT PRIMARY KEY,
            attempts_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS outbox_jobs (
            job_id TEXT PRIMARY KEY,
            job_type TEXT NOT NULL,
            dedupe_key TEXT NOT NULL UNIQUE,
            conversation_id TEXT,
            awb TEXT,
            payload_json TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 3,
            run_after TEXT NOT NULL,
            lease_owner TEXT,
            lease_expires_at TEXT,
            last_error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    target_conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_outbox_jobs_due
        ON outbox_jobs(status, run_after)
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS conversation_locks (
            conversation_id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS tms_rate_limit_slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL
        )
    """)
    target_conn.execute("""
        CREATE TABLE IF NOT EXISTS eval_rate_limit_slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_key TEXT NOT NULL,
            ts REAL NOT NULL
        )
    """)


def _check_target_non_empty(target_conn) -> dict[str, int]:
    existing_counts: dict[str, int] = {}
    for table, _, _ in TABLES_IN_ORDER:
        exists = target_conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        if not exists:
            existing_counts[table] = 0
            continue
        cnt = target_conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()["cnt"]
        existing_counts[table] = int(cnt)
    return existing_counts


def migrate_sqlite_to_target(
    source_path: Path,
    target_conn,
    dry_run: bool = False,
    resume: bool = False,
    batch_size: int = 200,
) -> dict:
    """
    Safely copy all tables from a read-only SQLite DB into target Turso/libSQL.

    - Never modifies the source SQLite database.
    - Fails by default if the target database contains any existing rows.
    - In `resume=True` mode, verifies existing target rows match source hashes
      by primary key and inserts only missing rows (never silently skipping conflicts).
    - Verifies exact row counts, deterministic SHA-256 content hashes, foreign
      keys, unique constraints, and AUTOINCREMENT sequence values.
    """
    source_conn = open_source_readonly(source_path)
    try:
        source_cols_by_table: dict[str, list[str]] = {}
        source_counts: dict[str, int] = {}
        source_rows: dict[str, list[tuple[Any, ...]]] = {}
        source_hashes: dict[str, str] = {}

        for table, pk_col, expected_cols in TABLES_IN_ORDER:
            existing_tbl = source_conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if not existing_tbl:
                source_cols_by_table[table] = []
                source_counts[table] = 0
                source_rows[table] = []
                source_hashes[table] = _table_digest([])
                continue

            actual_cols = {
                r["name"]
                for r in source_conn.execute(f"PRAGMA table_info({table})").fetchall()
            }
            cols = [c for c in expected_cols if c in actual_cols]
            source_cols_by_table[table] = cols

            col_sql = ", ".join(cols)
            rows = source_conn.execute(
                f"SELECT {col_sql} FROM {table} ORDER BY {pk_col} ASC"
            ).fetchall()
            tuples = [tuple(row[c] for c in cols) for row in rows]
            source_rows[table] = tuples
            source_counts[table] = len(tuples)
            source_hashes[table] = _table_digest(tuples)

        if dry_run:
            return {
                "dry_run": True,
                "migrated": False,
                "source_counts": source_counts,
                "source_hashes": source_hashes,
            }

        ensure_target_schema(target_conn)

        existing_counts = _check_target_non_empty(target_conn)
        non_empty = {k: v for k, v in existing_counts.items() if v > 0}
        if non_empty and not resume:
            raise RuntimeError(
                f"Target database is non-empty ({non_empty}). Refusing to overwrite; pass resume=True to safely resume."
            )

        for table, pk_col, _ in TABLES_IN_ORDER:
            cols = source_cols_by_table[table]
            rows = source_rows[table]
            if not cols or not rows:
                continue

            col_sql = ", ".join(cols)
            pk_idx = cols.index(pk_col)

            rows_to_insert = rows
            if resume and existing_counts.get(table, 0) > 0:
                tgt_rows = target_conn.execute(
                    f"SELECT {col_sql} FROM {table} ORDER BY {pk_col} ASC"
                ).fetchall()
                tgt_by_pk = {
                    row[pk_col]: tuple(row[c] for c in cols) for row in tgt_rows
                }
                pending: list[tuple[Any, ...]] = []
                for row_tuple in rows:
                    pk_val = row_tuple[pk_idx]
                    if pk_val in tgt_by_pk:
                        if _row_digest(tgt_by_pk[pk_val]) != _row_digest(row_tuple):
                            raise RuntimeError(
                                f"Conflict detected during resume on {table} (pk={pk_val!r}): target row differs from source"
                            )
                    else:
                        pending.append(row_tuple)
                rows_to_insert = pending

            if not rows_to_insert:
                continue

            placeholders = ", ".join("?" for _ in cols)
            sql = f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})"
            for start in range(0, len(rows_to_insert), batch_size):
                chunk = rows_to_insert[start:start + batch_size]
                target_conn.executemany(sql, chunk)

        # Verify exact row counts and deterministic content hashes
        target_counts: dict[str, int] = {}
        target_hashes: dict[str, str] = {}
        for table, pk_col, _ in TABLES_IN_ORDER:
            cols = source_cols_by_table[table]
            cnt_row = target_conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
            target_counts[table] = int(cnt_row["cnt"]) if cnt_row else 0
            if target_counts[table] != source_counts[table]:
                raise RuntimeError(
                    f"Row count mismatch on {table}: source={source_counts[table]} target={target_counts[table]}"
                )
            if cols and target_counts[table] > 0:
                col_sql = ", ".join(cols)
                tgt_rows = target_conn.execute(
                    f"SELECT {col_sql} FROM {table} ORDER BY {pk_col} ASC"
                ).fetchall()
                tgt_tuples = [tuple(r[c] for c in cols) for r in tgt_rows]
            else:
                tgt_tuples = []
            target_hashes[table] = _table_digest(tgt_tuples)
            if target_hashes[table] != source_hashes[table]:
                raise RuntimeError(f"Record content hash mismatch on {table}")

        # Verify foreign-key integrity
        orphan_msgs = target_conn.execute("""
            SELECT COUNT(*) AS cnt FROM messages m
            LEFT JOIN conversations c ON c.conversation_id = m.conversation_id
            WHERE c.conversation_id IS NULL
        """).fetchone()["cnt"]
        orphan_reattempts = target_conn.execute("""
            SELECT COUNT(*) AS cnt FROM pending_reattempts p
            LEFT JOIN conversations c ON c.conversation_id = p.conversation_id
            WHERE c.conversation_id IS NULL
        """).fetchone()["cnt"]
        orphan_reminders = target_conn.execute("""
            SELECT COUNT(*) AS cnt FROM reminders r
            LEFT JOIN conversations c ON c.conversation_id = r.conversation_id
            WHERE c.conversation_id IS NULL
        """).fetchone()["cnt"]

        if orphan_msgs or orphan_reattempts or orphan_reminders:
            raise RuntimeError(
                f"Foreign-key verification failed: orphans messages={orphan_msgs}, "
                f"reattempts={orphan_reattempts}, reminders={orphan_reminders}"
            )

        # Verify unique constraints (reminders.conversation_id)
        rem_stats = target_conn.execute(
            "SELECT COUNT(*) AS total, COUNT(DISTINCT conversation_id) AS uniq FROM reminders"
        ).fetchone()
        if rem_stats and rem_stats["total"] != rem_stats["uniq"]:
            raise RuntimeError("Unique constraint verification failed on reminders.conversation_id")

        # Verify / align AUTOINCREMENT sequence state
        seq_exists = target_conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
        ).fetchone()
        sequence_status: dict[str, int] = {}
        for tbl in AUTOINCREMENT_TABLES:
            max_row = target_conn.execute(
                f"SELECT COALESCE(MAX(id), 0) AS max_id FROM {tbl}"
            ).fetchone()
            max_id = int(max_row["max_id"]) if max_row else 0
            if seq_exists and max_id > 0:
                seq_row = target_conn.execute(
                    "SELECT seq FROM sqlite_sequence WHERE name = ?", (tbl,)
                ).fetchone()
                cur_seq = int(seq_row["seq"]) if seq_row else 0
                if cur_seq < max_id:
                    if seq_row is None:
                        target_conn.execute(
                            "INSERT INTO sqlite_sequence(name, seq) VALUES (?, ?)",
                            (tbl, max_id),
                        )
                    else:
                        target_conn.execute(
                            "UPDATE sqlite_sequence SET seq = ? WHERE name = ?",
                            (max_id, tbl),
                        )
                    cur_seq = max_id
                sequence_status[tbl] = cur_seq
            else:
                sequence_status[tbl] = max_id

        return {
            "dry_run": False,
            "migrated": True,
            "resumed": resume,
            "source_counts": source_counts,
            "target_counts": target_counts,
            "table_hashes": target_hashes,
            "orphans": 0,
            "sequences": sequence_status,
            "verified": True,
        }
    finally:
        source_conn.close()


def main():
    parser = argparse.ArgumentParser(description="Safely migrate local SQLite DB to Turso Cloud (libSQL).")
    parser.add_argument(
        "--source",
        type=Path,
        default=database.DEFAULT_DATABASE_PATH,
        help="Path to local SQLite database (opened read-only).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect source row counts and hashes without writing to Turso.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Safely resume into a partially migrated target after verifying existing rows.",
    )
    args = parser.parse_args()

    if not args.dry_run and not is_turso_configured():
        raise SystemExit(
            "TURSO_DATABASE_URL and TURSO_AUTH_TOKEN must be set to run live migration (or use --dry-run)."
        )

    if args.dry_run:
        res = migrate_sqlite_to_target(args.source, target_conn=None, dry_run=True)
        print("DRY_RUN:", json.dumps(res, sort_keys=True))
        return

    with database.get_connection() as target_conn:
        res = migrate_sqlite_to_target(
            args.source,
            target_conn=target_conn,
            dry_run=False,
            resume=args.resume,
        )
        print("MIGRATION_VERIFIED:", json.dumps(res, sort_keys=True))


if __name__ == "__main__":
    main()
