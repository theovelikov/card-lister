"""Tests for front-scan finish estimation wiring in the scan watcher.

Mirrors test_scan_watcher_condition.py.  The estimator is suggest-only and must
never affect identification outcome: estimator failure keeps the card
identified, and the settings gate short-circuits the estimator entirely.
"""

import json
import threading
from unittest.mock import MagicMock, patch

import pytest

# settings_db has a circular import with inventory_db that only resolves when
# inventory_db initializes first (the order the running app uses); the real
# estimation_enabled() imports settings_db at call time.
import pytest as _pytest
from PIL import Image


@_pytest.fixture(autouse=True)
def _no_body_model(monkeypatch):
    """Keep these tests hermetic: synthetic fixtures must exercise the legacy
    chroma/pattern paths, not whatever learned model file happens to be
    installed in data/."""
    monkeypatch.setattr("app.services.body_finish.body_foil_prob", lambda img: None)


import app.db.inventory_db  # noqa: F401
import app.db.session_store_db as session_store_db
from app.db import watcher_db
from app.models.card import FinishEstimate, FinishMetrics
from app.services.scan_watcher import ScanWatcher

# The identified card must be rich enough that get_available_finishes yields >1
# candidate (a Common -> Normal/Reverse Holo), so the estimator is invoked.
_CARD = {
    "id": "base1-25",
    "name": "Pikachu",
    "number": "25",
    "set_id": "base1",
    "set_name": "Base Set",
    "rarity": "Common",
}


@pytest.fixture
def watcher_env(tmp_path, monkeypatch, inventory_db_path):
    """Isolated watcher/session DBs, tmp DATA_DIR, and a stub identifier."""
    monkeypatch.setattr(watcher_db, "_SQLITE_PATH", tmp_path / "watcher.db")
    monkeypatch.setattr(watcher_db, "_sqlite_initialized", False)
    watcher_db._init_sqlite()

    monkeypatch.setattr(session_store_db, "_SQLITE_PATH", tmp_path / "session_store.db")
    monkeypatch.setattr(session_store_db, "_sqlite_initialized", False)
    monkeypatch.setattr("app.services.scan_watcher.DATA_DIR", tmp_path / "data")
    # Finish estimation is opt-in (default OFF) until calibrated; the wiring
    # tests exercise the enabled path.
    monkeypatch.setattr("app.services.finish_estimation.estimation_enabled", lambda: True)

    identify_result = {
        "top_match": {
            "card": dict(_CARD),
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


def _fixture_estimate() -> FinishEstimate:
    return FinishEstimate(
        finish="Reverse Holo",
        confidence=72.0,
        candidates=["Normal", "Reverse Holo"],
        scores={"Normal": 0.21, "Reverse Holo": 0.58},
        metrics=FinishMetrics(
            body_foil=0.71,
            artwork_foil=0.12,
            body_hue_dispersion=0.93,
            artwork_hue_dispersion=0.10,
            specular_frac=0.14,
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


class TestFinishEstimateWiring:
    def test_estimator_failure_keeps_card_identified(self, watcher_env):
        front = watcher_env["write_image"]("img001.png")
        back = watcher_env["write_image"]("img002.png")
        with patch("app.services.scan_watcher.estimate_finish", side_effect=RuntimeError("boom")):
            _run_batch(watcher_env, [front, back])
        cards = _stored_cards()
        assert cards[0]["status"] == "identified"
        assert "finish_estimate" not in cards[0]["result"]

    def test_gate_off_skips_estimator(self, watcher_env):
        front = watcher_env["write_image"]("img001.png")
        back = watcher_env["write_image"]("img002.png")
        with (
            patch("app.services.finish_estimation.estimation_enabled", return_value=False),
            patch("app.services.scan_watcher.estimate_finish") as est,
        ):
            _run_batch(watcher_env, [front, back])
        est.assert_not_called()
        cards = _stored_cards()
        assert cards[0]["status"] == "identified"

    def test_front_only_still_estimates_finish(self, watcher_env):
        # Finish uses the FRONT scan, so it runs even without a back image.
        watcher_env["watcher"]._mode = "front-only"
        front = watcher_env["write_image"]("img001.png")
        with patch("app.services.scan_watcher.estimate_finish", return_value=_fixture_estimate()) as est:
            _run_batch(watcher_env, [front])
        est.assert_called_once()
        cards = _stored_cards()
        assert cards[0]["status"] == "identified"
        assert cards[0]["result"]["finish_estimate"]["finish"] == "Reverse Holo"

    def test_no_candidates_skips_estimator(self, watcher_env):
        # A card whose finishes cannot be derived (empty dict) yields no
        # candidates, so the estimator is never called.
        watcher_env["watcher"]._mode = "front-only"
        front = watcher_env["write_image"]("img001.png")
        watcher_env["identifier"].identify.return_value = MagicMock(
            model_dump=MagicMock(
                return_value={"top_match": {"card": {}, "confidence": 90.0}, "alternatives": [], "needs_review": False}
            )
        )
        with patch("app.services.scan_watcher.estimate_finish") as est:
            _run_batch(watcher_env, [front])
        est.assert_not_called()
        cards = _stored_cards()
        assert cards[0]["status"] == "identified"
