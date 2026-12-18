import os
from pathlib import Path
from unittest.mock import patch

import pytest

from app.infrastructure.atomic_file import atomic_write_text
from app.services.cache_store import JsonCacheFile


def test_atomic_write_replaces_existing_content(tmp_path: Path):
    destination = tmp_path / "settings.json"
    destination.write_text("old")
    atomic_write_text(destination, "new")
    assert destination.read_text() == "new"
    assert list(tmp_path.glob(".settings.json.*.tmp")) == []


def test_failed_replace_preserves_existing_content_and_cleans_temp(tmp_path: Path):
    destination = tmp_path / "settings.json"
    destination.write_text("old")
    with (
        patch("app.infrastructure.atomic_file.os.replace", side_effect=OSError("disk failure")),
        pytest.raises(OSError, match="disk failure"),
    ):
        atomic_write_text(destination, "new")
    assert destination.read_text() == "old"
    assert list(tmp_path.glob(".settings.json.*.tmp")) == []


def test_json_cache_can_restrict_secret_file_permissions(tmp_path: Path):
    destination = tmp_path / "credentials.json"
    JsonCacheFile(destination, mode=0o600).save({"token": "secret"})
    assert destination.stat().st_mode & 0o777 == 0o600


def test_atomic_write_creates_parent_directories(tmp_path: Path):
    destination = tmp_path / "nested" / "settings.json"
    atomic_write_text(destination, "value")
    assert destination.read_text() == "value"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission semantics")
def test_atomic_write_restricts_existing_file_permissions(tmp_path: Path):
    destination = tmp_path / "credentials.json"
    destination.write_text("old")
    destination.chmod(0o644)
    atomic_write_text(destination, "new", mode=0o600)
    assert destination.stat().st_mode & 0o777 == 0o600
