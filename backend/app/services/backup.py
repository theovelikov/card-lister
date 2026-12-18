from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import unicodedata
import zipfile
import zlib
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO

import numpy as np

from app.config import APP_VERSION, DATA_DIR
from app.db.base import connect_readonly
from app.infrastructure.data_restore import pending_dir
from app.services.store_closing import SETTINGS_KEY as STORE_CLOSING_KEY

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
MANIFEST = "manifest.json"

MAX_MANIFEST_BYTES = 64 * 1024
MAX_ENTRIES = 1_000_000
MAX_TOTAL_BYTES = 256 * 1024**3
DISK_HEADROOM_BYTES = 1024**3

_EXCLUDED_FILES = {
    "cards.db",
    "cards.db-wal",
    "cards.db-shm",
    "card_db.json",
    "cards.db.installing",
    "cards.db.zst.download",
    "cardkingdom_pricelist.json",
    "site_config.json",
    "dev_mode.json",
    MANIFEST,
}
_SECRET_PREFIXES = ("ebay_tokens_", "ebay_keys")
_EXCLUDED_DIRS = {"card_images", "raw_cache", "sku_backups"}
_EXCLUDED_SUFFIXES = (".zst", ".tmp", ".pytest.json", ".pkl", ".pickle", ".npz", ".npy")
_STORED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".zip", ".npz", ".pkl"}
_TRAINED_MODELS = {"back_wear_model.npz", "body_finish_model.npz"}
_WINDOWS = os.name == "nt"
_WINDOWS_INVALID = re.compile(r'[<>:"|?*\x00-\x1f]')
_WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"{d}{i}" for d in ("com", "lpt") for i in range(1, 10))}
_SECRET_SETTINGS = ("web_push_vapid_private_key", "web_push_vapid_public_key")
_INVENTORY_DB = "inventory.db"
_WATCHER_SETTINGS = "watcher_settings.json"


class RestoreError(ValueError):
    pass


def backup_filename(now: datetime | None = None) -> str:
    return f"card-lister-backup-{(now or datetime.now()).strftime('%Y-%m-%d')}.cardlister"


def _normalized(part: str) -> str:
    return unicodedata.normalize("NFKC", part).casefold().rstrip(". ")


def _is_excluded(relative: PurePosixPath) -> bool:
    if len(relative.parts) == 1 and relative.name in _TRAINED_MODELS:
        return False
    parts = [_normalized(part) for part in relative.parts]
    if parts[0] in _EXCLUDED_DIRS:
        return True
    name = parts[-1]
    return name in _EXCLUDED_FILES or name.endswith(_EXCLUDED_SUFFIXES) or name.startswith(_SECRET_PREFIXES)


def _is_inventory_db(relative: PurePosixPath) -> bool:
    return len(relative.parts) == 1 and _normalized(relative.name) == _INVENTORY_DB


def _has_table(conn: sqlite3.Connection, table: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None
    )


def _scrub_secrets(db: Path) -> None:
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("PRAGMA secure_delete = ON")
        if _has_table(conn, "settings"):
            conn.execute(
                f"DELETE FROM settings WHERE key IN ({','.join('?' for _ in _SECRET_SETTINGS)})", _SECRET_SETTINGS
            )
        if _has_table(conn, "push_subscriptions"):
            conn.execute("DELETE FROM push_subscriptions")
        conn.commit()
    finally:
        conn.close()


def _clear_pending_jobs(staging: Path) -> None:
    db = staging / _INVENTORY_DB
    if not db.is_file() or not _is_sqlite(db):
        return
    try:
        conn = sqlite3.connect(str(db))
        try:
            if _has_table(conn, "settings"):
                conn.execute("DELETE FROM settings WHERE key = ?", (STORE_CLOSING_KEY,))
                conn.commit()
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise RestoreError("The backup's inventory database is damaged.") from exc


def _is_numeric_model(path: Path) -> bool:
    try:
        with np.load(path, allow_pickle=False) as model:
            return all(model[key].dtype.kind in "biufU" for key in model.files)
    except (OSError, ValueError, zipfile.BadZipFile, zlib.error, EOFError):
        return False


def _drop_unreadable_models(staging: Path) -> None:
    for name in _TRAINED_MODELS:
        path = staging / name
        if path.is_file() and not _is_numeric_model(path):
            logger.warning("Restore skipped %s: it is not a usable trained model", name)
            path.unlink()


def _pause_watchers(staging: Path) -> None:
    path = staging / _WATCHER_SETTINGS
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text())
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        path.unlink()
        return
    watchers = data.get("watchers")
    if isinstance(watchers, list):
        for watcher in watchers:
            if isinstance(watcher, dict):
                watcher["enabled"] = False
    if "watcher_enabled" in data:
        data["watcher_enabled"] = False
    path.write_text(json.dumps(data, indent=2))


def _iter_files(data_dir: Path):
    for root, dirs, files in os.walk(data_dir):
        root_path = Path(root)
        dirs[:] = sorted(d for d in dirs if not (root_path / d).is_symlink())
        for name in sorted(files):
            path = root_path / name
            if path.is_symlink():
                continue
            relative = PurePosixPath(path.relative_to(data_dir).as_posix())
            if not _is_excluded(relative):
                yield path, relative


def _is_sqlite(path: Path) -> bool:
    with path.open("rb") as fh:
        return fh.read(16) == b"SQLite format 3\x00"


def _sqlite_snapshot(source: Path, dest: Path) -> None:
    src = connect_readonly(source)
    try:
        out = sqlite3.connect(str(dest))
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()


def write_backup(target: BinaryIO, data_dir: Path | None = None) -> None:
    data_dir = data_dir or DATA_DIR
    manifest = {"format": FORMAT_VERSION, "app_version": APP_VERSION, "created_at": datetime.now(UTC).isoformat()}
    files = list(_iter_files(data_dir))
    databases = {path for path, _ in files if _is_sqlite(path)}
    sidecars = {Path(f"{db}{suffix}") for db in databases for suffix in ("-wal", "-shm")}
    with (
        tempfile.TemporaryDirectory(prefix="cardlister-backup-") as scratch,
        zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive,
    ):
        archive.writestr(MANIFEST, json.dumps(manifest, indent=2))
        for path, relative in files:
            if path in sidecars:
                continue
            compression = zipfile.ZIP_STORED if path.suffix.lower() in _STORED_SUFFIXES else zipfile.ZIP_DEFLATED
            if path in databases:
                snapshot = Path(scratch) / "snapshot.db"
                _sqlite_snapshot(path, snapshot)
                if _is_inventory_db(relative):
                    _scrub_secrets(snapshot)
                archive.write(snapshot, str(relative), compress_type=compression)
                snapshot.unlink()
            else:
                archive.write(path, str(relative), compress_type=compression)


def _windows_part(part: str) -> str:
    part = _WINDOWS_INVALID.sub("_", part)
    if part != part.rstrip(". "):
        part = f"{part.rstrip('. ')}_"
    if part.split(".", 1)[0].rstrip(" ").casefold() in _WINDOWS_RESERVED:
        part = f"_{part}"
    return part


def restored_name_on_this_os(path: str) -> str | None:
    if not _WINDOWS:
        return None
    return os.sep.join(_windows_part(part) for part in re.split(r"[\\/]", path))


def _local_path(relative: PurePosixPath) -> PurePosixPath:
    if not _WINDOWS:
        return relative
    return PurePosixPath(*(_windows_part(part) for part in relative.parts))


def _safe_member_path(info: zipfile.ZipInfo) -> PurePosixPath | None:
    name = info.filename
    if not name or "\x00" in name or "\\" in name or name.startswith("/"):
        raise RestoreError(f"Backup contains an unsafe path: {name}")
    path = PurePosixPath(name)
    if any(not part.rstrip(". ") for part in path.parts):
        raise RestoreError(f"Backup contains an unsafe path: {name}")
    if stat.S_ISLNK(info.external_attr >> 16):
        raise RestoreError(f"Backup contains a symbolic link: {name}")
    if info.is_dir() or not path.parts:
        return None
    return path


def _staging_destination(staging: Path, relative: PurePosixPath) -> Path:
    dest = staging.joinpath(*relative.parts).resolve()
    if not dest.is_relative_to(staging.resolve()):
        raise RestoreError(f"Backup contains an unsafe path: {relative}")
    return dest


def _read_manifest(archive: zipfile.ZipFile) -> dict:
    try:
        info = archive.getinfo(MANIFEST)
    except KeyError as exc:
        raise RestoreError("This file is not a Card Lister backup (manifest.json is missing).") from exc
    if info.file_size > MAX_MANIFEST_BYTES:
        raise RestoreError("The backup's manifest.json is too large.")
    with archive.open(info) as fh:
        raw = fh.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise RestoreError("The backup's manifest.json is too large.")
    try:
        manifest = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RestoreError("The backup's manifest.json is unreadable.") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT_VERSION:
        raise RestoreError("This backup was made by an incompatible version of Card Lister.")
    return manifest


def _restore_budget(data_dir: Path) -> int:
    free = shutil.disk_usage(data_dir.parent).free
    return max(0, min(MAX_TOTAL_BYTES, free - DISK_HEADROOM_BYTES))


def _too_large(budget: int) -> RestoreError:
    return RestoreError(
        f"This backup expands to more than {budget / 1024**3:.1f} GB, more than Card Lister can restore here. "
        "Free up disk space and try again."
    )


def _copy_limited(src: BinaryIO, out: BinaryIO, used: int, budget: int) -> int:
    while chunk := src.read(1024 * 1024):
        used += len(chunk)
        if used > budget:
            raise _too_large(budget)
        out.write(chunk)
    return used


def stage_restore(source: BinaryIO, data_dir: Path | None = None) -> Path:
    data_dir = data_dir or DATA_DIR
    try:
        archive = zipfile.ZipFile(source)
    except zipfile.BadZipFile as exc:
        raise RestoreError("This file is not a Card Lister backup.") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ENTRIES:
            raise RestoreError(f"This backup has more than {MAX_ENTRIES:,} files.")
        manifest = _read_manifest(archive)
        members = [(info, _safe_member_path(info)) for info in infos]
        wanted = [(info, relative) for info, relative in members if relative is not None and not _is_excluded(relative)]
        budget = _restore_budget(data_dir)
        if sum(info.file_size for info, _ in wanted) > budget:
            raise _too_large(budget)
        staging = Path(tempfile.mkdtemp(prefix=f".{data_dir.name}-restore-", dir=data_dir.parent))
        try:
            used = 0
            for info, relative in wanted:
                local = _local_path(relative)
                dest = _staging_destination(staging, local)
                if dest.exists():
                    logger.warning("Restore skipped %s: it would overwrite %s on this computer", relative, local)
                    continue
                if local != relative:
                    logger.info("Restore renamed %s to %s for this computer", relative, local)
                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with archive.open(info) as src, dest.open("wb") as out:
                        used = _copy_limited(src, out, used, budget)
                except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
                    raise RestoreError(f"The backup is damaged ({relative} could not be read).") from exc
            _clear_pending_jobs(staging)
            _pause_watchers(staging)
            _drop_unreadable_models(staging)
            (staging / MANIFEST).write_text(json.dumps(manifest))
            pending = pending_dir(data_dir)
            if pending.exists():
                shutil.rmtree(pending)
            os.replace(staging, pending)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    return pending
