import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from app import database, db_driver
from app.config import settings, validate_startup_config
from app.db_driver import (
    LibsqlCompatConnection,
    TursoAmbiguousWriteError,
    TursoHttpConnection,
)
from app.services.conversation_service import ConversationService
from scripts.migrate_sqlite_to_turso import (
    ensure_target_schema,
    migrate_sqlite_to_target,
)


def _make_hrana_transport(db_path):
    """Simulate Turso Hrana v2 /v2/pipeline HTTP endpoint with per-baton SQLite streams."""
    import threading
    import uuid

    lock = threading.Lock()
    streams: dict[str, sqlite3.Connection] = {}

    # Ensure WAL mode on backing file so concurrent baton streams behave like Turso sqld
    init_conn = sqlite3.connect(db_path, timeout=5.0)
    init_conn.execute("PRAGMA journal_mode = WAL")
    init_conn.close()

    def _encode_cell(v):
        if v is None:
            return {"type": "null"}
        if isinstance(v, int):
            return {"type": "integer", "value": str(v)}
        if isinstance(v, float):
            return {"type": "float", "value": v}
        if isinstance(v, (bytes, bytearray)):
            import base64
            return {"type": "blob", "base64": base64.b64encode(bytes(v)).decode("ascii")}
        return {"type": "text", "value": str(v)}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/pipeline"
        assert request.headers.get("authorization") == "Bearer test-turso-token"
        body = json.loads(request.content.decode("utf-8"))
        baton = body.get("baton") or f"baton-{uuid.uuid4().hex[:8]}"

        results = []
        closed = False
        with lock:
            backing_sqlite = streams.get(baton)
            if backing_sqlite is None:
                backing_sqlite = sqlite3.connect(
                    db_path, timeout=5.0, check_same_thread=False, isolation_level=None
                )
                backing_sqlite.execute("PRAGMA busy_timeout = 5000")
                streams[baton] = backing_sqlite

        for req in body["requests"]:
            rtype = req.get("type")
            if rtype == "close":
                with lock:
                    conn_to_close = streams.pop(baton, None)
                if conn_to_close is not None:
                    conn_to_close.close()
                closed = True
                results.append({"type": "ok", "response": {"type": "close"}})
                continue

            stmt = req["stmt"]
            sql = stmt["sql"]
            args = stmt.get("args") or []
            py_args = []
            for a in args:
                t = a["type"]
                if t == "null":
                    py_args.append(None)
                elif t == "integer":
                    py_args.append(int(a["value"]))
                elif t == "float":
                    py_args.append(float(a["value"]))
                elif t == "blob":
                    import base64
                    py_args.append(base64.b64decode(a["base64"]))
                else:
                    py_args.append(a["value"])

            try:
                cur = backing_sqlite.execute(sql, py_args)
                cols = [{"name": d[0]} for d in (cur.description or [])]
                rows = [[_encode_cell(v) for v in r] for r in cur.fetchall()]
                results.append(
                    {
                        "type": "ok",
                        "response": {
                            "type": "execute",
                            "result": {
                                "cols": cols,
                                "rows": rows,
                                "affected_row_count": cur.rowcount if cur.rowcount >= 0 else 0,
                                "last_insert_rowid": str(cur.lastrowid) if cur.lastrowid else None,
                            },
                        },
                    }
                )
            except sqlite3.Error as exc:
                results.append(
                    {"type": "error", "error": {"message": str(exc)}}
                )

        resp_body = {"results": results}
        if not closed:
            resp_body["baton"] = baton
        return httpx.Response(200, json=resp_body)

    return httpx.MockTransport(handler)


def _patch_turso_http(monkeypatch, transport):
    db_driver._CLIENT_POOL.clear()
    monkeypatch.setattr(settings, "TURSO_DATABASE_URL", "libsql://sim.turso.io")
    monkeypatch.setattr(settings, "TURSO_AUTH_TOKEN", "test-turso-token")
    monkeypatch.setattr(db_driver, "_libsql", None)

    def fake_pool(http_url: str, auth_token: str, timeout: float):
        return httpx.Client(
            transport=transport,
            headers={
                "Authorization": f"Bearer {auth_token}",
                "Content-Type": "application/json",
            },
        )

    monkeypatch.setattr(db_driver, "_get_shared_http_client", fake_pool)


def test_normalize_turso_url_and_missing_token_validation(monkeypatch):
    assert db_driver.normalize_turso_http_url("libsql://my-db.turso.io/") == "https://my-db.turso.io"
    assert db_driver.normalize_turso_http_url("https://my-db.turso.io") == "https://my-db.turso.io"

    monkeypatch.setattr(settings, "REQUIRE_PRODUCTION_CONFIG", True)
    monkeypatch.setattr(settings, "PII_ENCRYPTION_KEY", "k")
    monkeypatch.setattr(settings, "OPS_OPERATOR_USERNAME", "op")
    monkeypatch.setattr(settings, "OPS_OPERATOR_PASSWORD_HASH", "scrypt$00$00")
    monkeypatch.setattr(settings, "OPS_SESSION_SECRET", "secret-at-least-16-chars")
    monkeypatch.setattr(settings, "TURSO_DATABASE_URL", "libsql://my-db.turso.io")
    monkeypatch.setattr(settings, "TURSO_AUTH_TOKEN", "")

    with pytest.raises(RuntimeError, match="TURSO_AUTH_TOKEN"):
        validate_startup_config()


def test_turso_http_transactions_rollback_fk_and_compat_layer(tmp_path, monkeypatch):
    transport = _make_hrana_transport(tmp_path / "turso_tx.db")
    _patch_turso_http(monkeypatch, transport)

    database.init_db()

    # Exception inside context manager must trigger ROLLBACK
    with pytest.raises(RuntimeError, match="boom"):
        with database.get_connection() as conn:
            conn.execute(
                "INSERT INTO conversations (conversation_id, awb, created_at) VALUES (?, ?, ?)",
                ("cid-rollback", "AWB-RB", "2026-12-27T00:00:00+00:00"),
            )
            raise RuntimeError("boom")

    assert database.get_conversation("cid-rollback") is None

    # Foreign-key enforcement across multiple statements on the same stream
    with pytest.raises(sqlite3.IntegrityError):
        with database.get_connection() as conn:
            conn.execute(
                "INSERT INTO messages (conversation_id, sender, message_text, created_at) VALUES (?, ?, ?, ?)",
                ("nonexistent-cid", "customer", "hi", "2026-12-27T00:00:00+00:00"),
            )

    # Multi-statement commit, cursor(), executemany(), executescript(), lastrowid, rowcount
    with database.get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO conversations (conversation_id, awb, created_at) VALUES (?, ?, ?)",
            ("cid-ok", "AWB-OK", "2026-12-27T00:00:00+00:00"),
        )
        assert cur.rowcount == 1
        cur.executemany(
            "INSERT INTO shipment_events (awb, event_type, actor, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            [
                ("AWB-OK", "ev1", "system", "d1", "2026-12-27T00:00:01+00:00"),
                ("AWB-OK", "ev2", "system", "d2", "2026-12-27T00:00:02+00:00"),
            ],
        )
        assert cur.rowcount == 2
        assert cur.lastrowid is not None

    with database.get_connection() as conn:
        conn.executescript(
            "INSERT INTO opt_outs (awb, created_at) VALUES ('AWB-SCRIPT', '2026-12-27T00:00:00+00:00');"
        )
    assert database.is_opted_out("AWB-SCRIPT") is True

    # Concurrent writes under Turso HTTP driver
    database.create_conversation("cid-turso-1", "AWBTURSO1")
    database.save_message("cid-turso-1", "customer", "My phone 9876543210")
    assert "[PHONE_REDACTED]" in database.get_messages("cid-turso-1")[0]["message_text"]

    mock_tms = MagicMock()
    mock_tms.convert_to_prepaid.side_effect = httpx.TimeoutException("Lost response")
    mock_tms.verify_write_outcome.return_value = True
    svc = ConversationService(mock_tms, conversation_id="cid-turso-1")
    svc.process_message("AWBTURSO1", "I want to pay online")
    decision = svc.process_message("AWBTURSO1", "Yes")
    assert decision.action.value == "prepaid"
    assert svc.last_tms_write_failed is False

    def write_event(idx):
        database.add_shipment_event("AWBTURSO1", f"ev_{idx}", "system", f"detail {idx}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(write_event, range(8)))

    assert len(database.get_shipment_events("AWBTURSO1")) == 8


def test_turso_http_reliability_retries_and_ambiguous_writes(monkeypatch):
    monkeypatch.setattr(db_driver.time, "sleep", lambda _s: None)

    # 1. Read-only query retries 429 and succeeds on second attempt
    attempts = {"count": 0}

    def retry_read_handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(429, json={"error": "rate_limited"})
        return httpx.Response(
            200,
            json={
                "baton": "b1",
                "results": [
                    {"type": "ok", "response": {"type": "execute", "result": {"cols": [], "rows": []}}},
                    {
                        "type": "ok",
                        "response": {
                            "type": "execute",
                            "result": {
                                "cols": [{"name": "ok"}],
                                "rows": [[{"type": "integer", "value": "1"}]],
                                "affected_row_count": 0,
                            },
                        },
                    },
                ],
            },
        )

    _patch_turso_http(monkeypatch, httpx.MockTransport(retry_read_handler))
    conn = TursoHttpConnection("libsql://sim.turso.io", "test-turso-token")
    row = conn.execute("SELECT 1 AS ok").fetchone()
    assert row["ok"] == 1
    assert attempts["count"] == 2
    conn.close()

    # 2. Write timeout raises TursoAmbiguousWriteError and NEVER retries
    write_attempts = {"count": 0}

    def write_timeout_handler(request: httpx.Request) -> httpx.Response:
        write_attempts["count"] += 1
        raise httpx.ReadTimeout("Timed out after sending write")

    _patch_turso_http(monkeypatch, httpx.MockTransport(write_timeout_handler))
    conn = TursoHttpConnection("libsql://sim.turso.io", "test-turso-token")
    with pytest.raises(TursoAmbiguousWriteError):
        conn.execute("INSERT INTO opt_outs (awb, created_at) VALUES (?, ?)", ("A1", "2026-01-01"))
    assert write_attempts["count"] == 1

    # 3. Write HTTP 500 raises TursoAmbiguousWriteError and NEVER retries
    write_500_attempts = {"count": 0}

    def write_500_handler(request: httpx.Request) -> httpx.Response:
        write_500_attempts["count"] += 1
        return httpx.Response(500, text="Internal Server Error")

    _patch_turso_http(monkeypatch, httpx.MockTransport(write_500_handler))
    conn = TursoHttpConnection("libsql://sim.turso.io", "test-turso-token")
    with pytest.raises(TursoAmbiguousWriteError):
        conn.execute("INSERT INTO opt_outs (awb, created_at) VALUES (?, ?)", ("A2", "2026-01-01"))
    assert write_500_attempts["count"] == 1

    # 4. Malformed JSON on write raises TursoAmbiguousWriteError
    _patch_turso_http(
        monkeypatch,
        httpx.MockTransport(lambda _req: httpx.Response(200, text="not-json")),
    )
    conn = TursoHttpConnection("libsql://sim.turso.io", "test-turso-token")
    with pytest.raises(TursoAmbiguousWriteError):
        conn.execute("INSERT INTO opt_outs (awb, created_at) VALUES (?, ?)", ("A3", "2026-01-01"))

    # 5. Pre-dispatch ConnectError raises OperationalError
    def connect_fail_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("DNS/TCP failure")

    _patch_turso_http(monkeypatch, httpx.MockTransport(connect_fail_handler))
    conn = TursoHttpConnection("libsql://sim.turso.io", "test-turso-token")
    with pytest.raises(sqlite3.OperationalError, match="Pre-dispatch"):
        conn.execute("SELECT 1")


def test_libsql_compat_connection_mocked(monkeypatch):
    sqlite_backing = sqlite3.connect(":memory:")
    fake_libsql = SimpleNamespace(connect=lambda _url, auth_token: sqlite_backing)
    monkeypatch.setattr(db_driver, "_libsql", fake_libsql)

    with LibsqlCompatConnection("libsql://fake", "tok") as conn:
        conn.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);")
        cur = conn.cursor()
        cur.executemany("INSERT INTO t (name) VALUES (?)", [("a",), ("b",)])
        assert cur.rowcount == 2
        rows = conn.execute("SELECT id, name FROM t ORDER BY id").fetchall()
        assert [dict(r) for r in rows] == [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]


def _build_populated_source(source_db, monkeypatch):
    monkeypatch.setattr(settings, "TURSO_DATABASE_URL", "")
    monkeypatch.setattr(database, "DATABASE_PATH", source_db)
    database.init_db()
    database.create_conversation("cid-mig-1", "AWBMIG1")
    database.create_conversation("cid-mig-2", "AWBMIG2")
    database.save_message("cid-mig-1", "customer", "Deliver tomorrow")
    database.add_opt_out("AWBMIG-OPT")
    database.save_pending_reattempt("cid-mig-1", "AWBMIG1", "2026-12-28", "morning")
    database.add_shipment_event("AWBMIG1", "conversation_started", "system", "Started")
    database.save_idempotent_result("idem-mig-1", "AWBMIG1", "reattempt", {"ok": True})
    database.schedule_reminder(
        conversation_id="cid-mig-1",
        awb="AWBMIG1",
        scheduled_for="2026-12-28T10:00:00+00:00",
    )


def test_migration_empty_nonempty_resume_conflicts_and_integrity(tmp_path, monkeypatch):
    source_db = tmp_path / "source.db"
    _build_populated_source(source_db, monkeypatch)

    # 1. Empty target migration succeeds and verifies counts, hashes, FKs, sequences
    target_db = tmp_path / "target_empty.db"
    target_conn = sqlite3.connect(target_db)
    target_conn.row_factory = sqlite3.Row
    res = migrate_sqlite_to_target(source_db, target_conn=target_conn, dry_run=False)
    assert res["verified"] is True
    assert res["orphans"] == 0
    assert res["target_counts"] == res["source_counts"]
    assert res["sequences"]["messages"] >= 1

    # 2. Non-empty target fails by default (resume=False)
    with pytest.raises(RuntimeError, match="non-empty"):
        migrate_sqlite_to_target(source_db, target_conn=target_conn, dry_run=False)

    # 3. Safe rerun with resume=True passes hash verification
    res_resume = migrate_sqlite_to_target(
        source_db, target_conn=target_conn, dry_run=False, resume=True
    )
    assert res_resume["verified"] is True
    assert res_resume["resumed"] is True

    # 4. Record content mismatch / duplicate PK conflict detected on resume=True
    target_conn.execute(
        "UPDATE conversations SET awb = 'TAMPERED' WHERE conversation_id = 'cid-mig-1'"
    )
    target_conn.commit()
    with pytest.raises(RuntimeError, match="Conflict detected during resume"):
        migrate_sqlite_to_target(
            source_db, target_conn=target_conn, dry_run=False, resume=True
        )
    target_conn.close()

    # 5. Interrupted migration + safe resume completes missing rows
    partial_db = tmp_path / "target_partial.db"
    partial_conn = sqlite3.connect(partial_db)
    partial_conn.row_factory = sqlite3.Row
    ensure_target_schema(partial_conn)
    partial_conn.execute(
        "INSERT INTO conversations (conversation_id, awb, created_at) "
        "SELECT conversation_id, awb, created_at FROM conversations WHERE 0"
    )
    # Copy only cid-mig-1 into partial target
    src_ro = sqlite3.connect(source_db)
    src_ro.row_factory = sqlite3.Row
    c1 = dict(src_ro.execute("SELECT * FROM conversations WHERE conversation_id = 'cid-mig-1'").fetchone())
    src_ro.close()
    cols = ", ".join(c1.keys())
    qs = ", ".join("?" for _ in c1)
    partial_conn.execute(f"INSERT INTO conversations ({cols}) VALUES ({qs})", tuple(c1.values()))
    partial_conn.commit()

    res_partial = migrate_sqlite_to_target(
        source_db, target_conn=partial_conn, dry_run=False, resume=True
    )
    assert res_partial["target_counts"]["conversations"] == 2

    # 6. Unique constraint conflict (reminders.conversation_id) fails instead of silent ignore
    partial_conn.execute(
        "INSERT INTO reminders (id, conversation_id, awb, status, channel, language, scheduled_for, created_at) "
        "VALUES (999, 'cid-mig-2', 'AWBMIG2', 'scheduled', 'web_chat', 'en', '2026-12-28', '2026-12-27')"
    )
    partial_conn.commit()
    # Add a reminder for cid-mig-2 in source with a different id -> UNIQUE(conversation_id) conflict
    monkeypatch.setattr(database, "DATABASE_PATH", source_db)
    database.schedule_reminder("cid-mig-2", "AWBMIG2", "2026-12-29T10:00:00+00:00")
    with pytest.raises(sqlite3.IntegrityError):
        migrate_sqlite_to_target(
            source_db, target_conn=partial_conn, dry_run=False, resume=True
        )
    partial_conn.close()


def test_vercel_selects_turso_http_while_local_and_docker_preserve_libsql(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "TURSO_DATABASE_URL", "libsql://demo-org.turso.io")
    monkeypatch.setattr(settings, "TURSO_AUTH_TOKEN", "test-turso-token")

    fake_inner = MagicMock()
    fake_inner.execute.return_value = SimpleNamespace(description=None, rowcount=0, lastrowid=None)
    fake_libsql = SimpleNamespace(connect=MagicMock(return_value=fake_inner))
    monkeypatch.setattr(db_driver, "_libsql", fake_libsql)

    # 1. Local / Docker (VERCEL and VERCEL_ENV unset) -> native LibsqlCompatConnection
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    local_conn = db_driver.open_connection(tmp_path / "unused.db")
    assert isinstance(local_conn, LibsqlCompatConnection)
    fake_libsql.connect.assert_called_once_with(
        "libsql://demo-org.turso.io", auth_token="test-turso-token"
    )
    fake_inner.execute.assert_called_with("PRAGMA foreign_keys = ON", ())

    # 2. Vercel serverless (VERCEL=1) -> pure-Python TursoHttpConnection (bypasses _libsql)
    fake_libsql.connect.reset_mock()
    monkeypatch.setenv("VERCEL", "1")
    vercel_conn = db_driver.open_connection(tmp_path / "unused.db")
    assert isinstance(vercel_conn, TursoHttpConnection)
    assert vercel_conn.http_url == "https://demo-org.turso.io"
    fake_libsql.connect.assert_not_called()

    # 3. Vercel preview/production (VERCEL_ENV=production) -> TursoHttpConnection
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setenv("VERCEL_ENV", "production")
    vercel_env_conn = db_driver.open_connection(tmp_path / "unused.db")
    assert isinstance(vercel_env_conn, TursoHttpConnection)
    fake_libsql.connect.assert_not_called()


def test_turso_http_auth_binding_and_timeout_errors(monkeypatch):
    # Auth failure (HTTP 401) -> OperationalError (not swallowed)
    def _auth_fail_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == "Bearer bad-token"
        return httpx.Response(401, json={"error": "unauthorized"})

    monkeypatch.setattr(
        db_driver,
        "_get_shared_http_client",
        lambda url, tok, timeout: httpx.Client(
            transport=httpx.MockTransport(_auth_fail_handler),
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
        ),
    )
    conn_auth = TursoHttpConnection("libsql://demo-org.turso.io/", "bad-token")
    assert conn_auth.http_url == "https://demo-org.turso.io"
    with pytest.raises(sqlite3.OperationalError, match="401"):
        conn_auth.execute("SELECT ?", (42,))

    # Timeout on read -> OperationalError; timeout on write -> TursoAmbiguousWriteError
    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=request)

    monkeypatch.setattr(
        db_driver,
        "_get_shared_http_client",
        lambda url, tok, timeout: httpx.Client(
            transport=httpx.MockTransport(_timeout_handler),
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
        ),
    )
    conn_to = TursoHttpConnection("libsql://demo-org.turso.io", "test-token")
    with pytest.raises(sqlite3.OperationalError):
        conn_to.execute("SELECT 1")
    with pytest.raises(TursoAmbiguousWriteError):
        conn_to.execute("INSERT INTO t (x) VALUES (?)", ("val",))
