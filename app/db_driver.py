import base64
import hashlib
import os
import socket
import sqlite3
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import settings

try:
    import libsql as _libsql  # Official Turso Python SDK (wheels for Python <= 3.13)
except ImportError:  # pragma: no cover - e.g., Python 3.14 local env
    _libsql = None


class TursoAmbiguousWriteError(sqlite3.OperationalError):
    """Raised when a write request was dispatched over HTTP and its outcome is unknown."""


class DictRow(Mapping):
    """Row object compatible with sqlite3.Row (supports row['col'], row[idx], dict(row))."""

    def __init__(self, columns: list[str], values: list[Any]):
        self._columns = list(columns)
        self._values = list(values)
        self._index = {col: idx for idx, col in enumerate(self._columns)}

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        if key in self._index:
            return self._values[self._index[key]]
        raise KeyError(key)

    def __iter__(self):
        return iter(self._columns)

    def __len__(self):
        return len(self._columns)

    def keys(self):
        return list(self._columns)


def is_turso_configured() -> bool:
    """Return True when a remote Turso libSQL URL is configured."""
    return bool(settings.TURSO_DATABASE_URL)


def is_vercel_serverless() -> bool:
    """Return True when executing in Vercel's serverless runtime."""
    return os.getenv("VERCEL") == "1" or bool(os.getenv("VERCEL_ENV"))


def normalize_turso_http_url(url: str) -> str:
    """Convert libsql:// URLs to https:// for Hrana HTTP pipeline requests."""
    cleaned = url.strip().rstrip("/")
    if cleaned.startswith("libsql://"):
        return "https://" + cleaned[len("libsql://"):]
    return cleaned


def _categorize_network_error(exc: Exception) -> str:
    """Map network/socket exceptions to sanitized categories without secrets or hostnames."""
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
    if isinstance(exc, httpx.HTTPError):
        return "http_error"
    if isinstance(exc, socket.gaierror):
        return "dns_gaierror"
    if isinstance(exc, OSError):
        if exc.errno == 16:
            return "os_error_ebusy"
        return f"os_error_{exc.errno}" if exc.errno is not None else "os_error"
    return type(exc).__name__


def diagnose_turso_connectivity() -> dict[str, Any]:
    """
    Safely test DNS resolution and outbound HTTPS connectivity to Turso.
    Never exposes the database URL, hostname, auth token, or raw error strings.
    """
    if not is_turso_configured():
        return {
            "configured": False,
            "mode": "sqlite",
            "dns_ok": False,
            "dns_error_category": None,
            "https_ok": False,
            "https_status": None,
            "https_error_category": None,
        }

    mode = "turso_http" if (is_vercel_serverless() or _libsql is None) else "libsql"
    http_url = normalize_turso_http_url(settings.TURSO_DATABASE_URL)
    parsed = urlparse(http_url)
    hostname = parsed.hostname

    dns_ok = False
    dns_error_category = None
    if not hostname or parsed.scheme != "https":
        dns_error_category = "invalid_url_format"
    else:
        try:
            socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
            dns_ok = True
        except Exception as exc:
            dns_error_category = _categorize_network_error(exc)

    https_ok = False
    https_status = None
    https_error_category = None
    if not settings.TURSO_AUTH_TOKEN:
        https_error_category = "missing_auth_token"
    elif dns_error_category == "invalid_url_format":
        https_error_category = "invalid_url_format"
    else:
        try:
            with httpx.Client(
                headers={
                    "Authorization": f"Bearer {settings.TURSO_AUTH_TOKEN}",
                    "Content-Type": "application/json",
                },
                timeout=httpx.Timeout(connect=5.0, read=5.0, write=5.0, pool=5.0),
            ) as client:
                resp = client.post(
                    f"{http_url}/v2/pipeline",
                    json={
                        "requests": [
                            {"type": "execute", "stmt": {"sql": "SELECT 1"}},
                            {"type": "close"},
                        ]
                    },
                )
            https_status = resp.status_code
            https_ok = 200 <= resp.status_code < 300
            if not https_ok:
                https_error_category = f"http_{resp.status_code}"
        except Exception as exc:
            https_error_category = _categorize_network_error(exc)

    return {
        "configured": True,
        "mode": mode,
        "dns_ok": dns_ok,
        "dns_error_category": dns_error_category,
        "https_ok": https_ok,
        "https_status": https_status,
        "https_error_category": https_error_category,
    }


def _encode_hrana_arg(value: Any) -> dict:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": "1" if value else "0"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, (bytes, bytearray)):
        return {
            "type": "blob",
            "base64": base64.b64encode(bytes(value)).decode("ascii"),
        }
    return {"type": "text", "value": str(value)}


def _decode_hrana_cell(cell: dict) -> Any:
    ctype = cell.get("type")
    if ctype == "null":
        return None
    if ctype == "integer":
        return int(cell["value"])
    if ctype == "float":
        return float(cell["value"])
    if ctype == "blob":
        return base64.b64decode(cell["base64"])
    return cell.get("value")


def _is_read_only_sql(sql: str) -> bool:
    """Return True if the SQL statement is a pure read/inspection query."""
    stripped = sql.lstrip()
    while stripped.startswith("--") or stripped.startswith("/*"):
        if stripped.startswith("--"):
            nl = stripped.find("\n")
            stripped = stripped[nl + 1:].lstrip() if nl != -1 else ""
        else:
            end = stripped.find("*/")
            stripped = stripped[end + 2:].lstrip() if end != -1 else ""
    upper = stripped.upper()
    return upper.startswith(("SELECT", "PRAGMA", "EXPLAIN"))


def _split_sql_script(script: str) -> list[str]:
    """Split a multi-statement SQL script into individual statements safely."""
    statements: list[str] = []
    buf: list[str] = []
    for line in script.splitlines(keepends=True):
        buf.append(line)
        candidate = "".join(buf)
        if sqlite3.complete_statement(candidate):
            cleaned = candidate.strip()
            if cleaned:
                statements.append(cleaned)
            buf = []
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def _raise_sqlite_error(message: str):
    upper = message.upper()
    if "UNIQUE" in upper or "FOREIGN KEY" in upper or "CONSTRAINT" in upper:
        raise sqlite3.IntegrityError(message)
    raise sqlite3.OperationalError(message)


# Shared httpx.Client pool keyed by (http_url, auth_hash, timeout) for connection reuse.
_CLIENT_POOL: dict[tuple[str, str, float], httpx.Client] = {}
_CLIENT_POOL_LOCK = threading.Lock()


def _get_shared_http_client(http_url: str, auth_token: str, timeout: float) -> httpx.Client:
    token_hash = hashlib.sha256(auth_token.encode("utf-8")).hexdigest()[:16]
    key = (http_url, token_hash, timeout)
    with _CLIENT_POOL_LOCK:
        client = _CLIENT_POOL.get(key)
        if client is None or client.is_closed:
            client = httpx.Client(
                headers={
                    "Authorization": f"Bearer {auth_token}",
                    "Content-Type": "application/json",
                },
                timeout=httpx.Timeout(connect=5.0, read=timeout, write=timeout, pool=5.0),
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
            _CLIENT_POOL[key] = client
        return client


class TursoHttpCursor:
    """DB-API cursor backed by Turso Hrana v2 HTTP pipeline."""

    def __init__(
        self,
        connection: "TursoHttpConnection | None" = None,
        rows: list[DictRow] | None = None,
        rowcount: int = -1,
        lastrowid: int | None = None,
    ):
        self._connection = connection
        self._rows = rows or []
        self._pos = 0
        self.rowcount = rowcount
        self.lastrowid = lastrowid

    def execute(self, sql: str, params: tuple | list = ()) -> "TursoHttpCursor":
        if self._connection is None:
            raise sqlite3.ProgrammingError("Cursor is not bound to a connection")
        new_cur = self._connection.execute(sql, params)
        self._rows = new_cur._rows
        self._pos = 0
        self.rowcount = new_cur.rowcount
        self.lastrowid = new_cur.lastrowid
        return self

    def executemany(
        self, sql: str, seq_of_params: Sequence[tuple | list]
    ) -> "TursoHttpCursor":
        if self._connection is None:
            raise sqlite3.ProgrammingError("Cursor is not bound to a connection")
        new_cur = self._connection.executemany(sql, seq_of_params)
        self._rows = new_cur._rows
        self._pos = 0
        self.rowcount = new_cur.rowcount
        self.lastrowid = new_cur.lastrowid
        return self

    def fetchone(self) -> DictRow | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[DictRow]:
        remaining = self._rows[self._pos:]
        self._pos = len(self._rows)
        return remaining

    def close(self):
        self._rows = []
        self._pos = 0


class TursoHttpConnection:
    """
    SQLite-compatible connection for remote Turso Cloud over Hrana v2 HTTP.

    Transaction & FK mechanism:
    - Uses Turso's official `/v2/pipeline` interactive stream `baton` so all
      statements inside a connection/transaction execute on the same server-side
      SQLite connection state.
    - Whenever a stream starts (`self._baton is None`), `PRAGMA foreign_keys = ON`
      is executed on that stream so foreign-key enforcement never depends on a
      previous closed HTTP request.
    - Write statements automatically issue `BEGIN` on the active stream if not
      already in a transaction; `commit()` issues `COMMIT` + `close`, and
      `rollback()` (or an exception exiting `__exit__`) issues `ROLLBACK` + `close`.
    - Ambiguous post-dispatch write failures raise `TursoAmbiguousWriteError` and
      are NEVER automatically retried. Only pure read-only queries outside an
      active write transaction retry on transient network/429/5xx errors.
    """

    def __init__(self, url: str, auth_token: str, timeout: float = 15.0):
        self.http_url = normalize_turso_http_url(url)
        self.auth_token = auth_token
        self.timeout = timeout
        self._client = _get_shared_http_client(self.http_url, auth_token, timeout)
        self._owns_client = False
        self._baton: str | None = None
        self._base_url: str | None = None
        self._in_transaction: bool = False
        self._closed: bool = False

    def _endpoint_url(self) -> str:
        base = (self._base_url or self.http_url).rstrip("/")
        return f"{base}/v2/pipeline"

    def _post_pipeline(
        self,
        requests_list: list[dict[str, Any]],
        *,
        is_write: bool,
        allow_retry: bool = False,
    ) -> dict[str, Any]:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")

        payload: dict[str, Any] = {"requests": requests_list}
        if self._baton is not None:
            payload["baton"] = self._baton

        max_attempts = 3 if (allow_retry and not is_write and not self._in_transaction) else 1
        last_exc: Exception | None = None

        for attempt in range(max_attempts):
            try:
                response = self._client.post(self._endpoint_url(), json=payload)
            except (httpx.ConnectTimeout, httpx.ConnectError) as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    time.sleep(0.1 * (2 ** attempt))
                    continue
                raise sqlite3.OperationalError(
                    f"Pre-dispatch Turso connection failure: {exc}"
                ) from exc
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    time.sleep(0.1 * (2 ** attempt))
                    continue
                if is_write:
                    raise TursoAmbiguousWriteError(
                        f"Ambiguous Turso write outcome after transport error: {exc}"
                    ) from exc
                raise sqlite3.OperationalError(
                    f"Turso transport error: {exc}"
                ) from exc

            status = response.status_code
            if status in (429, 502, 503, 504) and attempt + 1 < max_attempts:
                time.sleep(0.1 * (2 ** attempt))
                continue

            if status >= 500:
                if is_write:
                    raise TursoAmbiguousWriteError(
                        f"Ambiguous Turso write outcome (HTTP {status})"
                    )
                raise sqlite3.OperationalError(f"Turso HTTP {status} server error")

            if status >= 400:
                raise sqlite3.OperationalError(f"Turso HTTP {status} client error")

            try:
                body = response.json()
            except ValueError as exc:
                if is_write:
                    raise TursoAmbiguousWriteError(
                        "Malformed JSON in Turso response during write"
                    ) from exc
                raise sqlite3.OperationalError("Malformed JSON in Turso response") from exc

            if not isinstance(body, dict) or not isinstance(body.get("results"), list):
                if is_write:
                    raise TursoAmbiguousWriteError(
                        "Malformed Turso Hrana pipeline response structure"
                    )
                raise sqlite3.OperationalError(
                    "Malformed Turso Hrana pipeline response structure"
                )

            if "baton" in body:
                self._baton = body["baton"]
            if body.get("base_url"):
                self._base_url = body["base_url"]
            return body

        raise sqlite3.OperationalError(f"Turso request failed: {last_exc}")

    @staticmethod
    def _parse_execute_result(result_item: dict[str, Any]) -> TursoHttpCursor:
        if result_item.get("type") == "error":
            err = result_item.get("error") or {}
            _raise_sqlite_error(err.get("message", "Turso query error"))

        exec_res = (result_item.get("response") or {}).get("result") or {}
        cols = [
            col.get("name", f"col_{i}")
            for i, col in enumerate(exec_res.get("cols") or [])
        ]
        raw_rows = exec_res.get("rows") or []
        rows = [
            DictRow(cols, [_decode_hrana_cell(cell) for cell in r])
            for r in raw_rows
        ]
        affected = int(exec_res.get("affected_row_count") or 0)
        raw_last_id = exec_res.get("last_insert_rowid")
        lastrowid = int(raw_last_id) if raw_last_id is not None else None
        return TursoHttpCursor(
            rows=rows, rowcount=affected, lastrowid=lastrowid
        )

    def _build_stmt(self, sql: str, params: tuple | list = ()) -> dict[str, Any]:
        stmt: dict[str, Any] = {"sql": sql}
        if params:
            stmt["args"] = [_encode_hrana_arg(p) for p in params]
        return stmt

    def cursor(self) -> TursoHttpCursor:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        return TursoHttpCursor(connection=self)

    def execute(self, sql: str, params: tuple | list = ()) -> TursoHttpCursor:
        is_read = _is_read_only_sql(sql)
        upper_cmd = sql.lstrip().upper()
        is_tx_control = upper_cmd.startswith(("BEGIN", "COMMIT", "ROLLBACK"))

        requests_list: list[dict[str, Any]] = []
        fk_prefix = False
        begin_prefix = False

        if self._baton is None:
            requests_list.append(
                {"type": "execute", "stmt": {"sql": "PRAGMA foreign_keys = ON"}}
            )
            fk_prefix = True

        if not is_read and not is_tx_control and not self._in_transaction:
            requests_list.append({"type": "execute", "stmt": {"sql": "BEGIN"}})
            begin_prefix = True

        requests_list.append({"type": "execute", "stmt": self._build_stmt(sql, params)})

        body = self._post_pipeline(
            requests_list,
            is_write=(not is_read),
            allow_retry=is_read,
        )
        results = body["results"]
        idx = 0
        if fk_prefix:
            if results[idx].get("type") == "error":
                _raise_sqlite_error(
                    (results[idx].get("error") or {}).get("message", "PRAGMA error")
                )
            idx += 1
        if begin_prefix:
            if results[idx].get("type") == "error":
                _raise_sqlite_error(
                    (results[idx].get("error") or {}).get("message", "BEGIN error")
                )
            self._in_transaction = True
            idx += 1

        cur = self._parse_execute_result(results[idx])
        cur._connection = self
        return cur

    def executemany(
        self, sql: str, seq_of_params: Sequence[tuple | list]
    ) -> TursoHttpCursor:
        params_list = list(seq_of_params)
        if not params_list:
            return TursoHttpCursor(connection=self, rowcount=0)

        is_read = _is_read_only_sql(sql)
        requests_list: list[dict[str, Any]] = []
        fk_prefix = False
        begin_prefix = False

        if self._baton is None:
            requests_list.append(
                {"type": "execute", "stmt": {"sql": "PRAGMA foreign_keys = ON"}}
            )
            fk_prefix = True

        if not is_read and not self._in_transaction:
            requests_list.append({"type": "execute", "stmt": {"sql": "BEGIN"}})
            begin_prefix = True

        for params in params_list:
            requests_list.append(
                {"type": "execute", "stmt": self._build_stmt(sql, params)}
            )

        body = self._post_pipeline(
            requests_list,
            is_write=(not is_read),
            allow_retry=False,
        )
        results = body["results"]
        idx = 0
        if fk_prefix:
            if results[idx].get("type") == "error":
                _raise_sqlite_error(
                    (results[idx].get("error") or {}).get("message", "PRAGMA error")
                )
            idx += 1
        if begin_prefix:
            if results[idx].get("type") == "error":
                _raise_sqlite_error(
                    (results[idx].get("error") or {}).get("message", "BEGIN error")
                )
            self._in_transaction = True
            idx += 1

        total_rowcount = 0
        last_rowid = None
        for res_item in results[idx:]:
            cur = self._parse_execute_result(res_item)
            if cur.rowcount >= 0:
                total_rowcount += cur.rowcount
            if cur.lastrowid is not None:
                last_rowid = cur.lastrowid

        return TursoHttpCursor(
            connection=self, rowcount=total_rowcount, lastrowid=last_rowid
        )

    def executescript(self, sql_script: str) -> TursoHttpCursor:
        statements = _split_sql_script(sql_script)
        if not statements:
            return TursoHttpCursor(connection=self, rowcount=0)
        if self._in_transaction:
            self.commit()
        requests_list: list[dict[str, Any]] = []
        if self._baton is None:
            requests_list.append(
                {"type": "execute", "stmt": {"sql": "PRAGMA foreign_keys = ON"}}
            )
        for stmt in statements:
            requests_list.append({"type": "execute", "stmt": {"sql": stmt}})
        body = self._post_pipeline(requests_list, is_write=True, allow_retry=False)
        for item in body["results"]:
            self._parse_execute_result(item)
        return TursoHttpCursor(connection=self, rowcount=-1)

    def commit(self):
        if self._closed:
            return
        if self._in_transaction and self._baton is not None:
            try:
                self._post_pipeline(
                    [
                        {"type": "execute", "stmt": {"sql": "COMMIT"}},
                        {"type": "close"},
                    ],
                    is_write=True,
                    allow_retry=False,
                )
            finally:
                self._in_transaction = False
                self._baton = None

    def rollback(self):
        if self._closed:
            return
        if self._in_transaction and self._baton is not None:
            try:
                self._post_pipeline(
                    [
                        {"type": "execute", "stmt": {"sql": "ROLLBACK"}},
                        {"type": "close"},
                    ],
                    is_write=True,
                    allow_retry=False,
                )
            finally:
                self._in_transaction = False
                self._baton = None

    def close(self):
        if self._closed:
            return
        try:
            if self._baton is not None:
                try:
                    self._post_pipeline(
                        [{"type": "close"}],
                        is_write=False,
                        allow_retry=False,
                    )
                except Exception:
                    pass
        finally:
            self._baton = None
            self._in_transaction = False
            self._closed = True
            if self._owns_client:
                self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()
        return False


class LibsqlCompatCursor:
    """Wrap official libsql cursor so rows support dict(row) and row['col']."""

    def __init__(self, inner_cursor, connection: "LibsqlCompatConnection | None" = None):
        self._inner = inner_cursor
        self._connection = connection
        self._cols = (
            [d[0] for d in inner_cursor.description]
            if getattr(inner_cursor, "description", None)
            else []
        )

    @property
    def rowcount(self) -> int:
        return getattr(self._inner, "rowcount", -1)

    @property
    def lastrowid(self) -> int | None:
        return getattr(self._inner, "lastrowid", None)

    def execute(self, sql: str, params: tuple | list = ()) -> "LibsqlCompatCursor":
        if self._connection is None:
            raise sqlite3.ProgrammingError("Cursor is not bound to a connection")
        new_cur = self._connection.execute(sql, params)
        self._inner = new_cur._inner
        self._cols = new_cur._cols
        return self

    def executemany(
        self, sql: str, seq_of_params: Sequence[tuple | list]
    ) -> "LibsqlCompatCursor":
        if self._connection is None:
            raise sqlite3.ProgrammingError("Cursor is not bound to a connection")
        new_cur = self._connection.executemany(sql, seq_of_params)
        self._inner = new_cur._inner
        self._cols = new_cur._cols
        return self

    def _wrap(self, row):
        if row is None:
            return None
        if isinstance(row, DictRow):
            return row
        if self._cols:
            return DictRow(self._cols, list(row))
        return row

    def fetchone(self):
        return self._wrap(self._inner.fetchone())

    def fetchall(self):
        return [self._wrap(r) for r in self._inner.fetchall()]

    def close(self):
        close_fn = getattr(self._inner, "close", None)
        if callable(close_fn):
            close_fn()


class LibsqlCompatConnection:
    """Wrap official libsql.connect() connection to match sqlite3.Row semantics."""

    def __init__(self, url: str, auth_token: str):
        self._conn = _libsql.connect(url, auth_token=auth_token)

    def cursor(self) -> LibsqlCompatCursor:
        return LibsqlCompatCursor(self._conn.cursor(), connection=self)

    def execute(self, sql: str, params: tuple | list = ()) -> LibsqlCompatCursor:
        cur = self._conn.execute(sql, tuple(params) if params else ())
        return LibsqlCompatCursor(cur, connection=self)

    def executemany(
        self, sql: str, seq_of_params: Sequence[tuple | list]
    ) -> LibsqlCompatCursor:
        cur = self._conn.executemany(sql, [tuple(p) for p in seq_of_params])
        return LibsqlCompatCursor(cur, connection=self)

    def executescript(self, sql_script: str) -> LibsqlCompatCursor:
        exec_script = getattr(self._conn, "executescript", None)
        if callable(exec_script):
            cur = exec_script(sql_script)
            return LibsqlCompatCursor(cur, connection=self)
        last_cur = None
        for stmt in _split_sql_script(sql_script):
            last_cur = self.execute(stmt)
        return last_cur if last_cur is not None else self.cursor()

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()
        return False


def open_connection(local_db_path: Path):
    """
    Open a database connection for either remote Turso Cloud or local SQLite.

    - Remote Turso (`TURSO_DATABASE_URL` set): uses official `libsql` driver when
      available (Python <= 3.13 / Docker / Vercel) or pure-Python Hrana v2 HTTP
      fallback (`TursoHttpConnection`), enforcing `PRAGMA foreign_keys = ON`.
    - Local SQLite (`TURSO_DATABASE_URL` unset): uses stdlib `sqlite3` with
      WAL mode, `busy_timeout = 5000`, and `PRAGMA foreign_keys = ON`.
    """
    if is_turso_configured():
        url = settings.TURSO_DATABASE_URL
        token = settings.TURSO_AUTH_TOKEN
        if not token:
            raise RuntimeError(
                "TURSO_AUTH_TOKEN is required when TURSO_DATABASE_URL is set."
            )
        if is_vercel_serverless() or _libsql is None:
            return TursoHttpConnection(url, token)
        conn = LibsqlCompatConnection(url, token)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    local_db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(local_db_path, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection
