"""Shared SQLite connection helpers for the app's database modules."""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path


def connect(
    db_path: Path,
    *,
    foreign_keys: bool = True,
    create_parent: bool = True,
    functions: dict[str, tuple[int, Callable]] | None = None,
) -> sqlite3.Connection:
    """Open a SQLite connection with the app's standard settings.

    Row access by name, WAL journaling, and (optionally) foreign key
    enforcement. ``functions`` maps SQL function name -> (num_args, callable).
    """
    if create_parent:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    # Wait (rather than immediately raising "database is locked") when another
    # writer holds the lock. WAL allows only one writer at a time, so brief
    # contention between concurrent requests is expected and should block.
    conn.execute("PRAGMA busy_timeout=30000")
    if foreign_keys:
        conn.execute("PRAGMA foreign_keys=ON")
    for name, (nargs, fn) in (functions or {}).items():
        conn.create_function(name, nargs, fn)
    return conn


@contextmanager
def transaction(connect_fn: Callable[[], sqlite3.Connection]) -> Iterator[sqlite3.Connection]:
    """Yield a connection, committing on success and rolling back on error."""
    conn = connect_fn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
