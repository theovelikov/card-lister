"""Tests for scanner numbering reset detection and renumbering."""

from unittest.mock import patch

import pytest

from app.db import watcher_db
from app.services.scan_watcher import _find_max_file_number, _renumber_file


@pytest.fixture
def watcher_db_path(tmp_path):
    db_path = tmp_path / "watcher.db"
    with patch.object(watcher_db, "_SQLITE_PATH", db_path), patch.object(watcher_db, "_sqlite_initialized", False):
        watcher_db._init_sqlite()
        yield db_path


# ---------------------------------------------------------------------------
# _find_max_file_number
# ---------------------------------------------------------------------------


class TestFindMaxFileNumber:
    def test_ignores_wrong_extensions(self, tmp_path):
        (tmp_path / "image010.txt").write_bytes(b"a")
        (tmp_path / "image002.jpg").write_bytes(b"b")
        assert _find_max_file_number(tmp_path, {".jpg"}) == 2

    def test_no_numbered_files(self, tmp_path):
        (tmp_path / "scan.jpg").write_bytes(b"a")
        assert _find_max_file_number(tmp_path, {".jpg"}) == 0


# ---------------------------------------------------------------------------
# _renumber_file
# ---------------------------------------------------------------------------


class TestRenumberFile:
    def test_extends_padding_when_needed(self, tmp_path):
        f = tmp_path / "image99.jpg"
        f.write_bytes(b"data")
        result = _renumber_file(f, 100)
        assert result.name == "image100.jpg"

    def test_no_number_appends_suffix(self, tmp_path):
        f = tmp_path / "scan.jpg"
        f.write_bytes(b"data")
        result = _renumber_file(f, 1)
        assert result.name == "scan_1.jpg"

    def test_skips_existing(self, tmp_path):
        f = tmp_path / "image001.jpg"
        f.write_bytes(b"data")
        (tmp_path / "image006.jpg").write_bytes(b"existing")
        (tmp_path / "image007.jpg").write_bytes(b"existing2")
        result = _renumber_file(f, 6)
        assert result.name == "image008.jpg"
        assert result.read_bytes() == b"data"


# ---------------------------------------------------------------------------
# ScanWatcher._resolve_duplicate_names
# ---------------------------------------------------------------------------


class TestResolveDuplicateNames:
    def _make_watcher(self):
        from app.services.scan_watcher import ScanWatcher

        with patch.object(ScanWatcher, "__init__", lambda self: None):
            w = ScanWatcher.__new__(ScanWatcher)
            w._image_extensions = {".jpg", ".jpeg", ".png"}
            return w

    def test_true_duplicate_skipped(self, tmp_path, watcher_db_path):
        f = tmp_path / "image001.jpg"
        f.write_bytes(b"same")
        file_hash = watcher_db.file_hash(f)
        watcher_db.record_processed_file(str(f), file_hash, "s1", "test")
        w = self._make_watcher()
        result = w._resolve_duplicate_names("test", [f])
        assert result == []

    def test_different_content_gets_renamed(self, tmp_path, watcher_db_path):
        f = tmp_path / "image001.jpg"
        f.write_bytes(b"original")
        original_hash = watcher_db.file_hash(f)
        watcher_db.record_processed_file(str(f), original_hash, "s1", "test")
        # Simulate scanner writing new content at same path
        f.write_bytes(b"new content")

        processed = tmp_path / "_processed"
        processed.mkdir()
        (processed / "image003.jpg").write_bytes(b"x")

        w = self._make_watcher()
        result = w._resolve_duplicate_names("test", [f])
        assert len(result) == 1
        assert result[0].name == "image004.jpg"
        assert not f.exists()

    def test_multiple_duplicates_renumbered_sequentially(self, tmp_path, watcher_db_path):
        files = []
        for i in range(1, 4):
            f = tmp_path / f"image{i:03d}.jpg"
            f.write_bytes(f"original{i}".encode())
            watcher_db.record_processed_file(str(f), watcher_db.file_hash(f), "s1", "test")
            f.write_bytes(f"new{i}".encode())
            files.append(f)

        processed = tmp_path / "_processed"
        processed.mkdir()
        (processed / "image005.jpg").write_bytes(b"x")

        w = self._make_watcher()
        result = w._resolve_duplicate_names("test", files)
        assert len(result) == 3
        names = [r.name for r in result]
        assert names == ["image006.jpg", "image007.jpg", "image008.jpg"]
