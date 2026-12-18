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
