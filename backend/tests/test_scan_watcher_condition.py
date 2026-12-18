"""Tests for back-scan condition estimation wiring in the scan watcher.

The estimator is suggest-only and must never affect identification outcome:
estimator failure keeps the card identified, absence of a back means no
estimate, and the settings gate short-circuits the estimator entirely.
"""

import json
import threading
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

# settings_db has a circular import with inventory_db that only resolves when
# inventory_db initializes first (the order the running app uses); the real
# estimation_enabled() imports settings_db at call time.
import app.db.inventory_db  # noqa: F401
import app.db.session_store_db as session_store_db
from app.db import watcher_db
from app.models.card import ConditionEstimate, ConditionMetrics
from app.services.scan_watcher import ScanWatcher


@pytest.fixture
def watcher_env(tmp_path, monkeypatch):
    """Isolated watcher/session DBs, tmp DATA_DIR, and a stub identifier."""
    monkeypatch.setattr(watcher_db, "_SQLITE_PATH", tmp_path / "watcher.db")
    monkeypatch.setattr(watcher_db, "_sqlite_initialized", False)
    watcher_db._init_sqlite()

    monkeypatch.setattr(session_store_db, "_SQLITE_PATH", tmp_path / "session_store.db")
    monkeypatch.setattr(session_store_db, "_sqlite_initialized", False)
    monkeypatch.setattr("app.services.scan_watcher.DATA_DIR", tmp_path / "data")

    identify_result = {
        "top_match": {
            "card": {"name": "Pikachu"},
            "confidence": 97.0,
        },
        "alternatives": [],
        "needs_review": False,
    }
    fake_identifier = MagicMock()
    fake_identifier.identify.return_value = MagicMock(model_dump=MagicMock(return_value=dict(identify_result)))

    scan_dir = tmp_path / "scans"
    scan_dir.mkdir()

    def make_watcher():
        w = ScanWatcher.__new__(ScanWatcher)
        w._prefix = "w9"
        w._watch_dir = scan_dir
        w._image_extensions = {".png", ".jpg"}
        w._language = "en"
        w._game = "pokemon"
        w._mode = "front-back"
        w._move_processed = False
        w._shutting_down = threading.Event()
        w._unpaired_fronts = {}
        return w

    def write_image(name: str) -> "Image.Image":
        p = scan_dir / name
        Image.new("RGB", (60, 84), (30, 60, 140)).save(p)
        return p

    with patch("app.services.identification.CardIdentifier") as mock_cls:
        mock_cls.get_instance.return_value = fake_identifier
        yield {
            "watcher": make_watcher(),
            "scan_dir": scan_dir,
            "write_image": write_image,
            "identifier": fake_identifier,
        }


def _fixture_estimate() -> ConditionEstimate:
    return ConditionEstimate(
        condition="LP",
        score=3.2,
        metrics=ConditionMetrics(
            edge_whitening={"top": 0.02, "right": 0.0, "bottom": 0.061, "left": 0.01},
            corner_whitening={"tl": 0.04, "tr": 0.0, "br": 0.0, "bl": 0.0},
            corners_worn=1,
        ),
    )


def _run_batch(env, files):
    env["watcher"]._process_batch_locked("box-1", files, skip_stability=True)


def _stored_cards() -> list[dict]:
    conn = session_store_db._get_conn()
    try:
        row = conn.execute("SELECT data FROM session_store").fetchone()
    finally:
        conn.close()
    assert row is not None
    return json.loads(row["data"])["cards"]


class TestConditionEstimateWiring:
    def test_odd_front_is_held_for_next_batch(self, watcher_env):
        front1 = watcher_env["write_image"]("img001.png")
        back1 = watcher_env["write_image"]("img002.png")
        front2 = watcher_env["write_image"]("img003.png")

        _run_batch(watcher_env, [front1, back1, front2])
        cards = _stored_cards()
        assert len(cards) == 1
        assert cards[0]["preview"].endswith("img001.png")
        assert watcher_env["watcher"]._unpaired_fronts["box-1"] == front2

        back2 = watcher_env["write_image"]("img004.png")
        _run_batch(watcher_env, [back2])
        cards = _stored_cards()
        assert len(cards) == 2
        assert cards[1]["preview"].endswith("img003.png")
        assert cards[1]["backPreview"].endswith("img004.png")
        assert "box-1" not in watcher_env["watcher"]._unpaired_fronts

    def test_raw_scans_are_archived_for_retraining(self, watcher_env):
        front = watcher_env["write_image"]("img001.png")
        back = watcher_env["write_image"]("img002.png")
        _run_batch(watcher_env, [front, back])

        raw_dir = front.parents[1] / "data" / "raw_cache" / "box-1-raw"
        assert (raw_dir / front.name).read_bytes() == front.read_bytes()
        assert (raw_dir / back.name).read_bytes() == back.read_bytes()

    def test_estimate_attached_to_result(self, watcher_env):
        front = watcher_env["write_image"]("img001.png")
        back = watcher_env["write_image"]("img002.png")
        with patch("app.services.scan_watcher.estimate_condition", return_value=_fixture_estimate()) as est:
            _run_batch(watcher_env, [front, back])
        est.assert_called_once()
        assert est.call_args.kwargs["game"] == "pokemon"
        cards = _stored_cards()
        assert cards[0]["status"] == "identified"
        assert cards[0]["result"]["condition_estimate"]["condition"] == "LP"

    def test_watcher_game_reaches_estimator(self, watcher_env):
        # The estimator only understands the Pokemon back; it needs the game to
        # abstain on a Magic double-faced card, whose "back" is a card front.
        front = watcher_env["write_image"]("img001.png")
        back = watcher_env["write_image"]("img002.png")
        watcher_env["watcher"]._game = "mtg"
        with patch("app.services.scan_watcher.estimate_condition", return_value=None) as est:
            _run_batch(watcher_env, [front, back])
        assert est.call_args.kwargs["game"] == "mtg"

    def test_estimator_failure_keeps_card_identified(self, watcher_env):
        front = watcher_env["write_image"]("img001.png")
        back = watcher_env["write_image"]("img002.png")
        with patch("app.services.scan_watcher.estimate_condition", side_effect=RuntimeError("boom")):
            _run_batch(watcher_env, [front, back])
        cards = _stored_cards()
        assert cards[0]["status"] == "identified"
        assert "condition_estimate" not in cards[0]["result"]

    def test_no_back_means_no_estimate(self, watcher_env):
        watcher_env["watcher"]._mode = "front-only"
        front = watcher_env["write_image"]("img001.png")
        with patch("app.services.scan_watcher.estimate_condition") as est:
            _run_batch(watcher_env, [front])
        est.assert_not_called()
        cards = _stored_cards()
        assert cards[0]["status"] == "identified"
        assert "condition_estimate" not in cards[0]["result"]

    def test_gate_off_skips_estimator(self, watcher_env):
        front = watcher_env["write_image"]("img001.png")
        back = watcher_env["write_image"]("img002.png")
        with (
            patch("app.services.scan_watcher.estimation_enabled", return_value=False),
            patch("app.services.scan_watcher.estimate_condition") as est,
        ):
            _run_batch(watcher_env, [front, back])
        est.assert_not_called()
        cards = _stored_cards()
        assert cards[0]["status"] == "identified"


class TestOnlyImagesInsideTheWatchedFolder:
    def test_extensions_are_limited_to_scan_images(self):
        from app.services.scan_watcher import allowed_extensions

        assert allowed_extensions({".JPG", "png", ".html", ".svg", ".pdf"}) == {".jpg", ".png"}
        assert ".heic" in allowed_extensions({".html"})
        assert ".html" not in allowed_extensions(None)

    def test_symlinks_and_non_images_are_not_picked_up(self, watcher_env, tmp_path):
        watcher = watcher_env["watcher"]
        scan_dir = watcher_env["scan_dir"]
        outside = tmp_path / "private.png"
        Image.new("RGB", (60, 84)).save(outside)
        (scan_dir / "leak.png").symlink_to(outside)
        (scan_dir / "notes.html").write_text("<script>alert(1)</script>")
        good = watcher_env["write_image"]("img001.png")

        assert watcher._accepts(good)
        assert not watcher._accepts(scan_dir / "leak.png")
        assert not watcher._accepts(scan_dir / "notes.html")
        assert not watcher._accepts(outside)

    def test_symlinked_subfolder_is_not_scanned(self, watcher_env, tmp_path):
        watcher = watcher_env["watcher"]
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        Image.new("RGB", (60, 84)).save(elsewhere / "img001.png")
        (watcher_env["scan_dir"] / "Box1").symlink_to(elsewhere, target_is_directory=True)
        batches = []
        watcher._resolve_duplicate_names = lambda subfolder, files: files
        watcher._process_subfolder_batch = lambda subfolder, files, **kw: batches.append((subfolder, files))
        watcher._initial_scan()
        assert batches == []

    def test_undecodable_scan_is_skipped_not_copied_into_uploads(self, watcher_env):
        front = watcher_env["scan_dir"] / "img001.png"
        front.write_bytes(b"<html><script>alert(1)</script></html>")
        _run_batch(watcher_env, [front, watcher_env["write_image"]("img002.png")])

        uploads = watcher_env["scan_dir"].parent / "data" / "uploads" / "watcher" / "w9" / "box-1"
        assert not (uploads / "img001.png").exists()
        assert _stored_cards() == []
        assert watcher_db.is_file_processed(str(front))
        watcher_env["identifier"].identify.assert_not_called()


def _stored_session() -> dict:
    conn = session_store_db._get_conn()
    try:
        row = conn.execute("SELECT data FROM session_store").fetchone()
    finally:
        conn.close()
    return json.loads(row["data"])


class TestWatcherPaths:
    def test_hash_in_a_subfolder_name_gives_url_safe_ids_and_previews(self, watcher_env, tmp_path):
        sub = watcher_env["scan_dir"] / "Box #3?"
        sub.mkdir()
        front = sub / "img#1.png"
        back = sub / "img#2.png"
        for p in (front, back):
            Image.new("RGB", (60, 84), (30, 60, 140)).save(p, format="PNG")
        watcher_env["watcher"]._process_batch_locked("Box #3?", [front, back], skip_stability=True)

        session = _stored_session()
        assert not any(ch in session["id"] for ch in "#?% ")
        assert session["id"].startswith("watcher-w9-box-3-")
        card = session["cards"][0]
        for url in (card["preview"], card["backPreview"]):
            assert not any(ch in url for ch in "#?%")
            assert (tmp_path / "data" / url.removeprefix("/")).is_file()

    def test_an_existing_session_keeps_its_old_id(self, watcher_env):
        session_store_db._init_sqlite()
        conn = session_store_db._get_conn()
        try:
            conn.execute(
                "INSERT INTO session_store (id, user_id, data, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                ("watcher-w9-box-#3", "dev-user", json.dumps({"cards": []}), "2026-12-01", "2026-12-01"),
            )
            conn.commit()
        finally:
            conn.close()
        assert watcher_env["watcher"]._session_id("Box #3") == "watcher-w9-box-#3"
        assert watcher_env["watcher"]._session_id("Box #4").startswith("watcher-w9-box-4-")
        assert watcher_env["watcher"]._session_id("Box 5") == "watcher-w9-box-5"

    def test_heic_is_converted_outside_the_watched_folder(self, watcher_env, tmp_path):
        watcher_env["watcher"]._image_extensions = {".png", ".heic"}
        watcher_env["watcher"]._mode = "front-only"
        front = watcher_env["scan_dir"] / "img001.heic"
        Image.new("RGB", (60, 84), (30, 60, 140)).save(front, format="PNG")
        _run_batch(watcher_env, [front])

        assert sorted(p.name for p in watcher_env["scan_dir"].iterdir()) == ["img001.heic"]
        assert (tmp_path / "data" / "raw_cache" / "box-1-raw" / "img001.jpg").is_file()
        assert _stored_cards()[0]["preview"].endswith("/img001.jpg")


def test_a_symlinked_watch_folder_accepts_events_from_its_real_path(tmp_path):
    real = tmp_path / "real"
    (real / "Box 1").mkdir(parents=True)
    link = tmp_path / "Dropbox"
    link.symlink_to(real, target_is_directory=True)
    scan = real / "Box 1" / "img001.jpg"
    Image.new("RGB", (60, 84)).save(scan)

    watcher = ScanWatcher(slot=0, watch_dir=str(link), debounce_seconds=60)
    try:
        watcher._on_new_file(scan)
        assert watcher._pending == {"Box 1": {scan}}
        assert watcher.get_status()["watch_directory"] == str(link)
    finally:
        watcher.stop()


@pytest.mark.parametrize(("desktop", "expected"), [(True, "Grant Card Lister"), (False, "Grant the terminal/Python")])
def test_mac_permission_error_names_the_app_that_needs_access(tmp_path, monkeypatch, desktop, expected):
    monkeypatch.setattr("app.services.scan_watcher.sys.platform", "darwin")
    monkeypatch.setattr("app.services.scan_watcher.DESKTOP", desktop)
    monkeypatch.setattr("app.services.scan_watcher.os.scandir", MagicMock(side_effect=PermissionError))
    watcher = ScanWatcher(slot=0, watch_dir=str(tmp_path))
    with pytest.raises(PermissionError, match=expected):
        watcher.start()
