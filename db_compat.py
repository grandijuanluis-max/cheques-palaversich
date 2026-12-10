"""
Capa de compatibilidad dual SQLite <-> PostgreSQL (Supabase) para Control de Cheques BCRA (Palaversich).

- Si existe la variable de entorno DATABASE_URL (Supabase / Render), conecta a PostgreSQL con psycopg2 y pool persistente.
- Si NO existe DATABASE_URL, utiliza SQLite local (control_cheques.db) para ejecución offline en la Mac/PC.
"""

import os
import re
import sqlite3
import threading
from typing import Any, Iterable, Optional, Set, Tuple

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))
except Exception:
    pass

try:
    import psycopg2
    import psycopg2.extras
    import psycopg2.pool
except ImportError:
    psycopg2 = None  # type: ignore

_PG_POOL = None
_PG_POOL_LOCK = threading.Lock()

DB_PATH = os.path.join(os.path.dirname(__file__), "control_cheques.db")

TABLES_WITH_ID_PK: Set[str] = {
    "cheques_auditados",
    "lotes_bancarios",
    "clientes_presea",
    "usuarios",
}


def get_database_url() -> str:
    url = (os.getenv("DATABASE_URL") or "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


def is_postgres() -> bool:
    return get_database_url().startswith("postgresql://")


def _convert_qmarks_to_percent_s(sql: str) -> str:
    """Convierte placeholders '?' a '%s' respetando literales entre comillas simples y escapando '%' literales."""
    out = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif not in_single and ch == "?":
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def translate_sql_for_postgres(sql: str) -> Tuple[str, bool]:
    """
    Adapta sentencias SQL estilo SQLite a PostgreSQL estándar.
    Retorna (sql_adaptado, retorno_id_agregado).
    """
    s = sql.strip()
    trailing_semi = s.endswith(";")
    if trailing_semi:
        s = s[:-1].rstrip()

    if re.match(r"^\s*CREATE\s+TABLE\b", s, flags=re.IGNORECASE):
        s = re.sub(r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b", "SERIAL PRIMARY KEY", s, flags=re.IGNORECASE)
        s = re.sub(r"\bBLOB\b", "BYTEA", s, flags=re.IGNORECASE)
        s = re.sub(r"\bREAL\b", "DOUBLE PRECISION", s, flags=re.IGNORECASE)
    elif re.match(r"^\s*ALTER\s+TABLE\b", s, flags=re.IGNORECASE):
        s = re.sub(r"\bBLOB\b", "BYTEA", s, flags=re.IGNORECASE)
        s = re.sub(r"\bREAL\b", "DOUBLE PRECISION", s, flags=re.IGNORECASE)

    if re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", s, flags=re.IGNORECASE):
        s = re.sub(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", s, flags=re.IGNORECASE)
        if not re.search(r"\bON\s+CONFLICT\b", s, flags=re.IGNORECASE):
            s = s + " ON CONFLICT DO NOTHING"

    s = _convert_qmarks_to_percent_s(s)

    added_returning = False
    m_ins = re.match(r"^\s*INSERT\s+INTO\s+([a-zA-Z0-9_]+)\b", s, flags=re.IGNORECASE)
    if m_ins and not re.search(r"\bRETURNING\b", s, flags=re.IGNORECASE):
        tbl = m_ins.group(1).lower()
        if tbl in TABLES_WITH_ID_PK:
            s = s + " RETURNING id"
            added_returning = True

    if trailing_semi:
        s += ";"
    return s, added_returning


class PgCursorCompat:
    """Envoltorio de cursor psycopg2 con API compatible con sqlite3.Cursor y reconexión ante sockets inactivos."""

    def __init__(self, raw_cursor: Any, parent_conn: Optional["PgConnectionCompat"] = None):
        self._cur = raw_cursor
        self._parent = parent_conn
        self.lastrowid: Optional[int] = None

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def _run_raw(self, pg_sql: str, params: Optional[Iterable[Any]]):
        if params is None:
            self._cur.execute(pg_sql)
        else:
            p = tuple(params) if not isinstance(params, (tuple, list, dict)) else params
            self._cur.execute(pg_sql, p)

    def execute(self, sql: str, params: Optional[Iterable[Any]] = None) -> "PgCursorCompat":
        pg_sql, added_returning = translate_sql_for_postgres(sql)
        is_read = bool(re.match(r"^\s*(SELECT|EXPLAIN|SHOW)\b", pg_sql, flags=re.IGNORECASE))
        if self._parent is not None:
            if not is_read and self._parent._conn.autocommit:
                self._parent._conn.autocommit = False
        try:
            self._run_raw(pg_sql, params)
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            if self._parent is not None and self._parent._can_retry():
                self._parent._reconnect()
                if not is_read and self._parent._conn.autocommit:
                    self._parent._conn.autocommit = False
                self._cur = self._parent._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
                self._run_raw(pg_sql, params)
            else:
                raise
        if self._parent is not None:
            self._parent._used = True
        if added_returning:
            row = self._cur.fetchone()
            self.lastrowid = int(row["id"]) if row and row.get("id") is not None else None
        else:
            self.lastrowid = None
        return self

    def executemany(self, sql: str, seq_of_params: Iterable[Any]) -> "PgCursorCompat":
        pg_sql, _ = translate_sql_for_postgres(sql)
        pg_sql = re.sub(r"\s+RETURNING\s+id\s*;?$", "", pg_sql, flags=re.IGNORECASE)
        if self._parent is not None and self._parent._conn.autocommit:
            self._parent._conn.autocommit = False
        psycopg2.extras.execute_batch(self._cur, pg_sql, list(seq_of_params), page_size=500)
        return self

    def fetchone(self) -> Any:
        return self._cur.fetchone()

    def fetchall(self) -> list:
        return self._cur.fetchall()

    def close(self) -> None:
        self._cur.close()


class PgConnectionCompat:
    """Envoltorio de conexión psycopg2 con pool persistente y API compatible con sqlite3.Connection."""

    def __init__(self, raw_conn: Any, pool: Any = None):
        self._conn = raw_conn
        self._pool = pool
        self._closed = False
        self._used = False

    def _can_retry(self) -> bool:
        return (self._pool is not None) and (not self._used)

    def _reconnect(self) -> None:
        if self._pool is not None:
            try:
                self._pool.putconn(self._conn, close=True)
            except Exception:
                pass
            self._conn = self._pool.getconn()

    def cursor(self) -> PgCursorCompat:
        return PgCursorCompat(self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor), parent_conn=self)

    def execute(self, sql: str, params: Optional[Iterable[Any]] = None) -> PgCursorCompat:
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self) -> None:
        if not self._conn.autocommit:
            self._conn.commit()
            self._conn.autocommit = True

    def rollback(self) -> None:
        if not self._conn.autocommit:
            self._conn.rollback()
            self._conn.autocommit = True

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._pool is not None:
            try:
                if self._conn.closed:
                    self._pool.putconn(self._conn, close=True)
                else:
                    if not self._conn.autocommit:
                        if self._conn.info.transaction_status != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                            self._conn.rollback()
                        self._conn.autocommit = True
                    self._pool.putconn(self._conn)
            except Exception:
                try:
                    self._pool.putconn(self._conn, close=True)
                except Exception:
                    pass
        else:
            try:
                self._conn.close()
            except Exception:
                pass

    def __enter__(self) -> "PgConnectionCompat":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type:
            self.rollback()
        else:
            self.commit()
        self.close()


def _get_pg_pool():
    global _PG_POOL
    if _PG_POOL is not None:
        return _PG_POOL
    with _PG_POOL_LOCK:
        if _PG_POOL is not None:
            return _PG_POOL
        url = get_database_url()
        kwargs: dict = {
            "connect_timeout": 15,
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        }
        if "sslmode=" not in url and "localhost" not in url and "127.0.0.1" not in url:
            kwargs["sslmode"] = "require"
        _PG_POOL = psycopg2.pool.ThreadedConnectionPool(minconn=2, maxconn=12, dsn=url, **kwargs)
        return _PG_POOL


def _checkout_healthy_pg_conn():
    pool = _get_pg_pool()
    for _ in range(2):
        raw = pool.getconn()
        if raw.closed:
            pool.putconn(raw, close=True)
            continue
        try:
            if not raw.autocommit:
                if raw.info.transaction_status != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                    raw.rollback()
                raw.autocommit = True
            return raw, pool
        except Exception:
            try:
                pool.putconn(raw, close=True)
            except Exception:
                pass
    raw = pool.getconn()
    return raw, pool


def get_connection() -> Any:
    """Devuelve conexión PostgreSQL (Supabase) si DATABASE_URL está configurada, o SQLite local."""
    url = get_database_url()
    if url.startswith("postgresql://"):
        if psycopg2 is None:
            raise RuntimeError(
                "DATABASE_URL está configurada para PostgreSQL, pero falta instalar 'psycopg2-binary'."
            )
        raw, pool = _checkout_healthy_pg_conn()
        db_schema = (os.getenv("DB_SCHEMA") or "").strip()
        if db_schema and re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", db_schema):
            with raw.cursor() as c:
                c.execute(f"SET search_path TO {db_schema}, public;")
            raw.commit()
        return PgConnectionCompat(raw, pool=pool)

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def get_table_columns(conn: Any, table_name: str) -> Set[str]:
    """Devuelve el conjunto de nombres de columna de una tabla (SQLite y PostgreSQL)."""
    if is_postgres():
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = ?",
            (table_name,),
        ).fetchall()
        return {r["column_name"] for r in rows}
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {r["name"] for r in rows}
