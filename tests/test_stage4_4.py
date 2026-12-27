import sqlite3
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import database
from app.config import settings, validate_startup_config
from app.main import PROJECT_ROOT, create_app
from app.services import pii_protection


def test_validate_startup_config_fails_when_production_secrets_missing(monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_PRODUCTION_CONFIG", True)
    monkeypatch.setattr(settings, "OPS_SESSION_SECRET", "")
    monkeypatch.setattr(settings, "OPS_OPERATOR_PASSWORD_HASH", "")

    with pytest.raises(RuntimeError, match="Missing required production configuration"):
        validate_startup_config()


def test_validate_startup_config_passes_when_all_required_secrets_set(monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_PRODUCTION_CONFIG", True)
    monkeypatch.setattr(settings, "PII_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "OPS_OPERATOR_USERNAME", "operator")
    monkeypatch.setattr(settings, "OPS_OPERATOR_PASSWORD_HASH", "scrypt$00$00")
    monkeypatch.setattr(settings, "OPS_SESSION_SECRET", "a-strong-secret-at-least-16")

    validate_startup_config()


def test_health_endpoint_unauthenticated_and_no_secret_leakage():
    client = TestClient(create_app())
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "healthy"
    assert set(body.keys()) == {"status", "database_status", "database_error"}


def test_sqlite_persistence_across_restarts_and_online_backup_restore(tmp_path, monkeypatch):
    db_path = tmp_path / "persistent" / "dellivery.db"
    backup_path = tmp_path / "backups" / "dellivery-backup.db"
    backup_path.parent.mkdir(parents=True, exist_ok=True)

    test_key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "PII_ENCRYPTION_KEY", test_key)
    monkeypatch.setattr(pii_protection.settings, "PII_ENCRYPTION_KEY", test_key)
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)

    # Boot 1: write encrypted conversation & message
    with TestClient(create_app()):
        database.create_conversation("cid-persist", "AWBPERSIST1")
        database.update_agent_state(
            "cid-persist",
            "confirm_address",
            {"line1": "Flat 42", "landmark": "Park", "city": "Pune", "pincode": "411001"},
        )
        database.save_message("cid-persist", "customer", "My phone is 9876543210")

    # Online WAL-safe backup via sqlite3.Connection.backup
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(backup_path)
    with dst:
        src.backup(dst)
    dst.close()
    src.close()

    # Verify backup integrity
    check_conn = sqlite3.connect(backup_path)
    integrity = check_conn.execute("PRAGMA integrity_check").fetchone()[0]
    check_conn.close()
    assert integrity == "ok"

    # Boot 2: point DATABASE_PATH at restored backup and verify decryption/redaction
    monkeypatch.setattr(database, "DATABASE_PATH", backup_path)
    with TestClient(create_app()):
        convo = database.get_conversation("cid-persist")
        assert convo is not None
        assert convo["agent_address"]["city"] == "Pune"
        assert convo["agent_address"]["line1"] == "Flat 42"
        msgs = database.get_messages("cid-persist")
        assert "[PHONE_REDACTED]" in msgs[0]["message_text"]


def test_docker_and_dockerignore_hygiene():
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    dockerignore = (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8")
    deployment_doc = (PROJECT_ROOT / "docs" / "deployment.md").read_text(encoding="utf-8")

    assert "--workers 1" in dockerfile
    assert "USER appuser" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "/health" in dockerfile

    for excluded in [".env", ".git", ".venv", "frontend/node_modules", "frontend/dist", "data/*.db", "data/raw"]:
        assert excluded in dockerignore

    assert "PRAGMA integrity_check" in deployment_doc
    assert "PII_ENCRYPTION_KEY" in deployment_doc
