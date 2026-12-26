
import sqlite3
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
    """Create database tables if they do not already exist."""

    with get_connection() as connection:

        connection.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY,
                awb TEXT NOT NULL,
                created_at TEXT NOT NULL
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


def create_conversation(conversation_id: str, awb: str):
    """Save a new conversation."""

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO conversations (
                conversation_id,
                awb,
                created_at
            )
            VALUES (?, ?, ?)
            """,
            (
                conversation_id,
                awb,
                datetime.now(timezone.utc).isoformat()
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

        return dict(result) if result else None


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
