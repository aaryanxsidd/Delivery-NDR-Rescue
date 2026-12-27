
import json
import uuid

from app import database
from app.services.pii_protection import ENCRYPTED_PREFIX


def test_database_initializes_tables(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)

    database.init_db()

    with database.get_connection() as connection:
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()

    table_names = {row["name"] for row in tables}

    assert "conversations" in table_names
    assert "messages" in table_names
    assert "opt_outs" in table_names
    assert "pending_reattempts" in table_names


def test_create_and_retrieve_conversation(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()

    database.create_conversation("conv-001", "TEST123")

    conversation = database.get_conversation("conv-001")

    assert conversation is not None
    assert conversation["awb"] == "TEST123"


def test_save_and_retrieve_messages(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()
    database.create_conversation("conv-001", "TEST123")

    database.save_message("conv-001", "customer", "Where is my order?")
    database.save_message("conv-001", "assistant", "I can help you with that.")

    messages = database.get_messages("conv-001")

    assert len(messages) == 2
    assert messages[0]["sender"] == "customer"
    assert messages[1]["sender"] == "assistant"


def test_opt_out_is_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()

    assert database.is_opted_out("TEST123") is False

    database.add_opt_out("TEST123")

    assert database.is_opted_out("TEST123") is True


def test_unknown_conversation_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()

    assert database.get_conversation("UNKNOWN") is None


def test_save_and_retrieve_pending_reattempt(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()

    conversation_id = f"test-pending-{uuid.uuid4()}"
    awb = "AWB123456"

    database.create_conversation(conversation_id, awb)

    database.save_pending_reattempt(
        conversation_id=conversation_id,
        awb=awb,
        reattempt_date="2026-12-28",
        reattempt_slot="morning"
    )

    result = database.get_pending_reattempt(conversation_id)

    assert result is not None
    assert result["awb"] == awb
    assert result["reattempt_date"] == "2026-12-28"
    assert result["reattempt_slot"] == "morning"


def test_pending_reattempt_can_be_updated(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()

    conversation_id = f"test-pending-{uuid.uuid4()}"
    awb = "AWB789456"

    database.create_conversation(conversation_id, awb)

    database.save_pending_reattempt(
        conversation_id, awb, "2026-12-28", "morning"
    )
    database.save_pending_reattempt(
        conversation_id, awb, "2026-12-29", "evening"
    )

    result = database.get_pending_reattempt(conversation_id)

    assert result is not None
    assert result["reattempt_date"] == "2026-12-29"
    assert result["reattempt_slot"] == "evening"


def test_pending_reattempt_can_be_cleared(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()

    conversation_id = f"test-pending-{uuid.uuid4()}"
    awb = "AWB456789"

    database.create_conversation(conversation_id, awb)
    database.save_pending_reattempt(
        conversation_id, awb, "2026-12-28", "afternoon"
    )
    database.clear_pending_reattempt(conversation_id)

    assert database.get_pending_reattempt(conversation_id) is None


# ---------------------------------------------------------
# PII PROTECTION TESTS
# ---------------------------------------------------------

def test_initial_address_is_encrypted_in_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()

    database.create_conversation("pii-001", "TEST123")

    with database.get_connection() as connection:
        row = connection.execute(
            "SELECT agent_address FROM conversations WHERE conversation_id = ?",
            ("pii-001",)
        ).fetchone()

    assert row["agent_address"].startswith(ENCRYPTED_PREFIX)

    conversation = database.get_conversation("pii-001")

    assert conversation["agent_address"] == {
        "line1": None,
        "landmark": None,
        "city": None,
        "pincode": None
    }


def test_updated_address_is_encrypted_and_decrypted(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()
    database.create_conversation("pii-002", "TEST123")

    address = {
        "line1": "25 Example Street",
        "landmark": "Near City Mall",
        "city": "Bhubaneswar",
        "pincode": "751001"
    }

    database.update_agent_state(
        "pii-002",
        "collecting_address",
        address
    )

    with database.get_connection() as connection:
        row = connection.execute(
            "SELECT agent_address FROM conversations WHERE conversation_id = ?",
            ("pii-002",)
        ).fetchone()

    assert row["agent_address"].startswith(ENCRYPTED_PREFIX)
    assert "Example Street" not in row["agent_address"]
    assert "751001" not in row["agent_address"]

    conversation = database.get_conversation("pii-002")

    assert conversation["agent_address"] == address


def test_message_pii_is_redacted_before_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()
    database.create_conversation("pii-003", "TEST123")

    message = (
        "Contact me at customer@example.com, "
        "phone 9876543210, PIN 751001."
    )

    database.save_message("pii-003", "customer", message)

    with database.get_connection() as connection:
        row = connection.execute(
            "SELECT message_text FROM messages WHERE conversation_id = ?",
            ("pii-003",)
        ).fetchone()

    stored_message = row["message_text"]

    assert "customer@example.com" not in stored_message
    assert "9876543210" not in stored_message
    assert "751001" not in stored_message

    assert "[EMAIL_REDACTED]" in stored_message
    assert "[PHONE_REDACTED]" in stored_message
    assert "[PINCODE_REDACTED]" in stored_message

    retrieved_messages = database.get_messages("pii-003")

    assert retrieved_messages[0]["message_text"] == stored_message


def test_generic_message_is_not_changed(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()
    database.create_conversation("pii-004", "TEST123")

    message = "Where is my order? Please help me."

    database.save_message("pii-004", "customer", message)

    retrieved = database.get_messages("pii-004")

    assert retrieved[0]["message_text"] == message


def test_existing_plaintext_data_is_migrated(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()
    database.create_conversation("pii-005", "TEST123")

    legacy_address = {
        "line1": "10 Old Street",
        "landmark": "Near Old Market",
        "city": "Bhubaneswar",
        "pincode": "751002"
    }

    legacy_message = (
        "My email is old@example.com and my phone is 9876543210."
    )

    # Simulate records that existed before PII protection.
    with database.get_connection() as connection:
        connection.execute(
            """
            UPDATE conversations
            SET agent_address = ?
            WHERE conversation_id = ?
            """,
            (json.dumps(legacy_address), "pii-005")
        )

        connection.execute(
            """
            INSERT INTO messages (
                conversation_id, sender, message_text, created_at
            )
            VALUES (?, ?, ?, ?)
            """,
            ("pii-005", "customer", legacy_message, "2026-01-01T00:00:00")
        )

    # Run the migration.
    database.init_db()

    with database.get_connection() as connection:
        address_row = connection.execute(
            "SELECT agent_address FROM conversations WHERE conversation_id = ?",
            ("pii-005",)
        ).fetchone()

        message_row = connection.execute(
            "SELECT message_text FROM messages WHERE conversation_id = ?",
            ("pii-005",)
        ).fetchone()

    assert address_row["agent_address"].startswith(ENCRYPTED_PREFIX)
    assert database.get_conversation("pii-005")["agent_address"] == legacy_address

    migrated_message = message_row["message_text"]

    assert "old@example.com" not in migrated_message
    assert "9876543210" not in migrated_message
    assert "[EMAIL_REDACTED]" in migrated_message
    assert "[PHONE_REDACTED]" in migrated_message


def test_pii_migration_is_safe_to_run_repeatedly(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "test.db")
    database.init_db()
    database.create_conversation("pii-006", "TEST123")

    address = {
        "line1": "20 Test Road",
        "landmark": None,
        "city": "Bhubaneswar",
        "pincode": "751003"
    }

    database.update_agent_state("pii-006", "idle", address)
    database.save_message(
        "pii-006",
        "customer",
        "Email test@example.com"
    )

    database.init_db()
    database.init_db()

    conversation = database.get_conversation("pii-006")
    messages = database.get_messages("pii-006")

    assert conversation["agent_address"] == address
    assert "[EMAIL_REDACTED]" in messages[0]["message_text"]
