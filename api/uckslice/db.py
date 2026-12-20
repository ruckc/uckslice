"""PostgreSQL access layer (psycopg 3 + connection pool).

Call surface: execute / one / all / insert, plus transaction() for multi-statement work.
Placeholders are psycopg's native %s (a literal percent sign must be written %%).
Rows come back as dicts; TIMESTAMPTZ values are rendered as "YYYY-MM-DD HH:MM:SS" (UTC)
strings, matching what the API returned before the move from SQLite.
Nothing outside this module should touch connections directly.
"""
import hashlib
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib import resources

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

# Fixed advisory-lock key serialising migrations across replicas.
MIGRATION_LOCK_KEY = int.from_bytes(hashlib.sha256(b"uckslice-migrations").digest()[:8], "big", signed=True)


def _norm(row):
    if row is None:
        return None
    return {k: (v.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else v)
            for k, v in row.items()}


class _Ops:
    """Statement helpers shared by DB (autocommit per call) and Tx (one transaction)."""

    @contextmanager
    def _conn(self):  # pragma: no cover - overridden
        raise NotImplementedError
        yield

    def execute(self, sql, args=()) -> int:
        """Run a statement; returns the affected row count."""
        with self._conn() as c:
            return c.execute(sql, args).rowcount

    def insert(self, sql, args=()):
        """Run an INSERT ... RETURNING id and return the id."""
        with self._conn() as c:
            return c.execute(sql, args).fetchone()["id"]

    def one(self, sql, args=()):
        with self._conn() as c:
            return _norm(c.execute(sql, args).fetchone())

    def all(self, sql, args=()):
        with self._conn() as c:
            return [_norm(r) for r in c.execute(sql, args).fetchall()]


class Tx(_Ops):
    def __init__(self, conn: Connection):
        self._c = conn

    @contextmanager
    def _conn(self):
        yield self._c


class DB(_Ops):
    def __init__(self, url: str, min_size: int = 1, max_size: int = 10):
        if not url:
            raise RuntimeError("UCKSLICE_DATABASE_URL is not set")
        self.pool = ConnectionPool(url, min_size=min_size, max_size=max_size, kwargs={"row_factory": dict_row},
                                   open=True, timeout=30)
        self.pool.wait()
        self.migrate()

    @contextmanager
    def _conn(self):
        with self.pool.connection() as c:  # commits on success, rolls back on error
            yield c

    @contextmanager
    def transaction(self):
        """All statements on the yielded Tx commit or roll back together."""
        with self.pool.connection() as c:
            with c.transaction():
                yield Tx(c)

    def close(self):
        self.pool.close()

    def migrate(self):
        """Apply api/uckslice/migrations/NNNN_name.sql in order, once each, under an advisory lock."""
        files = sorted((p for p in resources.files("uckslice.migrations").iterdir() if p.name.endswith(".sql")),
                       key=lambda p: p.name)
        with self.transaction() as tx:
            tx.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK_KEY,))
            tx.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                       "version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            done = {r["version"] for r in tx.all("SELECT version FROM schema_migrations")}
            for f in files:
                ver = f.name[:-4]
                if ver in done:
                    continue
                tx.execute(f.read_text())
                tx.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (ver,))
