"""Watcher DB – tracks which scanned files have already been processed.

Uses a dedicated SQLite database (watcher.db) to avoid contention
with session_store.db.  Follows the same _get_conn / _init_sqlite
pattern used elsewhere in this codebase.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from app.config import DATA_DIR
from app.db import base

_SQLITE_DIR = DATA_DIR
_SQLITE_PATH = _SQLITE_DIR / "watcher.db"
_sqlite_initialized = False


def _get_conn() -> sqlite3.Connection:
    return base.connect(_SQLITE_PATH, foreign_keys=False)


def _init_sqlite() -> None:
    global _sqlite_initialized
    if _sqlite_initialized:
        return
    conn = _get_conn()
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS watcher_processed_files (
                file_path TEXT PRIMARY KEY,
                file_hash TEXT NOT NULL,
                session_id TEXT,
                subfolder TEXT NOT NULL,
                processed_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'success'
            );

            CREATE INDEX IF NOT EXISTS idx_watcher_subfolder
                ON watcher_processed_files(subfolder);

            CREATE TABLE IF NOT EXISTS watcher_consumed_subfolders (
                subfolder TEXT PRIMARY KEY,
                consumed_at TEXT NOT NULL
            );
        """)
        conn.commit()
    finally:
        conn.close()
    _sqlite_initialized = True


def _ensure_init() -> None:
    _init_sqlite()


def file_hash(path: Path) -> str:
    """Compute a fast SHA-256 hash of a file's contents."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_file_processed(file_path: str) -> bool:
    _ensure_init()
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT 1 FROM watcher_processed_files WHERE file_path = ?",
            (file_path,),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def get_stored_hash(file_path: str) -> str | None:
    """Return the stored SHA-256 hash for a previously processed file, or None."""
    _ensure_init()
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT file_hash FROM watcher_processed_files WHERE file_path = ?",
            (file_path,),
        ).fetchone()
        return row["file_hash"] if row else None
    finally:
        conn.close()


def record_processed_file(
    file_path: str,
    file_hash_val: str,
    session_id: str,
    subfolder: str,
    status: str = "success",
) -> None:
    _ensure_init()
    conn = _get_conn()
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO watcher_processed_files
                (file_path, file_hash, session_id, subfolder, processed_at, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                file_path,
                file_hash_val,
                session_id,
                subfolder,
                datetime.now(UTC).isoformat(),
                status,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def count_processed_in_subfolder(subfolder: str) -> int:
    _ensure_init()
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM watcher_processed_files WHERE subfolder = ? AND status = 'success'",
            (subfolder,),
        ).fetchone()
        return row["cnt"] if row else 0
    finally:
        conn.close()


def get_stats() -> dict:
    """Return aggregate stats from the processed files table."""
    _ensure_init()
    conn = _get_conn()
    try:
        row = conn.execute(
            """
            SELECT
                COUNT(*) as files_processed,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) as errors,
                COUNT(DISTINCT session_id) as sessions_created
            FROM watcher_processed_files
            """
        ).fetchone()
        return {
            "files_processed": row["files_processed"] if row else 0,
            "errors": row["errors"] if row else 0,
            "sessions_created": row["sessions_created"] if row else 0,
        }
    finally:
        conn.close()


def get_error_summary() -> list[dict]:
    """Return per-subfolder error counts for files that still exist on disk."""
    _ensure_init()
    conn = _get_conn()
    try:
        rows = conn.execute(
            """
            SELECT subfolder, COUNT(*) as error_count
            FROM watcher_processed_files
            WHERE status = 'error'
            GROUP BY subfolder
            ORDER BY subfolder
            """
        ).fetchall()
        return [{"subfolder": r["subfolder"], "error_count": r["error_count"]} for r in rows]
    finally:
        conn.close()


def clear_error_files(subfolder: str | None = None) -> int:
    """Delete error records so the watcher can retry them."""
    _ensure_init()
    conn = _get_conn()
    try:
        if subfolder:
            cur = conn.execute(
                "DELETE FROM watcher_processed_files WHERE status = 'error' AND subfolder = ? COLLATE NOCASE",
                (subfolder,),
            )
        else:
            cur = conn.execute("DELETE FROM watcher_processed_files WHERE status = 'error'")
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def clear_processed_files(subfolder: str | None = None) -> int:
    _ensure_init()
    conn = _get_conn()
    try:
        if subfolder:
            cur = conn.execute(
                "DELETE FROM watcher_processed_files WHERE subfolder = ?",
                (subfolder,),
            )
            conn.execute(
                "DELETE FROM watcher_consumed_subfolders WHERE subfolder = ?",
                (subfolder,),
            )
        else:
            cur = conn.execute("DELETE FROM watcher_processed_files")
            conn.execute("DELETE FROM watcher_consumed_subfolders")
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def mark_subfolder_consumed(subfolder: str) -> None:
    _ensure_init()
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO watcher_consumed_subfolders (subfolder, consumed_at) VALUES (?, ?)",
            (subfolder, datetime.now(UTC).isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def is_subfolder_consumed(subfolder: str) -> bool:
    _ensure_init()
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT 1 FROM watcher_consumed_subfolders WHERE subfolder = ?",
            (subfolder,),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def get_subfolders_for_session(session_id: str) -> list[str]:
    _ensure_init()
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT DISTINCT subfolder FROM watcher_processed_files WHERE session_id = ?",
            (session_id,),
        ).fetchall()
        return [r["subfolder"] for r in rows]
    finally:
        conn.close()
