"""Tests for server-side identification of uploaded scan sessions.

The point of the feature is that a drop survives the browser: the session row
exists before identification starts, placeholders hold scan order and chaos-sort
slots, and the job fills them in slice by slice. These cover the parts that are
easy to get subtly wrong -- chunk ordering, pairing, idempotent appends, and a
failing identifier not taking the whole session down with it.
"""

from __future__ import annotations

import sys
import threading
import time
from dataclasses import dataclass
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest

for _mod in ("jwt", "asyncpg", "stripe"):
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()

from fastapi.testclient import TestClient
from PIL import Image

import app.db.inventory_db  # noqa: F401  -- settings_db import-order dependency
import app.db.session_store_db as session_store_db
from app.services import session_ingest


@dataclass
class _FakeUser:
    id: str = "test-user"
    email: str = "test@test.com"
    display_name: str | None = None
    avatar_url: str | None = None


def _jpeg(color: tuple[int, int, int] = (200, 30, 30)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (60, 90), color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def ingest_client(tmp_path, monkeypatch):
    """TestClient with an isolated session store, uploads dir and identifier."""
    monkeypatch.setattr(session_store_db, "_SQLITE_PATH", tmp_path / "session_store.db")
    monkeypatch.setattr(session_store_db, "_SQLITE_DIR", tmp_path)
    monkeypatch.setattr(session_store_db, "_sqlite_initialized", False)
    monkeypatch.setattr(session_store_db, "_store", None)
    monkeypatch.setattr(session_ingest, "DATA_DIR", tmp_path / "data")
    # Jobs queue on a module-level gate. A fresh one per test means a job that
    # outlived an earlier test can't hold this test's jobs off the CPU.
    monkeypatch.setattr(session_ingest, "_ingest_gate", threading.Semaphore(1))

    # Keep the per-card work to just the identify call: orientation and the
    # suggest-only estimators have their own tests.
    monkeypatch.setattr("app.services.orientation.orient_scan", lambda img, side="front": (img.convert("RGB"), 0))
    monkeypatch.setattr("app.services.condition_estimation.estimation_enabled", lambda: False)
    monkeypatch.setattr("app.services.finish_estimation.estimation_enabled", lambda: False)
    monkeypatch.setattr("app.services.price_enrichment.enrich_cards", lambda ids, force=False: {})

    identifier = MagicMock()
    identifier.identify.return_value = MagicMock(
        model_dump=MagicMock(
            return_value={
                "top_match": {"card": {"id": "sv1-1", "name": "Pikachu"}, "confidence": 97.0},
                "alternatives": [],
                "needs_review": False,
                "orientation_correction": 0,
            }
        )
    )
    monkeypatch.setattr("app.services.identification.CardIdentifier.get_instance", lambda: identifier)

    with patch("app.config.settings.local_dev", True):
        from app.auth.dependencies import get_current_user
        from app.main import app

        app.dependency_overrides[get_current_user] = lambda: _FakeUser()
        try:
            with TestClient(app, raise_server_exceptions=False) as client:
                client.identifier = identifier  # type: ignore[attr-defined]
                yield client
        finally:
            app.dependency_overrides.pop(get_current_user, None)
            # Drain before monkeypatch restores the real DATA_DIR/session store:
            # a job thread outliving the fixture would write to the developer's
            # actual session_store.db. The TestClient's lifespan exit has
            # already called request_shutdown(), so jobs stop at their slice.
            for thread in list(session_ingest._jobs.values()):
                thread.join(timeout=30)


def _create(client, **body) -> str:
    resp = client.post("/api/session-store/ingest", json={"name": "Box 9", **body})
    assert resp.status_code == 200, resp.text
    return resp.json()["sessionId"]


def _upload(client, session_id: str, start_index: int, names: list[str], colors: dict[str, tuple] | None = None):
    colors = colors or {}
    files = [("files", (name, _jpeg(*([colors[name]] if name in colors else [])), "image/jpeg")) for name in names]
    resp = client.post(
        f"/api/session-store/{session_id}/scans",
        data={"start_index": str(start_index)},
        files=files,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _start(client, session_id: str):
    resp = client.post(f"/api/session-store/{session_id}/ingest/start")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _wait_ready(client, session_id: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        progress = client.get(f"/api/session-store/{session_id}/status").json()
        if progress["status"] != "identifying":
            return progress
        time.sleep(0.05)
    raise AssertionError(f"Ingest did not finish: {client.get(f'/api/session-store/{session_id}/status').json()}")


def _cards(client, session_id: str) -> list[dict]:
    return client.get(f"/api/session-store/{session_id}").json()["cards"]


# ---------------------------------------------------------------------------
# Session creation + upload
# ---------------------------------------------------------------------------


class TestCreateAndUpload:
    def test_session_exists_and_is_identifying_before_any_scan(self, ingest_client):
        session_id = _create(ingest_client)

        progress = ingest_client.get(f"/api/session-store/{session_id}/status").json()
        assert progress == {
            "status": "identifying",
            "total": 0,
            "identified": 0,
            "errored": 0,
            "pending": 0,
            "updatedAt": progress["updatedAt"],
        }
        # ...and it is listed for the progress pill straight away.
        active = ingest_client.get("/api/session-store/ingest/active").json()["sessions"]
        assert [s["id"] for s in active] == [session_id]

    def test_upload_to_unknown_session_404s(self, ingest_client):
        resp = ingest_client.post(
            "/api/session-store/nope/scans",
            data={"start_index": "0"},
            files=[("files", ("a.jpg", _jpeg(), "image/jpeg"))],
        )
        assert resp.status_code == 404

    def test_traversing_filename_stays_inside_the_session_dir(self, ingest_client, tmp_path):
        session_id = _create(ingest_client)
        _upload(ingest_client, session_id, 0, ["../../../evil.jpg"])

        assert not (tmp_path / "evil.jpg").exists()
        raw = list((tmp_path / "data" / "uploads" / "sessions" / "test-user" / session_id / "raw").iterdir())
        assert [p.name for p in raw] == ["000000__evil.jpg"]

    def test_long_filenames_keep_their_extension(self, ingest_client, tmp_path):
        session_id = _create(ingest_client)
        long_name = "scan " + "x" * 200 + ".JPG"
        _upload(ingest_client, session_id, 0, [long_name])

        raw = list((tmp_path / "data" / "uploads" / "sessions" / "test-user" / session_id / "raw").iterdir())
        assert len(raw) == 1
        assert raw[0].name.startswith("000000__scan_x") and raw[0].name.endswith(".JPG")


# ---------------------------------------------------------------------------
# Placeholders
# ---------------------------------------------------------------------------


class TestPlaceholders:
    def test_out_of_order_chunks_keep_scan_order(self, ingest_client):
        session_id = _create(ingest_client)
        # Chunk 2 lands before chunk 1, as concurrent uploads do.
        _upload(ingest_client, session_id, 2, ["c.jpg", "d.jpg"])
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg"])
        _start(ingest_client, session_id)

        previews = [c["preview"] for c in _cards(ingest_client, session_id)]
        assert [p.rsplit("__", 1)[1] for p in previews] == ["a.jpg", "b.jpg", "c.jpg", "d.jpg"]

    def test_front_back_pairs_by_index(self, ingest_client):
        session_id = _create(ingest_client, mode="front-back")
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg", "c.jpg", "d.jpg"])
        _start(ingest_client, session_id)

        cards = _cards(ingest_client, session_id)
        assert len(cards) == 2
        assert [c["preview"].rsplit("__", 1)[1] for c in cards] == ["a.jpg", "c.jpg"]
        assert [c["backPreview"].rsplit("__", 1)[1] for c in cards] == ["b.jpg", "d.jpg"]

    def test_odd_trailing_scan_becomes_a_front_only_card(self, ingest_client):
        session_id = _create(ingest_client, mode="front-back")
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg", "c.jpg"])
        _start(ingest_client, session_id)

        cards = _cards(ingest_client, session_id)
        assert len(cards) == 2
        assert "backPreview" not in cards[1]

    def test_chaos_sort_slots_count_from_the_start_number(self, ingest_client):
        session_id = _create(ingest_client, chaosSort={"locationLabel": "BOX9", "startNumber": 5})
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg", "c.jpg"])
        _start(ingest_client, session_id)

        cards = _cards(ingest_client, session_id)
        assert [c["storage"] for c in cards] == [
            {"locationLabel": "BOX9", "position": 5},
            {"locationLabel": "BOX9", "position": 6},
            {"locationLabel": "BOX9", "position": 7},
        ]

    def test_start_is_idempotent(self, ingest_client):
        session_id = _create(ingest_client)
        _upload(ingest_client, session_id, 0, ["a.jpg"])

        assert _start(ingest_client, session_id)["added"] == 1
        assert _start(ingest_client, session_id)["added"] == 0
        assert len(_cards(ingest_client, session_id)) == 1


# ---------------------------------------------------------------------------
# The job
# ---------------------------------------------------------------------------


class TestIngestJob:
    def test_cards_identify_and_the_session_goes_ready(self, ingest_client):
        session_id = _create(ingest_client)
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg"])
        _start(ingest_client, session_id)

        progress = _wait_ready(ingest_client, session_id)
        assert progress == {
            "status": "ready",
            "total": 2,
            "identified": 2,
            "errored": 0,
            "pending": 0,
            "updatedAt": progress["updatedAt"],
        }

        cards = _cards(ingest_client, session_id)
        assert [c["status"] for c in cards] == ["identified", "identified"]
        assert cards[0]["result"]["top_match"]["card"]["name"] == "Pikachu"
        # The preview is repointed from the raw upload to the enhanced copy.
        assert "/raw/" not in cards[0]["preview"]

    def test_a_failing_identifier_errors_the_card_not_the_session(self, ingest_client):
        ingest_client.identifier.identify.side_effect = RuntimeError("index cold")

        session_id = _create(ingest_client)
        _upload(ingest_client, session_id, 0, ["a.jpg"])
        _start(ingest_client, session_id)

        progress = _wait_ready(ingest_client, session_id)
        assert progress["status"] == "ready"
        assert progress["errored"] == 1
        assert _cards(ingest_client, session_id)[0]["status"] == "error"

    def test_a_second_drop_appends_without_renumbering_the_first(self, ingest_client):
        session_id = _create(ingest_client, chaosSort={"locationLabel": "BOX9", "startNumber": 1})
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg"])
        _start(ingest_client, session_id)
        _wait_ready(ingest_client, session_id)

        _upload(ingest_client, session_id, 2, ["c.jpg"])
        assert _start(ingest_client, session_id)["added"] == 1
        _wait_ready(ingest_client, session_id)

        cards = _cards(ingest_client, session_id)
        assert [c["storage"]["position"] for c in cards] == [1, 2, 3]
        assert all(c["status"] == "identified" for c in cards)

    def test_resume_ignores_sessions_created_after_boot(self, ingest_client):
        """Startup resume runs after the ~18s index warmup, so it fires long
        after the server starts serving. It must not "resume" a session the
        user just created and mark the drop finished while scans are still
        uploading."""
        session_id = _create(ingest_client)

        _run(session_ingest.resume_interrupted_jobs())
        for thread in list(session_ingest._jobs.values()):
            thread.join(timeout=10)

        assert ingest_client.get(f"/api/session-store/{session_id}/status").json()["status"] == "identifying"

    def _park_as_interrupted(self, client, monkeypatch, resume_count: int) -> str:
        """A session the resume pass will consider: created before boot, left
        mid-identification, with its resume budget already spent."""
        session_id = _create(client)
        store = session_store_db.get_session_store()
        session = _run(store.get_session("test-user", session_id))
        session.setdefault("ingest", {})["resumeCount"] = resume_count
        _run(store.upsert_session("test-user", session, session_store_db._build_summary(session), "identifying"))
        # The upsert deliberately never moves created_at, and the resume pass
        # only considers sessions that predate this boot.
        conn = session_store_db._get_conn()
        conn.execute("UPDATE session_store SET created_at = ? WHERE id = ?", ("1970-01-01T00:00:00+00:00", session_id))
        conn.commit()
        conn.close()
        # Bookkeeping only: a real job would find no pending cards and settle the
        # session to "ready", which would hide what the next resume decides.
        monkeypatch.setattr(session_ingest, "start_job", lambda *a, **k: True)
        return session_id

    def test_a_restart_does_not_cost_a_session_its_resume_budget(self, ingest_client, monkeypatch):
        """A dev-server reload leaves a drop "identifying" exactly like a crash
        does. Charging both is what marked healthy drops "failed" after three
        edits under app/ -- MTG2-5 died that way with 155 scans still to go."""
        session_id = self._park_as_interrupted(ingest_client, monkeypatch, session_ingest.MAX_RESUMES)

        for _ in range(3):
            session_ingest.request_shutdown()  # what the lifespan does on reload
            session_ingest._shutdown.clear()  # ...and what the next boot does
            _run(session_ingest.resume_interrupted_jobs())

        assert ingest_client.get(f"/api/session-store/{session_id}/status").json()["status"] == "identifying"
        session = _run(session_store_db.get_session_store().get_session("test-user", session_id))
        assert session["ingest"]["resumeCount"] == session_ingest.MAX_RESUMES

    def test_a_crash_still_spends_the_resume_budget(self, ingest_client, monkeypatch):
        """No clean-shutdown flag means the last exit was a fault, and a session
        that keeps taking the process down is poison, not unlucky."""
        session_id = self._park_as_interrupted(ingest_client, monkeypatch, session_ingest.MAX_RESUMES)

        session_ingest._clean_shutdown_flag().unlink(missing_ok=True)
        _run(session_ingest.resume_interrupted_jobs())

        assert ingest_client.get(f"/api/session-store/{session_id}/status").json()["status"] == "failed"

    def test_resume_only_reprocesses_pending_cards(self, ingest_client):
        session_id = _create(ingest_client)
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg"])
        _start(ingest_client, session_id)
        _wait_ready(ingest_client, session_id)

        calls_before = ingest_client.identifier.identify.call_count

        # Simulate a restart with one card left pending.
        store = session_store_db.get_session_store()
        session = _run(store.get_session("test-user", session_id))
        session["cards"][1]["status"] = "pending"
        session["cards"][1].pop("result", None)
        _run(store.upsert_session("test-user", session, session_store_db._build_summary(session), "identifying"))

        session_ingest.start_job("test-user", session_id)
        _wait_ready(ingest_client, session_id)

        assert ingest_client.identifier.identify.call_count == calls_before + 1
        assert all(c["status"] == "identified" for c in _cards(ingest_client, session_id))


_SLOW = (20, 20, 220)


@pytest.fixture
def slow_card(ingest_client, monkeypatch):
    monkeypatch.setattr(session_ingest, "PERSIST_INTERVAL_SECONDS", 0.0)
    release = threading.Event()
    fast = ingest_client.identifier.identify.return_value

    def identify(image, **kwargs):
        if image.getpixel((30, 45))[2] > 150:
            release.wait(timeout=20)
        return fast

    ingest_client.identifier.identify.side_effect = identify
    yield release
    release.set()


def _wait_for(client, session_id: str, predicate, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        progress = client.get(f"/api/session-store/{session_id}/status").json()
        if predicate(progress):
            return progress
        time.sleep(0.05)
    raise AssertionError(client.get(f"/api/session-store/{session_id}/status").json())


class TestSlowCards:
    def test_finished_cards_land_while_a_slow_one_is_still_identifying(self, ingest_client, slow_card):
        session_id = _create(ingest_client)
        _upload(ingest_client, session_id, 0, ["a.jpg", "slow.jpg", "c.jpg"], {"slow.jpg": _SLOW})
        _start(ingest_client, session_id)

        progress = _wait_for(ingest_client, session_id, lambda p: p["identified"] == 2)
        assert progress["status"] == "identifying"
        assert progress["pending"] == 1

        slow_card.set()
        assert _wait_ready(ingest_client, session_id)["identified"] == 3

    def test_skipping_a_stuck_card_finishes_the_drop_and_frees_the_queue(self, ingest_client, slow_card):
        stuck_id = _create(ingest_client)
        _upload(ingest_client, stuck_id, 0, ["a.jpg", "slow.jpg"], {"slow.jpg": _SLOW})
        _start(ingest_client, stuck_id)
        _wait_for(ingest_client, stuck_id, lambda p: p["identified"] == 1)

        queued_id = _create(ingest_client)
        _upload(ingest_client, queued_id, 0, ["b.jpg"])
        _start(ingest_client, queued_id)

        slow = next(c for c in _cards(ingest_client, stuck_id) if c["status"] == "pending")
        resp = ingest_client.post(f"/api/session-store/{stuck_id}/ingest/skip", json={"cardIds": [slow["id"]]})
        assert resp.json() == {"skipped": 1, "pending": 0}

        assert _wait_ready(ingest_client, stuck_id, timeout=10)["total"] == 1
        assert _wait_ready(ingest_client, queued_id, timeout=10)["identified"] == 1
        assert not slow_card.is_set()
        assert [c["status"] for c in _cards(ingest_client, stuck_id)] == ["identified"]
        assert _start(ingest_client, stuck_id)["added"] == 0

    def test_stop_skips_every_pending_card_of_a_stalled_drop(self, ingest_client):
        session_id = _create(ingest_client)
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg"])
        _start(ingest_client, session_id)
        _wait_ready(ingest_client, session_id)

        store = session_store_db.get_session_store()
        session = _run(store.get_session("test-user", session_id))
        session["cards"][1]["status"] = "pending"
        session["cards"][1].pop("result", None)
        _run(store.upsert_session("test-user", session, session_store_db._build_summary(session), "failed"))

        resp = ingest_client.post(f"/api/session-store/{session_id}/ingest/skip", json={"cardIds": []})
        assert resp.json() == {"skipped": 1, "pending": 0}
        progress = ingest_client.get(f"/api/session-store/{session_id}/status").json()
        assert (progress["status"], progress["total"], progress["pending"]) == ("ready", 1, 0)

    def test_identified_cards_cannot_be_skipped(self, ingest_client):
        session_id = _create(ingest_client)
        _upload(ingest_client, session_id, 0, ["a.jpg"])
        _start(ingest_client, session_id)
        _wait_ready(ingest_client, session_id)

        card_id = _cards(ingest_client, session_id)[0]["id"]
        resp = ingest_client.post(f"/api/session-store/{session_id}/ingest/skip", json={"cardIds": [card_id]})
        assert resp.json() == {"skipped": 0, "pending": 0}
        assert len(_cards(ingest_client, session_id)) == 1


class TestClientSavesCannotOrphanScans:
    """A client rebuilds the session from its own model on every save, and that
    model has no room for the ingest bookkeeping. Losing it severed cards from
    their uploaded scans, which made a stalled drop unresumable (``/ingest/start``
    would have appended a duplicate of the whole thing) and turned ``swap-sides``
    into a no-op on every session the review page had ever been opened on.
    """

    @staticmethod
    def _stripped(session: dict) -> dict:
        """The session as the old client would have PUT it back."""
        return {
            **{k: v for k, v in session.items() if k != "ingest"},
            "cards": [{k: v for k, v in c.items() if k not in ("ingestFront", "ingestBack")} for c in session["cards"]],
        }

    def test_a_full_upsert_keeps_the_ingest_bookkeeping(self, ingest_client):
        session_id = _create(ingest_client, mode="front-back")
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg"])
        _start(ingest_client, session_id)
        _wait_ready(ingest_client, session_id)

        session = ingest_client.get(f"/api/session-store/{session_id}").json()
        stripped = self._stripped(session)
        resp = ingest_client.put(
            f"/api/session-store/{session_id}",
            json={"session": stripped, "summary": {"name": stripped["name"], "cardCount": 1, "identifiedCount": 1}},
        )
        assert resp.status_code == 200, resp.text

        after = ingest_client.get(f"/api/session-store/{session_id}").json()
        assert after["ingest"]["mode"] == "front-back"
        assert (after["cards"][0]["ingestFront"], after["cards"][0]["ingestBack"]) == (0, 1)
        # And the card is still swappable, which is what the markers are for.
        assert ingest_client.post(f"/api/session-store/{session_id}/swap-sides", json={"cardIds": []}).json() == {
            "swapped": 1,
            "skipped": 0,
        }
        _wait_ready(ingest_client, session_id)

    def test_a_stalled_drop_resumes_instead_of_duplicating_itself(self, ingest_client):
        session_id = _create(ingest_client, mode="front-back")
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg", "c.jpg", "d.jpg"])
        _start(ingest_client, session_id)
        _wait_ready(ingest_client, session_id)

        # A session as it was left on disk: job stopped with one card pending,
        # then a client save erased every marker and the ingest block.
        store = session_store_db.get_session_store()
        session = self._stripped(_run(store.get_session("test-user", session_id)))
        session["cards"][1]["status"] = "pending"
        session["cards"][1].pop("result", None)
        session["cards"][1]["preview"] = session["cards"][1]["preview"].replace(f"{session_id}/", f"{session_id}/raw/")
        _run(store.upsert_session("test-user", session, session_store_db._build_summary(session), "failed"))

        resumed = _start(ingest_client, session_id)
        assert resumed["added"] == 0, "the drop was duplicated instead of resumed"
        assert resumed["restoredMarkers"] == 4
        _wait_ready(ingest_client, session_id)

        cards = _cards(ingest_client, session_id)
        assert len(cards) == 2
        assert all(c["status"] == "identified" for c in cards)
        assert [(c["ingestFront"], c["ingestBack"]) for c in cards] == [(0, 1), (2, 3)]

    def test_a_card_removed_in_review_is_not_resurrected_by_a_resume(self, ingest_client):
        session_id = _create(ingest_client)
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg"])
        _start(ingest_client, session_id)
        _wait_ready(ingest_client, session_id)

        session = self._stripped(ingest_client.get(f"/api/session-store/{session_id}").json())
        session["cards"] = session["cards"][:1]
        resp = ingest_client.put(
            f"/api/session-store/{session_id}",
            json={"session": session, "summary": {"name": session["name"], "cardCount": 1, "identifiedCount": 1}},
        )
        assert resp.status_code == 200, resp.text

        assert _start(ingest_client, session_id)["added"] == 0
        _wait_ready(ingest_client, session_id)
        assert len(_cards(ingest_client, session_id)) == 1

    def test_scans_the_server_never_stored_are_left_alone(self, ingest_client):
        """Watcher, legacy and combined sessions have no uploaded scans, so
        there is nothing to point a marker at and nothing to rebuild."""
        session_id = _create(ingest_client)
        session = {
            "id": session_id,
            "name": "watcher-ish",
            "cards": [{"id": "c1", "preview": "/uploads/watcher/w0/box/img.png", "status": "identified"}],
        }
        assert session_ingest.backfill_ingest_markers("test-user", session_id, session) == 0
        assert "ingest" not in session
        assert "ingestFront" not in session["cards"][0]


class TestSwapSides:
    def test_swap_reidentifies_from_the_new_front(self, ingest_client):
        session_id = _create(ingest_client, mode="front-back")
        _upload(ingest_client, session_id, 0, ["a.jpg", "b.jpg"])
        _start(ingest_client, session_id)
        _wait_ready(ingest_client, session_id)

        before = _cards(ingest_client, session_id)[0]
        calls_before = ingest_client.identifier.identify.call_count

        resp = ingest_client.post(f"/api/session-store/{session_id}/swap-sides", json={"cardIds": []})
        assert resp.json() == {"swapped": 1, "skipped": 0}

        progress = _wait_ready(ingest_client, session_id)
        assert progress["identified"] == 1
        assert ingest_client.identifier.identify.call_count == calls_before + 1

        after = _cards(ingest_client, session_id)[0]
        assert after["preview"].rsplit("__", 1)[1] == before["backPreview"].rsplit("__", 1)[1]
        assert after["backPreview"].rsplit("__", 1)[1] == before["preview"].rsplit("__", 1)[1]

    def test_front_only_cards_are_skipped(self, ingest_client):
        session_id = _create(ingest_client)
        _upload(ingest_client, session_id, 0, ["a.jpg"])
        _start(ingest_client, session_id)
        _wait_ready(ingest_client, session_id)

        resp = ingest_client.post(f"/api/session-store/{session_id}/swap-sides", json={"cardIds": []})
        assert resp.json() == {"swapped": 0, "skipped": 1}
        # A no-op swap must not park the session in "identifying" forever.
        assert ingest_client.get(f"/api/session-store/{session_id}/status").json()["status"] == "ready"


def _run(coro):
    """Await a store coroutine from the (synchronous) test body."""
    import anyio

    holder: dict = {}

    async def _wrap():
        holder["value"] = await coro

    anyio.run(_wrap)
    return holder["value"]


class TestOnlyImagesReachUploads:
    @pytest.mark.parametrize("name", ["card.html", "card.svg", "card.htm", "notes.txt", "card"])
    def test_non_image_uploads_are_refused(self, ingest_client, tmp_path, name):
        session_id = _create(ingest_client)
        resp = ingest_client.post(
            f"/api/session-store/{session_id}/scans",
            data={"start_index": "0"},
            files=[("files", (name, b"<script>alert(1)</script>", "image/png"))],
        )
        assert resp.status_code == 400
        raw = tmp_path / "data" / "uploads" / "sessions" / "test-user" / session_id / "raw"
        assert not raw.exists() or not any(raw.iterdir())

    def test_uppercase_heic_and_webp_are_accepted(self, ingest_client):
        session_id = _create(ingest_client)
        assert _upload(ingest_client, session_id, 0, ["IMG_0001.HEIC", "scan.webp"])["stored"] == 2

    def test_undecodable_scan_errors_without_a_preview_copy(self, ingest_client, tmp_path):
        session_id = _create(ingest_client)
        resp = ingest_client.post(
            f"/api/session-store/{session_id}/scans",
            data={"start_index": "0"},
            files=[("files", ("a.jpg", b"<html><script>alert(1)</script></html>", "image/jpeg"))],
        )
        assert resp.status_code == 200
        _start(ingest_client, session_id)

        progress = _wait_ready(ingest_client, session_id)
        assert progress["errored"] == 1
        session_dir = tmp_path / "data" / "uploads" / "sessions" / "test-user" / session_id
        assert sorted(p.name for p in session_dir.iterdir()) == ["raw"]
        ingest_client.identifier.identify.assert_not_called()
        assert _cards(ingest_client, session_id)[0]["errorReason"] == "unreadable"
