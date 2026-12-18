from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from app.config import APP_VERSION, DATA_DIR
from app.infrastructure.data_restore import pending_dir

FORMAT_VERSION = 1
MANIFEST = "manifest.json"

_EXCLUDED_FILES = {
    "cards.db",
    "cards.db-wal",
    "cards.db-shm",
    "card_db.json",
    "cards.db.installing",
    "cards.db.zst.download",
    "cardkingdom_pricelist.pkl",
    MANIFEST,
}
_EXCLUDED_DIRS = {"card_images", "raw_cache", "sku_backups"}
_EXCLUDED_SUFFIXES = (".zst", ".tmp", ".pytest.json", ".pkl", ".pickle", ".npz", ".npy")
_STORED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".zip", ".npz", ".pkl"}


class RestoreError(ValueError):
    pass


def backup_filename(now: datetime | None = None) -> str:
    return f"card-lister-backup-{(now or datetime.now()).strftime('%Y-%m-%d')}.cardlister"


def _is_excluded(relative: PurePosixPath) -> bool:
    if relative.parts[0] in _EXCLUDED_DIRS:
        return True
    name = relative.name
    return name in _EXCLUDED_FILES or name.endswith(_EXCLUDED_SUFFIXES)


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
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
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
                archive.write(snapshot, str(relative), compress_type=compression)
                snapshot.unlink()
            else:
                archive.write(path, str(relative), compress_type=compression)


def _safe_member_path(info: zipfile.ZipInfo) -> PurePosixPath | None:
    name = info.filename
    if not name or "\\" in name or ":" in name or name.startswith("/"):
        raise RestoreError(f"Backup contains an unsafe path: {name}")
    path = PurePosixPath(name)
    if any(part == ".." for part in path.parts):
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
        manifest = json.loads(archive.read(MANIFEST))
    except KeyError as exc:
        raise RestoreError("This file is not a Card Lister backup (manifest.json is missing).") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RestoreError("The backup's manifest.json is unreadable.") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT_VERSION:
        raise RestoreError("This backup was made by an incompatible version of Card Lister.")
    return manifest


def stage_restore(source: BinaryIO, data_dir: Path | None = None) -> Path:
    data_dir = data_dir or DATA_DIR
    try:
        archive = zipfile.ZipFile(source)
    except zipfile.BadZipFile as exc:
        raise RestoreError("This file is not a Card Lister backup.") from exc
    with archive:
        manifest = _read_manifest(archive)
        members = [(info, _safe_member_path(info)) for info in archive.infolist()]
        staging = Path(tempfile.mkdtemp(prefix=f".{data_dir.name}-restore-", dir=data_dir.parent))
        try:
            for info, relative in members:
                if relative is None or _is_excluded(relative):
                    continue
                dest = _staging_destination(staging, relative)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, dest.open("wb") as out:
                    shutil.copyfileobj(src, out, 1024 * 1024)
            (staging / MANIFEST).write_text(json.dumps(manifest))
            pending = pending_dir(data_dir)
            if pending.exists():
                shutil.rmtree(pending)
            os.replace(staging, pending)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    return pending
