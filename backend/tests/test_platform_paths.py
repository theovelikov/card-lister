import sqlite3
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

import app.db.database as database
from app.db.base import connect_readonly
from app.services import card_db_install, dev_mode, session_ingest, tesseract
from app.services import grader as grader_service


def _cards_db(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE cards (id TEXT)")
    conn.execute("CREATE TABLE inventory (id TEXT)")
    conn.execute("INSERT INTO cards VALUES ('sv1-1')")
    conn.execute("INSERT INTO inventory VALUES ('row')")
    conn.commit()
    conn.close()
    return path


@pytest.mark.parametrize("folder", ["Cards #2", "Cards ?2", "Jörg %20 Cards"])
def test_read_only_opens_work_in_any_folder_name(tmp_path, monkeypatch, folder):
    db = _cards_db(tmp_path / folder / "cards.db")
    conn = connect_readonly(db)
    try:
        assert conn.execute("SELECT id FROM cards").fetchall() == [("sv1-1",)]
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO cards VALUES ('x')")
    finally:
        conn.close()
    monkeypatch.setattr(database, "DB_PATH", db)
    assert card_db_install.has_cards()
    assert card_db_install.installed_info()["card_count"] == 1
    assert dev_mode._has_inventory_rows(db)


def test_read_only_open_never_creates_a_missing_database(tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        connect_readonly(tmp_path / "Cards #2" / "missing.db")
    assert not (tmp_path / "Cards #2").exists()


def test_grader_saves_and_rereads_images_without_path_based_opencv_io(tmp_path, monkeypatch):
    from tests.grader_helpers import synthetic_photo

    monkeypatch.setattr(grader_service, "UPLOAD_ROOT", tmp_path / "Jörg" / "uploads" / "grader")
    monkeypatch.setattr(
        cv2, "imwrite", lambda *a, **k: pytest.fail("cv2.imwrite cannot write non-ASCII paths on Windows")
    )
    monkeypatch.setattr(cv2, "imread", lambda *a, **k: pytest.fail("cv2.imread cannot read non-ASCII paths on Windows"))
    grader_service.analyze_images(synthetic_photo(), None, slab=None, analysis_id="a1")
    saved = grader_service._image_path("a1", "front")
    assert cv2.imdecode(np.fromfile(saved, dtype=np.uint8), cv2.IMREAD_COLOR) is not None
    assert grader_service.auto_centering_confidence("a1", "front") is not None
    assert grader_service.auto_centering_confidence("missing", "front") is None


def test_tesseract_recheck_finds_a_fresh_install(tmp_path, monkeypatch):
    monkeypatch.delenv("TESSERACT_CMD", raising=False)
    monkeypatch.setattr(tesseract, "_install_locations", list)
    monkeypatch.setenv("PATH", str(tmp_path))
    tesseract._configure()
    assert tesseract.tesseract_info() == {"available": False, "version": None, "path": None}

    binary = tmp_path / "tesseract"
    binary.write_text("#!/bin/sh\necho 'tesseract 5.5.0'\n")
    binary.chmod(0o755)
    try:
        info = tesseract.tesseract_info()
        assert info == {"available": True, "version": "5.5.0", "path": str(binary)}
        assert tesseract.tesseract_available()
    finally:
        monkeypatch.undo()
        tesseract._configure()


def test_tesseract_is_found_in_its_default_install_folder_without_path(tmp_path, monkeypatch):
    binary = tmp_path / "Tesseract-OCR" / "tesseract.exe"
    binary.parent.mkdir()
    binary.write_text("")
    binary.chmod(0o755)
    monkeypatch.delenv("TESSERACT_CMD", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(tesseract, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    assert tesseract._resolve_binary() == str(binary)


def test_parent_closing_stdin_records_a_clean_shutdown_and_stops_the_server(tmp_path, monkeypatch):
    import desktop_entry

    monkeypatch.setattr(session_ingest, "DATA_DIR", tmp_path)
    monkeypatch.setattr(session_ingest, "_shutdown", session_ingest.threading.Event())
    server = SimpleNamespace(should_exit=False)
    monkeypatch.setattr(desktop_entry, "_server", server)
    desktop_entry._parent_gone()
    assert server.should_exit is True
    assert session_ingest._shutdown.is_set()
    assert session_ingest._take_clean_shutdown_flag() is True
