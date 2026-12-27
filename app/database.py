
import logging
import sqlite3
import json
import threading

from pathlib import Path
from datetime import datetime, timezone

import httpx

from app.config import settings
from app.db_driver import open_connection
from app.services.pii_protection import (
    ENCRYPTED_PREFIX,
    encrypt_address,
    decrypt_address,
    encrypt_secret,
    decrypt_secret,
    redact_message,
)


logger = logging.getLogger(__name__)

# Project root / data / dellivery.db (or explicit DATABASE_PATH from config)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATABASE_PATH = PROJECT_ROOT / "data" / "dellivery.db"
DATABASE_PATH = (
    Path(settings.DATABASE_PATH)
    if settings.DATABASE_PATH
    else DEFAULT_DATABASE_PATH
)

_db_init_lock = threading.Lock()
_db_initialized = False
_db_init_error_category: str | None = None


class DatabaseUnavailableError(RuntimeError):
    """Raised when the database cannot be initialized or reached."""

    def __init__(self, error_category: str):
        self.error_category = error_category
        super().__init__(f"Database temporarily unavailable ({error_category})")


def _sanitize_db_error_category(exc: Exception) -> str:
    if isinstance(exc, DatabaseUnavailableError):
        return exc.error_category
    if isinstance(exc, httpx.ConnectTimeout):
        return "connect_timeout"
    if isinstance(exc, httpx.ConnectError):
        cause = getattr(exc, "__cause__", None) or exc
        err_no = getattr(cause, "errno", None)
        if err_no == 16 or "Device or resource busy" in str(exc):
            return "connect_error_ebusy"
        return "connect_error"
    if isinstance(exc, httpx.TimeoutException):
        return "http_timeout"
    if isinstance(exc, sqlite3.OperationalError):
        msg = str(exc)
        if "Device or resource busy" in msg or "os error 16" in msg:
            return "operational_error_ebusy"
        return "operational_error"
    if isinstance(exc, OSError):
        if exc.errno == 30:
            return "filesystem_read_only"
        if exc.errno == 16:
            return "os_error_ebusy"
        return "os_error"
    if isinstance(exc, RuntimeError):
        return "configuration_error"
    return type(exc).__name__


def get_db_status() -> dict[str, str | None]:
    """Return sanitized database availability status without exposing secrets or URLs."""
    return {
        "status": "available" if _db_initialized else "unavailable",
        "error_category": None if _db_initialized else _db_init_error_category,
    }


def reset_db_init_state():
    """Reset cached DB initialization state (used when switching DB paths in tests)."""
    global _db_initialized, _db_init_error_category
    with _db_init_lock:
        _db_initialized = False
        _db_init_error_category = None


def get_database_path() -> Path:
    """Resolve the active SQLite database path safely."""
    path = Path(DATABASE_PATH)
    return path


def _open_raw_connection():
    return open_connection(get_database_path())


def get_connection():
    """Create a connection to either remote Turso (libSQL) or local SQLite."""
    ensure_db_initialized()
    try:
        return _open_raw_connection()
    except (httpx.ConnectError, httpx.TimeoutException, OSError) as exc:
        raise DatabaseUnavailableError(_sanitize_db_error_category(exc)) from exc


def ensure_db_initialized(force: bool = False) -> bool:
    """Thread-safe lazy database initialization; raises DatabaseUnavailableError on failure."""
    global _db_initialized, _db_init_error_category
    if _db_initialized and not force:
        return True
    with _db_init_lock:
        if _db_initialized and not force:
            return True
        try:
            _run_init_db()
            _db_initialized = True
            _db_init_error_category = None
            return True
        except Exception as exc:
            _db_initialized = False
            _db_init_error_category = _sanitize_db_error_category(exc)
            logger.error(
                "Database initialization failed (%s)",
                _db_init_error_category,
            )
            raise DatabaseUnavailableError(_db_init_error_category) from exc


def try_init_db() -> bool:
    """Attempt DB initialization during startup without crashing the ASGI lifespan."""
    try:
        return ensure_db_initialized(force=True)
    except DatabaseUnavailableError:
        return False


def init_db():
    """Create database tables and migrate existing databases."""
    ensure_db_initialized(force=True)


def _run_init_db():
    """Execute schema creation and idempotent migrations."""

    with _open_raw_connection() as connection:

        connection.execute("""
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
                resolved_at TEXT
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                message_text TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(conversation_id)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS opt_outs (
                awb TEXT PRIMARY KEY,
                created_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS pending_reattempts (
                conversation_id TEXT PRIMARY KEY,
                awb TEXT NOT NULL,
                reattempt_date TEXT NOT NULL,
                reattempt_slot TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(conversation_id)
                    ON DELETE CASCADE
            )
        """)

        connection.execute("""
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

        connection.execute("""
            CREATE TABLE IF NOT EXISTS ingestion_state (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at TEXT NOT NULL
            )
        """)

        connection.execute("""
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
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(conversation_id)
                    ON DELETE CASCADE
            )
        """)

        connection.execute("""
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

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_shipment_events_awb
            ON shipment_events(awb, id)
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS idempotency_keys (
                idempotency_key TEXT PRIMARY KEY,
                awb TEXT NOT NULL,
                operation TEXT NOT NULL,
                response_json TEXT,
                created_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS revoked_sessions (
                jti TEXT PRIMARY KEY,
                expires_at INTEGER NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS login_attempts (
                ip TEXT PRIMARY KEY,
                attempts_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        connection.execute("""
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
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_outbox_jobs_due
            ON outbox_jobs(status, run_after)
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS conversation_locks (
                conversation_id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                expires_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS tms_rate_limit_slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS eval_rate_limit_slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_key TEXT NOT NULL,
                ts REAL NOT NULL
            )
        """)

        # Migrate existing databases safely.
        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(conversations)"
            ).fetchall()
        }

        if "agent_state" not in columns:
            connection.execute("""
                ALTER TABLE conversations
                ADD COLUMN agent_state TEXT NOT NULL DEFAULT 'idle'
            """)

        if "agent_address" not in columns:
            connection.execute("""
                ALTER TABLE conversations
                ADD COLUMN agent_address TEXT
            """)

        if "human_takeover" not in columns:
            connection.execute("""
                ALTER TABLE conversations
                ADD COLUMN human_takeover INTEGER NOT NULL DEFAULT 0
            """)

        if "tms_api_key_encrypted" not in columns:
            connection.execute("""
                ALTER TABLE conversations
                ADD COLUMN tms_api_key_encrypted TEXT
            """)

        if "resolution_status" not in columns:
            connection.execute("""
                ALTER TABLE conversations
                ADD COLUMN resolution_status TEXT NOT NULL DEFAULT 'open'
            """)

        if "language" not in columns:
            connection.execute("""
                ALTER TABLE conversations
                ADD COLUMN language TEXT NOT NULL DEFAULT 'en'
            """)

        if "reattempt_date" not in columns:
            connection.execute("""
                ALTER TABLE conversations
                ADD COLUMN reattempt_date TEXT
            """)

        if "reattempt_slot" not in columns:
            connection.execute("""
                ALTER TABLE conversations
                ADD COLUMN reattempt_slot TEXT
            """)

        if "resolved_at" not in columns:
            connection.execute("""
                ALTER TABLE conversations
                ADD COLUMN resolved_at TEXT
            """)

        if "brand" not in columns:
            connection.execute("""
                ALTER TABLE conversations
                ADD COLUMN brand TEXT
            """)

        # Protect existing customer data during database initialization.
        address_rows = connection.execute(
            """
            SELECT conversation_id, agent_address
            FROM conversations
            WHERE agent_address IS NOT NULL
            """
        ).fetchall()

        for row in address_rows:
            stored_address = row["agent_address"]

            if not stored_address.startswith(ENCRYPTED_PREFIX):
                address = json.loads(stored_address)
                encrypted_address = encrypt_address(address)

                connection.execute(
                    """
                    UPDATE conversations
                    SET agent_address = ?
                    WHERE conversation_id = ?
                    """,
                    (encrypted_address, row["conversation_id"])
                )

        message_rows = connection.execute(
            "SELECT id, message_text FROM messages"
        ).fetchall()

        for row in message_rows:
            redacted = redact_message(row["message_text"])

            if redacted != row["message_text"]:
                connection.execute(
                    "UPDATE messages SET message_text = ? WHERE id = ?",
                    (redacted, row["id"])
                )


def create_conversation(
    conversation_id: str,
    awb: str,
    brand: str | None = None,
    tms_api_key: str | None = None,
):
    """Save a new conversation."""
    encrypted_key = encrypt_secret(tms_api_key) if tms_api_key else None

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO conversations (
                conversation_id,
                awb,
                created_at,
                agent_state,
                agent_address,
                human_takeover,
                resolution_status,
                brand,
                tms_api_key_encrypted
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                conversation_id,
                awb,
                datetime.now(timezone.utc).isoformat(),
                "idle",
                encrypt_address({
                    "line1": None,
                    "landmark": None,
                    "city": None,
                    "pincode": None
                }),
                0,
                "open",
                brand,
                encrypted_key,
            )
        )


def get_brand_for_awb(awb: str) -> str | None:
    """Resolve the brand associated with an AWB from NDR records or conversations."""
    with get_connection() as connection:
        ndr_row = connection.execute(
            """
            SELECT brand FROM ndr_records
            WHERE awb = ? AND brand IS NOT NULL AND TRIM(brand) != ''
            ORDER BY ingested_at DESC
            LIMIT 1
            """,
            (awb,),
        ).fetchone()
        if ndr_row and ndr_row["brand"]:
            return ndr_row["brand"]

        conv_row = connection.execute(
            """
            SELECT brand FROM conversations
            WHERE awb = ? AND brand IS NOT NULL AND TRIM(brand) != ''
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (awb,),
        ).fetchone()
        if conv_row and conv_row["brand"]:
            return conv_row["brand"]
    return None


def get_conversation(conversation_id: str):
    """Retrieve a conversation by its ID."""

    with get_connection() as connection:
        result = connection.execute(
            """
            SELECT * FROM conversations
            WHERE conversation_id = ?
            """,
            (conversation_id,)
        ).fetchone()

        if not result:
            return None

        conversation = dict(result)
        conversation.pop("tms_api_key_encrypted", None)

        conversation["agent_address"] = decrypt_address(
            conversation.get("agent_address")
        )

        conversation["human_takeover"] = bool(
            conversation["human_takeover"]
        )

        return conversation


def list_conversations(
    status: str | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0
):
    """List conversations with optional filtering and pagination."""

    query = """
        SELECT
            c.conversation_id,
            c.awb,
            c.created_at,
            c.agent_state,
            c.human_takeover,
            c.resolution_status,
            (
                SELECT m.message_text
                FROM messages m
                WHERE m.conversation_id = c.conversation_id
                ORDER BY m.id DESC
                LIMIT 1
            ) AS last_message,
            (
                SELECT m.created_at
                FROM messages m
                WHERE m.conversation_id = c.conversation_id
                ORDER BY m.id DESC
                LIMIT 1
            ) AS last_message_at
        FROM conversations c
        WHERE 1 = 1
    """

    params = []

    if status:
        query += " AND c.resolution_status = ?"
        params.append(status)

    if search:
        query += """
            AND (
                c.awb LIKE ?
                OR c.conversation_id LIKE ?
            )
        """
        search_pattern = f"%{search}%"
        params.extend([search_pattern, search_pattern])

    query += """
        ORDER BY c.created_at DESC
        LIMIT ? OFFSET ?
    """

    params.extend([limit, offset])

    with get_connection() as connection:
        results = connection.execute(
            query,
            params
        ).fetchall()

        return [
            {
                **dict(row),
                "human_takeover": bool(row["human_takeover"])
            }
            for row in results
        ]


def update_agent_state(
    conversation_id: str,
    agent_state: str,
    agent_address: dict,
    language: str = "en",
    reattempt_date: str | None = None,
    reattempt_slot: str | None = None,
):
    """Persist the agent's current state, language, reattempt draft, and address."""

    with get_connection() as connection:
        connection.execute(
            """
            UPDATE conversations
            SET agent_state = ?,
                agent_address = ?,
                language = ?,
                reattempt_date = ?,
                reattempt_slot = ?
            WHERE conversation_id = ?
            """,
            (
                agent_state,
                encrypt_address(agent_address),
                language,
                reattempt_date,
                reattempt_slot,
                conversation_id
            )
        )


def set_human_takeover(
    conversation_id: str,
    enabled: bool
):
    """Enable or release human takeover."""

    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE conversations
            SET human_takeover = ?
            WHERE conversation_id = ?
            """,
            (int(enabled), conversation_id)
        )

        return cursor.rowcount > 0


def update_resolution_status(
    conversation_id: str,
    status: str
):
    """Update the operational resolution status."""

    allowed_statuses = {
        "open",
        "awaiting_action",
        "resolved"
    }

    if status not in allowed_statuses:
        raise ValueError("Invalid resolution status")

    resolved_at = (
        datetime.now(timezone.utc).isoformat()
        if status == "resolved"
        else None
    )

    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE conversations
            SET resolution_status = ?,
                resolved_at = ?
            WHERE conversation_id = ?
            """,
            (status, resolved_at, conversation_id)
        )

        return cursor.rowcount > 0


def get_dashboard_metrics():
    """Calculate basic operational metrics from local data."""

    with get_connection() as connection:
        result = connection.execute("""
            SELECT
                COUNT(*) AS total_conversations,

                SUM(
                    CASE
                        WHEN resolution_status = 'resolved'
                        THEN 1 ELSE 0
                    END
                ) AS resolved_conversations,

                SUM(
                    CASE
                        WHEN resolution_status = 'awaiting_action'
                        THEN 1 ELSE 0
                    END
                ) AS awaiting_action,

                SUM(
                    CASE
                        WHEN human_takeover = 1
                        THEN 1 ELSE 0
                    END
                ) AS human_takeovers

            FROM conversations
        """).fetchone()

        return {
            "total_conversations": result["total_conversations"] or 0,
            "resolved_conversations": result["resolved_conversations"] or 0,
            "awaiting_action": result["awaiting_action"] or 0,
            "human_takeovers": result["human_takeovers"] or 0
        }


def get_analytics_metrics() -> dict:
    """Compute real, verifiable operational analytics from SQLite tables."""

    with get_connection() as connection:
        convo_row = connection.execute("""
            SELECT
                COUNT(*) AS total_contacted,
                SUM(CASE WHEN resolution_status = 'resolved' THEN 1 ELSE 0 END) AS resolved,
                SUM(CASE WHEN resolution_status = 'awaiting_action' THEN 1 ELSE 0 END) AS awaiting_action,
                SUM(CASE WHEN resolution_status = 'open' THEN 1 ELSE 0 END) AS open_conversations,
                SUM(CASE WHEN human_takeover = 1 THEN 1 ELSE 0 END) AS human_takeovers
            FROM conversations
        """).fetchone()

        total_contacted = convo_row["total_contacted"] or 0
        resolved = convo_row["resolved"] or 0
        awaiting_action = convo_row["awaiting_action"] or 0
        open_conversations = convo_row["open_conversations"] or 0
        human_takeovers = convo_row["human_takeovers"] or 0

        # Resolution time in minutes for conversations with both created_at and resolved_at.
        res_rows = connection.execute("""
            SELECT created_at, resolved_at
            FROM conversations
            WHERE resolution_status = 'resolved'
              AND resolved_at IS NOT NULL
              AND created_at IS NOT NULL
        """).fetchall()

        durations_minutes = []
        for row in res_rows:
            try:
                start = datetime.fromisoformat(row["created_at"])
                end = datetime.fromisoformat(row["resolved_at"])
                diff_min = max(0.0, (end - start).total_seconds() / 60.0)
                durations_minutes.append(diff_min)
            except ValueError:
                continue

        durations_minutes.sort()
        avg_res_min = (
            round(sum(durations_minutes) / len(durations_minutes), 1)
            if durations_minutes
            else None
        )
        if durations_minutes:
            mid = len(durations_minutes) // 2
            if len(durations_minutes) % 2 == 1:
                med_res_min = round(durations_minutes[mid], 1)
            else:
                med_res_min = round(
                    (durations_minutes[mid - 1] + durations_minutes[mid]) / 2.0,
                    1,
                )
        else:
            med_res_min = None

        # Distinct AWBs rescued via verified reattempt, address update, or prepaid conversion.
        rescued_row = connection.execute("""
            SELECT COUNT(DISTINCT awb) AS cnt
            FROM shipment_events
            WHERE event_type IN (
                'reattempt_scheduled',
                'address_updated',
                'address_update_completed',
                'prepaid_converted',
                'prepaid_completed'
            )
        """).fetchone()
        rescued_shipments = rescued_row["cnt"] or 0

        rto_row = connection.execute("""
            SELECT COUNT(DISTINCT awb) AS cnt
            FROM shipment_events
            WHERE event_type IN ('rto_marked', 'rto_completed')
        """).fetchone()
        rto_confirmed = rto_row["cnt"] or 0

        opt_out_row = connection.execute(
            "SELECT COUNT(*) AS cnt FROM opt_outs"
        ).fetchone()
        opted_out = opt_out_row["cnt"] or 0

        # Outcome breakdown using COUNT(DISTINCT awb) across paired event types.
        def _distinct_awb_count(event_types: tuple[str, ...]) -> int:
            placeholders = ",".join("?" for _ in event_types)
            row = connection.execute(
                f"""
                SELECT COUNT(DISTINCT awb) AS cnt
                FROM shipment_events
                WHERE event_type IN ({placeholders})
                """,
                event_types,
            ).fetchone()
            return row["cnt"] if row and row["cnt"] else 0

        outcome_breakdown = [
            {
                "name": "Reattempt",
                "count": _distinct_awb_count(("reattempt_scheduled",)),
            },
            {
                "name": "Address Updated",
                "count": _distinct_awb_count(
                    ("address_updated", "address_update_completed")
                ),
            },
            {
                "name": "Prepaid",
                "count": _distinct_awb_count(
                    ("prepaid_converted", "prepaid_completed")
                ),
            },
            {
                "name": "RTO Confirmed",
                "count": _distinct_awb_count(("rto_marked", "rto_completed")),
            },
            {
                "name": "Opted Out",
                "count": opted_out,
            },
            {
                "name": "Closed Politely",
                "count": _distinct_awb_count(("close_politely_completed",)),
            },
        ]

        language_rows = connection.execute("""
            SELECT language, COUNT(*) AS cnt
            FROM conversations
            GROUP BY language
            ORDER BY cnt DESC
        """).fetchall()
        language_breakdown = [
            {"language": row["language"] or "en", "count": row["cnt"]}
            for row in language_rows
        ]

        recent_rows = connection.execute("""
            SELECT id, awb, event_type, actor, detail, created_at
            FROM shipment_events
            ORDER BY id DESC
            LIMIT 10
        """).fetchall()
        recent_events = [dict(row) for row in recent_rows]

        # Denominator uses distinct AWBs across conversations and shipment_events
        # so numerator and denominator represent the same shipment population.
        pop_row = connection.execute("""
            SELECT COUNT(DISTINCT awb) AS cnt
            FROM (
                SELECT awb FROM conversations
                UNION
                SELECT awb FROM shipment_events
            )
        """).fetchone()
        total_shipments_tracked = pop_row["cnt"] if pop_row and pop_row["cnt"] else 0

        rescue_rate_percent = (
            round((rescued_shipments / total_shipments_tracked) * 100.0, 1)
            if total_shipments_tracked > 0
            else None
        )

        return {
            "total_contacted": total_contacted,
            "total_shipments_tracked": total_shipments_tracked,
            "resolved": resolved,
            "awaiting_action": awaiting_action,
            "open_conversations": open_conversations,
            "human_takeovers": human_takeovers,
            "rescued_shipments": rescued_shipments,
            "rto_confirmed": rto_confirmed,
            "opted_out": opted_out,
            "rescue_rate_percent": rescue_rate_percent,
            "avg_resolution_minutes": avg_res_min,
            "median_resolution_minutes": med_res_min,
            "outcome_breakdown": outcome_breakdown,
            "language_breakdown": language_breakdown,
            "recent_events": recent_events,
            "metric_definitions": {
                "rescue_rate_percent": "Intervention/rescue rate: distinct AWBs with a verified reattempt, address update, or prepaid conversion divided by total distinct tracked AWBs (not a confirmed final delivery-success rate).",
                "resolution_time": "Measured from conversation created_at to resolved_at in minutes for resolved conversations only.",
            },
        }


def save_pending_reattempt(
    conversation_id: str,
    awb: str,
    reattempt_date: str,
    reattempt_slot: str
):
    """Save or replace a pending reattempt confirmation."""

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO pending_reattempts (
                conversation_id,
                awb,
                reattempt_date,
                reattempt_slot,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)

            ON CONFLICT(conversation_id) DO UPDATE SET
                awb = excluded.awb,
                reattempt_date = excluded.reattempt_date,
                reattempt_slot = excluded.reattempt_slot,
                created_at = excluded.created_at
            """,
            (
                conversation_id,
                awb,
                reattempt_date,
                reattempt_slot,
                datetime.now(timezone.utc).isoformat()
            )
        )


def get_pending_reattempt(conversation_id: str):
    """Retrieve a pending reattempt confirmation."""

    with get_connection() as connection:
        result = connection.execute(
            """
            SELECT
                awb,
                reattempt_date,
                reattempt_slot
            FROM pending_reattempts
            WHERE conversation_id = ?
            """,
            (conversation_id,)
        ).fetchone()

        return dict(result) if result else None


def clear_pending_reattempt(conversation_id: str):
    """Remove a pending reattempt confirmation."""

    with get_connection() as connection:
        connection.execute(
            """
            DELETE FROM pending_reattempts
            WHERE conversation_id = ?
            """,
            (conversation_id,)
        )


def save_message(
    conversation_id: str,
    sender: str,
    message_text: str
):
    """Save a customer or assistant message."""

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO messages (
                conversation_id,
                sender,
                message_text,
                created_at
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                conversation_id,
                sender,
                redact_message(message_text),
                datetime.now(timezone.utc).isoformat()
            )
        )


def get_messages(conversation_id: str):
    """Retrieve all messages belonging to a conversation."""

    with get_connection() as connection:
        results = connection.execute(
            """
            SELECT sender, message_text, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id
            """,
            (conversation_id,)
        ).fetchall()

        return [dict(row) for row in results]


def add_opt_out(awb: str):
    """Persist a customer's opt-out request."""

    with get_connection() as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO opt_outs (awb, created_at)
            VALUES (?, ?)
            """,
            (
                awb,
                datetime.now(timezone.utc).isoformat()
            )
        )


def is_opted_out(awb: str) -> bool:
    """Check whether an AWB has opted out."""

    with get_connection() as connection:
        result = connection.execute(
            """
            SELECT 1 FROM opt_outs
            WHERE awb = ?
            """,
            (awb,)
        ).fetchone()

        return result is not None


# ---------------------------------------------------------
# INCREMENTAL NDR INGESTION
# ---------------------------------------------------------

def upsert_ndr_records(records: list[dict]) -> dict:
    """Insert or update NDR records without storing phone or street PII."""

    now = datetime.now(timezone.utc).isoformat()
    inserted = 0
    updated = 0

    with get_connection() as connection:
        for record in records:
            ndr_id = record.get("ndr_id")
            awb = record.get("awb")
            if not ndr_id or not awb:
                continue

            address = record.get("address") or {}
            customer = record.get("customer") or {}

            existing = connection.execute(
                "SELECT 1 FROM ndr_records WHERE ndr_id = ?",
                (ndr_id,)
            ).fetchone()

            connection.execute(
                """
                INSERT INTO ndr_records (
                    ndr_id, awb, brand, reason_code, courier_remark,
                    attempt_no, attempted_at, payment_mode, cod_amount,
                    city, pincode, preferred_language, status, ingested_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ndr_id) DO UPDATE SET
                    brand = excluded.brand,
                    reason_code = excluded.reason_code,
                    courier_remark = excluded.courier_remark,
                    attempt_no = excluded.attempt_no,
                    attempted_at = excluded.attempted_at,
                    payment_mode = excluded.payment_mode,
                    cod_amount = excluded.cod_amount,
                    city = excluded.city,
                    pincode = excluded.pincode,
                    preferred_language = excluded.preferred_language,
                    status = excluded.status,
                    ingested_at = excluded.ingested_at
                """,
                (
                    ndr_id,
                    awb,
                    record.get("brand"),
                    record.get("reason_code"),
                    record.get("courier_remark"),
                    record.get("attempt_no"),
                    record.get("attempted_at"),
                    record.get("payment_mode"),
                    record.get("cod_amount"),
                    address.get("city") or record.get("city"),
                    address.get("pincode") or record.get("pincode"),
                    customer.get("preferred_language") or record.get("preferred_language"),
                    record.get("status") or "open",
                    now,
                )
            )

            if existing:
                updated += 1
            else:
                inserted += 1

    return {"inserted": inserted, "updated": updated, "processed": inserted + updated}


def list_ingested_ndrs(
    search: str | None = None,
    brand: str | None = None,
    reason_code: str | None = None,
    payment_mode: str | None = None,
    attempt_no: int | None = None,
    limit: int = 25,
    offset: int = 0,
) -> tuple[list[dict], int]:
    """Query locally ingested NDR records with filtering and pagination."""

    where_clauses = ["ndr_id NOT LIKE 'NDR-DEMO-%'"]
    params = []

    if search:
        term = f"%{search.strip()}%"
        where_clauses.append(
            "(awb LIKE ? OR brand LIKE ? OR reason_code LIKE ? OR courier_remark LIKE ?)"
        )
        params.extend([term, term, term, term])

    if brand:
        where_clauses.append("brand = ?")
        params.append(brand)

    if reason_code:
        where_clauses.append("reason_code = ?")
        params.append(reason_code)

    if payment_mode:
        where_clauses.append("payment_mode = ?")
        params.append(payment_mode)

    if attempt_no is not None:
        where_clauses.append("attempt_no = ?")
        params.append(attempt_no)

    where_sql = " AND ".join(where_clauses)

    with get_connection() as connection:
        total_row = connection.execute(
            f"SELECT COUNT(*) AS cnt FROM ndr_records WHERE {where_sql}",
            params,
        ).fetchone()
        total = total_row["cnt"] if total_row else 0

        rows = connection.execute(
            f"""
            SELECT
                ndr_id, awb, brand, reason_code, courier_remark,
                attempt_no, attempted_at, payment_mode, cod_amount,
                city, pincode
            FROM ndr_records
            WHERE {where_sql}
            ORDER BY attempted_at DESC, ndr_id ASC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

        return [dict(row) for row in rows], total


def get_latest_ndr_by_awb(awb: str) -> dict | None:
    """Retrieve the most recent locally ingested NDR record for an AWB."""

    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT
                ndr_id, awb, brand, reason_code, courier_remark,
                attempt_no, attempted_at, payment_mode, cod_amount,
                city, pincode, preferred_language, status, ingested_at
            FROM ndr_records
            WHERE awb = ?
            ORDER BY attempted_at DESC, ingested_at DESC
            LIMIT 1
            """,
            (awb,),
        ).fetchone()
        return dict(row) if row else None


def get_ingested_ndr_filters() -> dict:
    """Return distinct filter values from ingested NDR records."""

    with get_connection() as connection:
        brands = [
            r["brand"]
            for r in connection.execute(
                "SELECT DISTINCT brand FROM ndr_records WHERE ndr_id NOT LIKE 'NDR-DEMO-%' AND brand IS NOT NULL ORDER BY brand"
            ).fetchall()
        ]
        reason_codes = [
            r["reason_code"]
            for r in connection.execute(
                "SELECT DISTINCT reason_code FROM ndr_records WHERE ndr_id NOT LIKE 'NDR-DEMO-%' AND reason_code IS NOT NULL ORDER BY reason_code"
            ).fetchall()
        ]
        payment_modes = [
            r["payment_mode"]
            for r in connection.execute(
                "SELECT DISTINCT payment_mode FROM ndr_records WHERE ndr_id NOT LIKE 'NDR-DEMO-%' AND payment_mode IS NOT NULL ORDER BY payment_mode"
            ).fetchall()
        ]
        attempt_numbers = [
            r["attempt_no"]
            for r in connection.execute(
                "SELECT DISTINCT attempt_no FROM ndr_records WHERE ndr_id NOT LIKE 'NDR-DEMO-%' AND attempt_no IS NOT NULL ORDER BY attempt_no"
            ).fetchall()
        ]

    return {
        "brands": brands,
        "reason_codes": reason_codes,
        "payment_modes": payment_modes,
        "attempt_numbers": attempt_numbers,
    }


def get_ingestion_state(key: str) -> str | None:
    """Get a persisted ingestion cursor or timestamp."""

    with get_connection() as connection:
        row = connection.execute(
            "SELECT value FROM ingestion_state WHERE key = ?",
            (key,)
        ).fetchone()
        return row["value"] if row else None


def set_ingestion_state(key: str, value: str):
    """Persist an ingestion cursor or timestamp."""

    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO ingestion_state (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, now)
        )


# ---------------------------------------------------------
# ONE-REMINDER TRACKING
# ---------------------------------------------------------

def schedule_reminder(
    conversation_id: str,
    awb: str,
    scheduled_for: str,
    language: str = "en",
    channel: str = "web_chat",
) -> bool:
    """Schedule at most one reminder per conversation."""

    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO reminders (
                conversation_id, awb, status, channel, language,
                scheduled_for, created_at
            )
            VALUES (?, ?, 'scheduled', ?, ?, ?, ?)
            """,
            (conversation_id, awb, channel, language, scheduled_for, now)
        )
        return cursor.rowcount > 0


def get_reminder(conversation_id: str) -> dict | None:
    """Fetch the reminder record for a conversation."""

    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM reminders WHERE conversation_id = ?",
            (conversation_id,)
        ).fetchone()
        return dict(row) if row else None


def list_due_reminders(now_iso: str) -> list[dict]:
    """List scheduled reminders whose scheduled_for time has arrived."""

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT r.*, c.human_takeover, c.resolution_status
            FROM reminders r
            JOIN conversations c ON c.conversation_id = r.conversation_id
            WHERE r.status = 'scheduled'
              AND r.scheduled_for <= ?
            ORDER BY r.scheduled_for ASC
            """,
            (now_iso,)
        ).fetchall()
        return [dict(row) for row in rows]


def list_delivered_reminders_ready_for_escalation(cutoff_iso: str) -> list[dict]:
    """List delivered reminders whose reply grace window has expired."""

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT r.*, c.human_takeover, c.resolution_status
            FROM reminders r
            JOIN conversations c ON c.conversation_id = r.conversation_id
            WHERE r.status = 'delivered'
              AND r.delivered_at IS NOT NULL
              AND r.delivered_at <= ?
            ORDER BY r.delivered_at ASC
            """,
            (cutoff_iso,)
        ).fetchall()
        return [dict(row) for row in rows]


def has_customer_reply(conversation_id: str) -> bool:
    """Check whether the customer has sent at least one message."""

    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT 1 FROM messages
            WHERE conversation_id = ? AND sender = 'customer'
            LIMIT 1
            """,
            (conversation_id,)
        ).fetchone()
        return row is not None


def update_reminder_stage(
    conversation_id: str,
    status: str,
    reminder_text: str | None = None,
    generated_at: str | None = None,
    delivered_at: str | None = None,
    escalated_at: str | None = None,
):
    """Update reminder lifecycle stage (scheduled -> generated -> delivered -> escalated/cancelled)."""

    with get_connection() as connection:
        connection.execute(
            """
            UPDATE reminders
            SET status = ?,
                reminder_text = COALESCE(?, reminder_text),
                generated_at = COALESCE(?, generated_at),
                delivered_at = COALESCE(?, delivered_at),
                escalated_at = COALESCE(?, escalated_at)
            WHERE conversation_id = ?
            """,
            (
                status,
                reminder_text,
                generated_at,
                delivered_at,
                escalated_at,
                conversation_id,
            )
        )


def cancel_reminder(conversation_id: str):
    """Cancel an active reminder (scheduled, generated, or delivered) so it is not escalated."""

    with get_connection() as connection:
        connection.execute(
            """
            UPDATE reminders
            SET status = 'cancelled'
            WHERE conversation_id = ?
              AND status IN ('scheduled', 'generated', 'delivered')
            """,
            (conversation_id,)
        )


# ---------------------------------------------------------
# PER-SHIPMENT EVENT TIMELINE & IDEMPOTENCY
# ---------------------------------------------------------

def add_shipment_event(
    awb: str,
    event_type: str,
    actor: str,
    detail: str,
    metadata: dict | None = None,
):
    """Append a shipment-level event to the local timeline."""

    now = datetime.now(timezone.utc).isoformat()
    metadata_json = (
        json.dumps(metadata, ensure_ascii=False, separators=(",", ":"))
        if metadata is not None
        else None
    )

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO shipment_events (
                awb, event_type, actor, detail, metadata_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (awb, event_type, actor, redact_message(detail), metadata_json, now)
        )


def get_shipment_events(awb: str) -> list[dict]:
    """Retrieve the chronological event timeline for a shipment."""

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT id, awb, event_type, actor, detail, metadata_json, created_at
            FROM shipment_events
            WHERE awb = ?
            ORDER BY id ASC
            """,
            (awb,)
        ).fetchall()

        events = []
        for row in rows:
            item = dict(row)
            if item.get("metadata_json"):
                try:
                    item["metadata"] = json.loads(item["metadata_json"])
                except ValueError:
                    item["metadata"] = None
            else:
                item["metadata"] = None
            item.pop("metadata_json", None)
            events.append(item)

        return events


_IN_PROGRESS_MARKER = "__IN_PROGRESS__"


def get_idempotent_result(
    idempotency_key: str,
    awb: str | None = None,
    operation: str | None = None,
) -> dict | None:
    """Return previously recorded TMS write response, validating AWB and operation."""

    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT awb, operation, response_json, created_at
            FROM idempotency_keys
            WHERE idempotency_key = ?
            """,
            (idempotency_key,)
        ).fetchone()

        if not row:
            return None

        result = dict(row)
        if awb is not None and result["awb"] != awb:
            raise ValueError(
                f"Idempotency key '{idempotency_key}' belongs to a different AWB."
            )
        if operation is not None and result["operation"] != operation:
            raise ValueError(
                f"Idempotency key '{idempotency_key}' belongs to a different operation."
            )
        if result.get("response_json") == _IN_PROGRESS_MARKER:
            raise ValueError(
                f"Idempotency key '{idempotency_key}' is currently in progress."
            )

        if result.get("response_json"):
            result["response"] = json.loads(result["response_json"])
        else:
            result["response"] = None
        result.pop("response_json", None)
        return result


def claim_idempotency_key(
    idempotency_key: str,
    awb: str,
    operation: str,
    stale_seconds: int = 120,
) -> tuple[bool, dict | None]:
    """
    Atomically claim an idempotency key in the database across instances.

    Returns `(True, None)` if this caller claimed execution, or `(False, cached_dict)`
    if a completed result already exists. Raises `ValueError` on AWB/operation conflict
    or an active in-progress execution.
    """
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    with get_connection() as connection:
        try:
            connection.execute(
                """
                INSERT INTO idempotency_keys (
                    idempotency_key, awb, operation, response_json, created_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (idempotency_key, awb, operation, _IN_PROGRESS_MARKER, now_iso),
            )
            return True, None
        except sqlite3.IntegrityError:
            row = connection.execute(
                """
                SELECT awb, operation, response_json, created_at
                FROM idempotency_keys
                WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
            if not row:
                raise
            result = dict(row)
            if result["awb"] != awb:
                raise ValueError(
                    f"Idempotency key '{idempotency_key}' belongs to a different AWB."
                )
            if result["operation"] != operation:
                raise ValueError(
                    f"Idempotency key '{idempotency_key}' belongs to a different operation."
                )
            if result.get("response_json") == _IN_PROGRESS_MARKER:
                created = datetime.fromisoformat(result["created_at"])
                if (now - created).total_seconds() < stale_seconds:
                    raise ValueError(
                        f"Idempotency key '{idempotency_key}' is currently in progress."
                    )
                # Stale crashed claim: take over atomically
                connection.execute(
                    """
                    UPDATE idempotency_keys
                    SET created_at = ?
                    WHERE idempotency_key = ? AND response_json = ?
                    """,
                    (now_iso, idempotency_key, _IN_PROGRESS_MARKER),
                )
                return True, None

            if result.get("response_json"):
                result["response"] = json.loads(result["response_json"])
            else:
                result["response"] = None
            result.pop("response_json", None)
            return False, result


def release_idempotency_claim(idempotency_key: str, awb: str, operation: str):
    """Release an uncompleted in-progress claim after an unambiguous pre-completion failure."""
    with get_connection() as connection:
        connection.execute(
            """
            DELETE FROM idempotency_keys
            WHERE idempotency_key = ? AND awb = ? AND operation = ? AND response_json = ?
            """,
            (idempotency_key, awb, operation, _IN_PROGRESS_MARKER),
        )


def save_idempotent_result(
    idempotency_key: str,
    awb: str,
    operation: str,
    response_data: dict | None = None,
):
    """Persist a successful idempotent TMS write result."""

    now = datetime.now(timezone.utc).isoformat()
    response_json = (
        json.dumps(response_data, ensure_ascii=False, separators=(",", ":"))
        if response_data is not None
        else None
    )

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO idempotency_keys (
                idempotency_key, awb, operation, response_json, created_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(idempotency_key) DO UPDATE SET
                response_json = excluded.response_json
            WHERE idempotency_keys.awb = excluded.awb
              AND idempotency_keys.operation = excluded.operation
            """,
            (idempotency_key, awb, operation, response_json, now)
        )


def revoke_session_jti(jti: str, expires_at: int):
    """Persist a revoked session JTI so logout works across serverless instances."""
    now = int(datetime.now(timezone.utc).timestamp())
    with get_connection() as connection:
        connection.execute("DELETE FROM revoked_sessions WHERE expires_at <= ?", (now,))
        connection.execute(
            """
            INSERT INTO revoked_sessions (jti, expires_at)
            VALUES (?, ?)
            ON CONFLICT(jti) DO UPDATE SET expires_at = excluded.expires_at
            """,
            (jti, int(expires_at)),
        )


def is_session_jti_revoked(jti: str) -> bool:
    """Return True if a session JTI has been revoked."""
    now = int(datetime.now(timezone.utc).timestamp())
    with get_connection() as connection:
        row = connection.execute(
            "SELECT expires_at FROM revoked_sessions WHERE jti = ?",
            (jti,),
        ).fetchone()
        if not row:
            return False
        if int(row["expires_at"]) <= now:
            connection.execute("DELETE FROM revoked_sessions WHERE jti = ?", (jti,))
            return False
        return True


def get_active_login_failures(ip: str, window_seconds: int) -> list[float]:
    """Return recent failed login epoch timestamps for an IP within window_seconds."""
    now = datetime.now(timezone.utc).timestamp()
    cutoff = now - window_seconds
    with get_connection() as connection:
        row = connection.execute(
            "SELECT attempts_json FROM login_attempts WHERE ip = ?",
            (ip,),
        ).fetchone()
        if not row:
            return []
        raw = json.loads(row["attempts_json"] or "[]")
        recent = [float(ts) for ts in raw if float(ts) > cutoff]
        if len(recent) != len(raw):
            if recent:
                connection.execute(
                    "UPDATE login_attempts SET attempts_json = ?, updated_at = ? WHERE ip = ?",
                    (json.dumps(recent), datetime.now(timezone.utc).isoformat(), ip),
                )
            else:
                connection.execute("DELETE FROM login_attempts WHERE ip = ?", (ip,))
        return recent


def record_login_failure_db(ip: str, window_seconds: int):
    """Record a failed login timestamp for an IP in the database."""
    now = datetime.now(timezone.utc).timestamp()
    cutoff = now - window_seconds
    with get_connection() as connection:
        row = connection.execute(
            "SELECT attempts_json FROM login_attempts WHERE ip = ?",
            (ip,),
        ).fetchone()
        raw = json.loads(row["attempts_json"] or "[]") if row else []
        recent = [float(ts) for ts in raw if float(ts) > cutoff]
        recent.append(now)
        connection.execute(
            """
            INSERT INTO login_attempts (ip, attempts_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(ip) DO UPDATE SET
                attempts_json = excluded.attempts_json,
                updated_at = excluded.updated_at
            """,
            (ip, json.dumps(recent), datetime.now(timezone.utc).isoformat()),
        )


def clear_login_failures_db(ip: str):
    """Clear failed login attempts for an IP after successful login."""
    with get_connection() as connection:
        connection.execute("DELETE FROM login_attempts WHERE ip = ?", (ip,))


# ---------------------------------------------------------------------------
# Durable Outbox Jobs, Distributed Conversation Locks & Global Rate Limiter
# ---------------------------------------------------------------------------

def _ist_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Asia/Kolkata")
    except Exception:
        from datetime import timedelta
        return timezone(timedelta(hours=5, minutes=30))


def now_ist_iso() -> str:
    """Return current timezone-aware ISO-8601 timestamp in Asia/Kolkata."""
    return datetime.now(_ist_tz()).isoformat()


def enqueue_outbox_job(
    job_id: str,
    job_type: str,
    dedupe_key: str,
    run_after: str,
    conversation_id: str | None = None,
    awb: str | None = None,
    payload: dict | None = None,
    max_attempts: int = 3,
) -> bool:
    """Idempotently enqueue a durable outbox job; returns True if inserted."""
    now_iso = now_ist_iso()
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if payload else None
    with get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO outbox_jobs (
                job_id, job_type, dedupe_key, conversation_id, awb, payload_json,
                status, attempts, max_attempts, run_after, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?, ?)
            """,
            (
                job_id,
                job_type,
                dedupe_key,
                conversation_id,
                awb,
                payload_json,
                max(1, int(max_attempts)),
                run_after,
                now_iso,
                now_iso,
            ),
        )
        return cursor.rowcount > 0


def claim_due_outbox_jobs(
    worker_id: str,
    now_iso: str,
    lease_expires_iso: str,
    limit: int = 10,
) -> list[dict]:
    """
    Atomically claim due pending jobs or expired running leases.

    Uses compare-and-set UPDATE (`rowcount == 1`) so two concurrent instances
    never process the same job simultaneously.
    """
    with get_connection() as connection:
        candidates = connection.execute(
            """
            SELECT job_id, run_after, status, lease_expires_at
            FROM outbox_jobs
            WHERE status IN ('pending', 'running')
            ORDER BY run_after ASC, created_at ASC
            LIMIT ?
            """,
            (max(1, int(limit) * 3),),
        ).fetchall()

        now_dt = datetime.fromisoformat(now_iso)
        claimed: list[dict] = []
        for cand in candidates:
            if len(claimed) >= limit:
                break
            status = cand["status"]
            if status == "pending":
                if datetime.fromisoformat(cand["run_after"]) > now_dt:
                    continue
            elif status == "running":
                exp = cand["lease_expires_at"]
                if not exp or datetime.fromisoformat(exp) > now_dt:
                    continue

            cur = connection.execute(
                """
                UPDATE outbox_jobs
                SET status = 'running',
                    lease_owner = ?,
                    lease_expires_at = ?,
                    attempts = attempts + 1,
                    updated_at = ?
                WHERE job_id = ?
                  AND status = ?
                  AND (
                      (status = 'pending' AND run_after = ?)
                      OR (status = 'running' AND lease_expires_at = ?)
                  )
                """,
                (
                    worker_id,
                    lease_expires_iso,
                    now_iso,
                    cand["job_id"],
                    status,
                    cand["run_after"],
                    cand["lease_expires_at"],
                ),
            )
            if cur.rowcount == 1:
                row = connection.execute(
                    "SELECT * FROM outbox_jobs WHERE job_id = ?",
                    (cand["job_id"],),
                ).fetchone()
                if row:
                    item = dict(row)
                    item["payload"] = (
                        json.loads(item["payload_json"])
                        if item.get("payload_json")
                        else {}
                    )
                    claimed.append(item)
        return claimed


def complete_outbox_job(job_id: str, worker_id: str) -> bool:
    """Mark a claimed job completed."""
    with get_connection() as connection:
        cur = connection.execute(
            """
            UPDATE outbox_jobs
            SET status = 'completed',
                lease_owner = NULL,
                lease_expires_at = NULL,
                last_error = NULL,
                updated_at = ?
            WHERE job_id = ? AND lease_owner = ?
            """,
            (now_ist_iso(), job_id, worker_id),
        )
        return cur.rowcount > 0


def fail_outbox_job(
    job_id: str,
    worker_id: str,
    error_message: str,
    next_run_after_iso: str,
) -> str:
    """Schedule retry if attempts < max_attempts; otherwise mark permanently failed."""
    with get_connection() as connection:
        row = connection.execute(
            "SELECT attempts, max_attempts FROM outbox_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        if not row:
            return "missing"
        exhausted = int(row["attempts"]) >= int(row["max_attempts"])
        new_status = "failed" if exhausted else "pending"
        connection.execute(
            """
            UPDATE outbox_jobs
            SET status = ?,
                run_after = CASE WHEN ? = 'pending' THEN ? ELSE run_after END,
                lease_owner = NULL,
                lease_expires_at = NULL,
                last_error = ?,
                updated_at = ?
            WHERE job_id = ? AND lease_owner = ?
            """,
            (
                new_status,
                new_status,
                next_run_after_iso,
                (error_message or "")[:500],
                now_ist_iso(),
                job_id,
                worker_id,
            ),
        )
        return new_status


def cancel_outbox_jobs_for_conversation(conversation_id: str, job_type: str | None = None):
    """Cancel pending outbox jobs for a conversation."""
    with get_connection() as connection:
        if job_type:
            connection.execute(
                """
                UPDATE outbox_jobs
                SET status = 'cancelled', updated_at = ?
                WHERE conversation_id = ? AND job_type = ? AND status = 'pending'
                """,
                (now_ist_iso(), conversation_id, job_type),
            )
        else:
            connection.execute(
                """
                UPDATE outbox_jobs
                SET status = 'cancelled', updated_at = ?
                WHERE conversation_id = ? AND status = 'pending'
                """,
                (now_ist_iso(), conversation_id),
            )


def get_outbox_stats() -> dict:
    """Return counts of outbox jobs by status."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT status, COUNT(*) AS cnt FROM outbox_jobs GROUP BY status"
        ).fetchall()
        return {r["status"]: int(r["cnt"]) for r in rows}


def acquire_conversation_lock_db(
    conversation_id: str,
    owner_id: str,
    ttl_seconds: int = 30,
) -> bool:
    """Atomically acquire a DB-backed conversation lease across instances."""
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    from datetime import timedelta
    exp_iso = (now + timedelta(seconds=ttl_seconds)).isoformat()
    with get_connection() as connection:
        try:
            connection.execute(
                """
                INSERT INTO conversation_locks (conversation_id, owner_id, expires_at)
                VALUES (?, ?, ?)
                """,
                (conversation_id, owner_id, exp_iso),
            )
            return True
        except sqlite3.IntegrityError:
            cur = connection.execute(
                """
                UPDATE conversation_locks
                SET owner_id = ?, expires_at = ?
                WHERE conversation_id = ? AND expires_at <= ?
                """,
                (owner_id, exp_iso, conversation_id, now_iso),
            )
            return cur.rowcount == 1


def release_conversation_lock_db(conversation_id: str, owner_id: str):
    """Release a DB-backed conversation lease if still owned by owner_id."""
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM conversation_locks WHERE conversation_id = ? AND owner_id = ?",
            (conversation_id, owner_id),
        )


def try_acquire_tms_slot_db(
    max_requests: int = 30,
    window_seconds: int = 60,
    reserve: int = 0,
) -> tuple[bool, float]:
    """
    Coordinate TMS rate-limit slots in the database across instances.

    Returns `(acquired, wait_seconds)`.
    """
    import time as _time
    now = _time.time()
    cutoff = now - window_seconds
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM tms_rate_limit_slots WHERE ts <= ?",
            (cutoff,),
        )
        rows = connection.execute(
            "SELECT ts FROM tms_rate_limit_slots ORDER BY ts ASC"
        ).fetchall()
        used = len(rows)
        remaining = max_requests - used
        if remaining > reserve:
            connection.execute(
                "INSERT INTO tms_rate_limit_slots (ts) VALUES (?)",
                (now,),
            )
            return True, 0.0
        oldest = float(rows[0]["ts"]) if rows else now
        wait = max(0.05, window_seconds - (now - oldest))
        return False, wait


def clear_tms_rate_limit_slots_db():
    """Clear DB rate-limit slots (for test isolation)."""
    with get_connection() as connection:
        connection.execute("DELETE FROM tms_rate_limit_slots")


def get_conversation_tms_key(
    conversation_id: str,
    ttl_seconds: int = 86400,
) -> str | None:
    """
    Decrypt and return the stored per-conversation TMS API key if within TTL.
    Returns None when missing, expired, or undecryptable.
    """
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT tms_api_key_encrypted, created_at
            FROM conversations
            WHERE conversation_id = ?
            """,
            (conversation_id,),
        ).fetchone()

    if not row:
        return None

    encrypted = row["tms_api_key_encrypted"]
    if not encrypted:
        return None

    created_at_raw = row["created_at"]
    if created_at_raw and ttl_seconds > 0:
        try:
            created_at = datetime.fromisoformat(str(created_at_raw))
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - created_at).total_seconds()
            if age > ttl_seconds:
                return None
        except ValueError:
            return None

    return decrypt_secret(encrypted)


def check_and_record_eval_rate_limit(
    client_key: str,
    max_requests: int = 120,
    window_seconds: int = 60,
) -> bool:
    """
    Atomically check and record an evaluation API request slot in the database.
    Returns True if allowed, False if rate limit exceeded.
    """
    import time as _time
    now = _time.time()
    cutoff = now - window_seconds
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM eval_rate_limit_slots WHERE ts <= ?",
            (cutoff,),
        )
        row = connection.execute(
            "SELECT COUNT(*) AS cnt FROM eval_rate_limit_slots WHERE client_key = ?",
            (client_key,),
        ).fetchone()
        count = int(row["cnt"]) if row else 0
        if count >= max_requests:
            return False
        connection.execute(
            "INSERT INTO eval_rate_limit_slots (client_key, ts) VALUES (?, ?)",
            (client_key, now),
        )
        return True


def clear_eval_rate_limit_slots_db():
    """Clear DB eval rate-limit slots (for test isolation)."""
    with get_connection() as connection:
        connection.execute("DELETE FROM eval_rate_limit_slots")
