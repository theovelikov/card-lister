from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import requests
import zstandard
from fastapi import HTTPException

from app.config import DATA_DIR
from app.db.base import connect_readonly
from app.infrastructure.atomic_file import atomic_write_text

logger = logging.getLogger(__name__)

DEFAULT_URL = "https://github.com/theovelikov/card-lister/releases/download/card-db-v1/cards.db.zst"
DEFAULT_SHA256 = "73258105580beda2fe29226717eeeca8edaab5a55b61921cb578051777b9a2cc"
DEFAULT_SIZE = 213_241_180
_CHUNK = 1024 * 1024

_lock = threading.Lock()
_status: dict = {"state": "idle", "bytes_done": 0, "bytes_total": 0, "error": None}
_thread: threading.Thread | None = None
_installed_callbacks: list[Callable[[], object]] = []


class CardDbInstallError(Exception):
    pass


def card_db_url() -> str:
    return os.environ.get("CARDLISTER_CARD_DB_URL", "").strip() or DEFAULT_URL


def status() -> dict:
    with _lock:
        return dict(_status)


def _update(**fields) -> None:
    with _lock:
        _status.update(fields)


def fetch_text(url: str) -> str:
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    return response.text


def open_stream(url: str) -> tuple[Iterator[bytes], int]:
    response = requests.get(url, stream=True, timeout=60)
    response.raise_for_status()
    total = int(response.headers.get("content-length") or 0)
    return response.iter_content(chunk_size=_CHUNK), total


def start_install() -> dict:
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return dict(_status)
        _status.update(state="downloading", bytes_done=0, bytes_total=0, error=None)
        _thread = threading.Thread(target=_run, args=(card_db_url(),), name="card-db-install", daemon=True)
        _thread.start()
        return dict(_status)


def wait(timeout: float | None = None) -> None:
    thread = _thread
    if thread is not None:
        thread.join(timeout)


def on_installed(callback: Callable[[], object]) -> None:
    with _lock:
        _installed_callbacks.append(callback)


def _notify_installed() -> None:
    with _lock:
        callbacks = list(_installed_callbacks)
        _installed_callbacks.clear()
    for callback in callbacks:
        try:
            callback()
        except Exception:
            logger.exception("Card database post-install step failed")


OFFLINE_MESSAGE = "Couldn't download — check your internet connection and try again."


def install_error_message(exc: Exception) -> str:
    if isinstance(exc, CardDbInstallError):
        return str(exc)
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return OFFLINE_MESSAGE
    if isinstance(exc, requests.HTTPError):
        code = exc.response.status_code if exc.response is not None else None
        suffix = f" (error {code})" if code else ""
        return f"The download server didn't answer{suffix}. Try again in a few minutes."
    if isinstance(exc, requests.RequestException):
        return OFFLINE_MESSAGE
    if isinstance(exc, OSError):
        return f"Couldn't save the card database on this computer: {exc.strerror or 'disk error'}."
    return "The card database couldn't be installed. Try again."


def _run(url: str) -> None:
    try:
        install(url)
        _update(state="done")
    except Exception as exc:
        logger.exception("Card database install failed")
        _update(state="error", error=install_error_message(exc))
        return
    _notify_installed()


def _download(url: str, dest: Path, max_bytes: int | None) -> str:
    chunks, total = open_stream(url)
    _update(state="downloading", bytes_done=0, bytes_total=total)
    digest = hashlib.sha256()
    done = 0
    with dest.open("wb") as fh:
        for chunk in chunks:
            if not chunk:
                continue
            if max_bytes is not None and done + len(chunk) > max_bytes:
                raise CardDbInstallError("Card database download is larger than expected. Please try again.")
            fh.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            _update(bytes_done=done)
    _update(bytes_total=max(total, done))
    return digest.hexdigest()


def _decompress(source: Path, dest: Path) -> None:
    with source.open("rb") as src, dest.open("wb") as out:
        zstandard.ZstdDecompressor().copy_stream(src, out, read_size=_CHUNK, write_size=_CHUNK)


def _validate(path: Path) -> None:
    try:
        conn = connect_readonly(path)
        try:
            conn.execute("SELECT id FROM cards LIMIT 1").fetchall()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise CardDbInstallError(f"Downloaded card database is not usable: {exc}") from exc


def _checkpoint(path: Path) -> None:
    if not path.exists():
        return
    try:
        conn = sqlite3.connect(str(path))
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
    except sqlite3.Error:
        logger.warning("Could not checkpoint %s before replacing it", path)


def _swap(new_db: Path, target: Path) -> None:
    _checkpoint(target)
    os.replace(new_db, target)
    for suffix in ("-wal", "-shm"):
        Path(f"{target}{suffix}").unlink(missing_ok=True)


def _refresh_after_install() -> None:
    from app.db.database import init_db
    from app.services import languages
    from app.services.card_matching import set_resolution
    from app.services.identification import CardIdentifier, collector_strip, mtg_identify

    init_db()
    languages._catalog_has_language.cache_clear()
    set_resolution._set_resolution_tables.cache_clear()
    collector_strip._code_index.cache_clear()
    mtg_identify._list_twin_id.cache_clear()
    CardIdentifier.rebuild()


def _version_from_url(url: str, digest: str) -> str:
    parts = url.split("/")
    if "download" in parts and parts.index("download") + 1 < len(parts) - 1:
        return parts[parts.index("download") + 1]
    return digest[:12]


def _record_path() -> Path:
    return DATA_DIR / "card_db.json"


def _installed_version() -> str | None:
    try:
        return json.loads(_record_path().read_text()).get("version")
    except (FileNotFoundError, json.JSONDecodeError, AttributeError):
        return None


def install(url: str) -> None:
    from app.db.database import DB_PATH

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    download_path = DATA_DIR / "cards.db.zst.download"
    staging_path = DATA_DIR / "cards.db.installing"
    try:
        if url == DEFAULT_URL:
            expected, max_bytes = DEFAULT_SHA256, DEFAULT_SIZE
        else:
            expected, max_bytes = fetch_text(f"{url}.sha256").split()[0].strip().lower(), None
        actual = _download(url, download_path, max_bytes)
        _update(state="verifying")
        if actual != expected:
            raise CardDbInstallError("Card database download is corrupt (checksum mismatch). Please try again.")
        _update(state="installing")
        _decompress(download_path, staging_path)
        _validate(staging_path)
        _swap(staging_path, DB_PATH)
        atomic_write_text(
            _record_path(),
            json.dumps({"version": _version_from_url(url, actual), "url": url, "sha256": actual}),
        )
        _refresh_after_install()
    finally:
        for leftover in (download_path, staging_path, Path(f"{staging_path}-wal"), Path(f"{staging_path}-shm")):
            leftover.unlink(missing_ok=True)


def installed_info() -> dict:
    from app.db.database import DB_PATH

    size = DB_PATH.stat().st_size if DB_PATH.exists() else 0
    count = 0
    if size:
        try:
            conn = connect_readonly(DB_PATH)
            try:
                count = conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error:
            count = 0
    return {"installed": count > 0, "card_count": count, "version": _installed_version(), "size_bytes": size}


def has_cards() -> bool:
    from app.db.database import DB_PATH

    if not DB_PATH.exists():
        return False
    try:
        conn = connect_readonly(DB_PATH)
        try:
            return conn.execute("SELECT 1 FROM cards LIMIT 1").fetchone() is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def require_card_db() -> None:
    if not has_cards():
        raise HTTPException(
            status_code=409,
            detail="Card database not installed. Download it from Settings to identify cards.",
        )
