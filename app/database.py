
import sqlite3
import json

from pathlib import Path
from datetime import datetime, timezone


# Project root / data / dellivery.db
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATABASE_PATH = PROJECT_ROOT / "data" / "dellivery.db"


def get_connection():
    """Create a connection to the SQLite database."""

    DATABASE_PATH.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")

    return connection


def init_db():
    """Create database tables and migrate existing databases."""

    with get_connection() as connection:

        connection.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY,
                awb TEXT NOT NULL,
                created_at TEXT NOT NULL,
                agent_state TEXT NOT NULL DEFAULT 'idle',
                agent_address TEXT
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

        # Store pending delivery reattempt confirmations.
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

        # Migrate existing databases by adding missing columns.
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


def create_conversation(conversation_id: str, awb: str):
    """Save a new conversation."""

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO conversations (
                conversation_id,
                awb,
                created_at,
                agent_state,
                agent_address
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                conversation_id,
                awb,
                datetime.now(timezone.utc).isoformat(),
                "idle",
                json.dumps({
                    "line1": None,
                    "landmark": None,
                    "city": None,
                    "pincode": None
                })
            )
        )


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

        if conversation.get("agent_address"):
            conversation["agent_address"] = json.loads(
                conversation["agent_address"]
            )
        else:
            conversation["agent_address"] = {
                "line1": None,
                "landmark": None,
                "city": None,
                "pincode": None
            }

        return conversation


def update_agent_state(
    conversation_id: str,
    agent_state: str,
    agent_address: dict
):
    """Persist the agent's current state and collected address."""

    with get_connection() as connection:
        connection.execute(
            """
            UPDATE conversations
            SET agent_state = ?,
                agent_address = ?
            WHERE conversation_id = ?
            """,
            (
                agent_state,
                json.dumps(agent_address),
                conversation_id
            )
        )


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
                message_text,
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
