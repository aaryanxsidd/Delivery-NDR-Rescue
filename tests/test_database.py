
import uuid

from app import database


def test_database_initializes_tables(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"

    monkeypatch.setattr(database, "DATABASE_PATH", db_path)

    database.init_db()

    with database.get_connection() as connection:
        tables = connection.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table'
            """
        ).fetchall()

    table_names = {row["name"] for row in tables}

    assert "conversations" in table_names
    assert "messages" in table_names
    assert "opt_outs" in table_names
    assert "pending_reattempts" in table_names


def test_create_and_retrieve_conversation(tmp_path, monkeypatch):
    monkeypatch.setattr(
        database,
        "DATABASE_PATH",
        tmp_path / "test.db"
    )

    database.init_db()

    database.create_conversation(
        conversation_id="conv-001",
        awb="TEST123"
    )

    conversation = database.get_conversation("conv-001")

    assert conversation is not None
    assert conversation["awb"] == "TEST123"


def test_save_and_retrieve_messages(tmp_path, monkeypatch):
    monkeypatch.setattr(
        database,
        "DATABASE_PATH",
        tmp_path / "test.db"
    )

    database.init_db()
    database.create_conversation("conv-001", "TEST123")

    database.save_message(
        "conv-001",
        "customer",
        "Where is my order?"
    )

    database.save_message(
        "conv-001",
        "assistant",
        "I can help you with that."
    )

    messages = database.get_messages("conv-001")

    assert len(messages) == 2
    assert messages[0]["sender"] == "customer"
    assert messages[1]["sender"] == "assistant"


def test_opt_out_is_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr(
        database,
        "DATABASE_PATH",
        tmp_path / "test.db"
    )

    database.init_db()

    assert database.is_opted_out("TEST123") is False

    database.add_opt_out("TEST123")

    assert database.is_opted_out("TEST123") is True


def test_unknown_conversation_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(
        database,
        "DATABASE_PATH",
        tmp_path / "test.db"
    )

    database.init_db()

    assert database.get_conversation("UNKNOWN") is None


def test_save_and_retrieve_pending_reattempt(tmp_path, monkeypatch):
    monkeypatch.setattr(
        database,
        "DATABASE_PATH",
        tmp_path / "test.db"
    )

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
    monkeypatch.setattr(
        database,
        "DATABASE_PATH",
        tmp_path / "test.db"
    )

    database.init_db()

    conversation_id = f"test-pending-{uuid.uuid4()}"
    awb = "AWB789456"

    database.create_conversation(conversation_id, awb)

    database.save_pending_reattempt(
        conversation_id,
        awb,
        "2026-12-28",
        "morning"
    )

    database.save_pending_reattempt(
        conversation_id,
        awb,
        "2026-12-29",
        "evening"
    )

    result = database.get_pending_reattempt(conversation_id)

    assert result is not None
    assert result["reattempt_date"] == "2026-12-29"
    assert result["reattempt_slot"] == "evening"


def test_pending_reattempt_can_be_cleared(tmp_path, monkeypatch):
    monkeypatch.setattr(
        database,
        "DATABASE_PATH",
        tmp_path / "test.db"
    )

    database.init_db()

    conversation_id = f"test-pending-{uuid.uuid4()}"
    awb = "AWB456789"

    database.create_conversation(conversation_id, awb)

    database.save_pending_reattempt(
        conversation_id,
        awb,
        "2026-12-28",
        "afternoon"
    )

    database.clear_pending_reattempt(conversation_id)

    assert database.get_pending_reattempt(conversation_id) is None
