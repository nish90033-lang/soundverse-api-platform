
import threading
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings


_pool = None
_lock = threading.Lock()


def pool():
    global _pool

    if _pool is None:
        with _lock:
            if _pool is None:
                _pool = ConnectionPool(
                    settings.database_url,
                    min_size=2,
                    max_size=40,
                    kwargs={"row_factory": dict_row},
                    open=True,
                )

    return _pool


def migrate():
    migration_dir = Path(__file__).parent / "migrations"
    files = sorted(migration_dir.glob("*.sql"))

    with psycopg.connect(
        settings.database_url,
        autocommit=True
    ) as conn:
        conn.execute("SELECT pg_advisory_lock(727001)")

        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    name TEXT PRIMARY KEY
                )
            """)

            done = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM schema_migrations"
                ).fetchall()
            }

            for file in files:
                if file.name not in done:
                    with conn.transaction():
                        conn.execute(file.read_text(encoding="utf-8"))

                        conn.execute(
                            "INSERT INTO schema_migrations (name) VALUES (%s)",
                            (file.name,)
                        )

        finally:
            conn.execute("SELECT pg_advisory_unlock(727001)")
def close_pool():
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None