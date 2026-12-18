"""Virtual grader router: analyze -> fetch -> adjust lines, on an isolated DB and upload dir."""

import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.services.grader as grader_service
from app.models.grader import AnalysisResult
from app.routers import grader
from tests.grader_helpers import card_rgb, photo, synthetic_photo


@pytest.fixture
def client(inventory_db_path, tmp_path, monkeypatch):
    monkeypatch.setattr(grader_service, "UPLOAD_ROOT", tmp_path / "uploads" / "grader")
    app = FastAPI()
    app.include_router(grader.router)
    with TestClient(app) as c:
        yield c


def _jpeg(image) -> io.BytesIO:
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=95)
    buf.seek(0)
    return buf


@pytest.fixture
def analysis(client) -> AnalysisResult:
    front = synthetic_photo(1000, (48, 48, 48, 48))
    resp = client.post("/api/grader/analyze", files={"front": ("front.jpg", _jpeg(front), "image/jpeg")})
    assert resp.status_code == 200, resp.text
    return AnalysisResult.model_validate(resp.json())


def test_analyze_returns_result_and_writes_image(analysis, tmp_path):
    assert analysis.source == "upload"
    assert analysis.back is None
    front = analysis.front
    assert front is not None
    assert front.image_url == f"/uploads/grader/{analysis.id}/front.jpg"
    assert (tmp_path / "uploads" / "grader" / analysis.id / "front.jpg").is_file()
    assert front.width == 1000 and len(front.corners) == 4 and len(front.edges) == 4
    assert front.centering.lr[0] == pytest.approx(50.0, abs=1.5)
    assert sum(analysis.grade.distribution.values()) == pytest.approx(1.0, abs=1e-6)


def test_moving_inner_line_regrades_and_persists(client, analysis):
    front = analysis.front
    inner = front.lines.inner.model_copy(update={"left": front.lines.inner.left + 20})
    resp = client.post(f"/api/grader/analyses/{analysis.id}/lines", json={"side": "front", "inner": inner.model_dump()})
    assert resp.status_code == 200, resp.text
    moved = AnalysisResult.model_validate(resp.json())
    assert moved.front.centering.lr[0] > front.centering.lr[0] + 5
    assert moved.front.centering.confidence == 1.0
    assert moved.front.auto_lines == front.auto_lines
    assert moved.grade.p10 < analysis.grade.p10

    fetched = client.get(f"/api/grader/analyses/{analysis.id}")
    assert fetched.status_code == 200
    assert AnalysisResult.model_validate(fetched.json()) == moved

    reset = client.post(f"/api/grader/analyses/{analysis.id}/lines", json={"side": "front", "reset": True})
    restored = AnalysisResult.model_validate(reset.json())
    assert restored.front.lines == front.auto_lines
    assert restored.front.centering.lr == front.centering.lr


def test_bad_requests(client, analysis):
    assert client.get("/api/grader/analyses/nope").status_code == 404
    inner = analysis.front.lines.outer.model_dump()  # inner == outer: no border
    resp = client.post(f"/api/grader/analyses/{analysis.id}/lines", json={"side": "front", "inner": inner})
    assert resp.status_code == 422
    resp = client.post(f"/api/grader/analyses/{analysis.id}/lines", json={"side": "back", "reset": True})
    assert resp.status_code == 400


def test_candidate_upsert_keeps_user_fields(inventory_db_path):
    from app.db import grader_db

    grader_db.upsert_candidate({"item_id": "1", "title": "Charizard PSA 9", "price": 100.0, "p10": 0.2, "ev": 5.0})
    grader_db.update_candidate("1", status="bought", actual_grade="10")
    grader_db.upsert_candidate({"item_id": "1", "title": "Charizard PSA 9", "price": 90.0, "p10": 0.3, "ev": 9.0})
    grader_db.upsert_candidate({"item_id": "2", "title": "Blastoise PSA 9", "price": 50.0, "p10": 0.1, "ev": 1.0})

    rows = grader_db.list_candidates("ev")
    assert [r["item_id"] for r in rows] == ["1", "2"]
    assert (rows[0]["status"], rows[0]["actual_grade"], rows[0]["price"]) == ("bought", "10", 90.0)
    assert grader_db.update_candidate("2", status="dismissed")["actual_grade"] is None
    assert [r["item_id"] for r in grader_db.list_candidates("price")] == ["1"]
    assert grader_db.analyzed_item_ids() == {"1", "2"}


def test_phone_sized_photo_is_bounded(tmp_path, monkeypatch):
    import time

    import cv2

    from app.services.grader.rectify import MAX_CARD_W

    monkeypatch.setattr(grader_service, "UPLOAD_ROOT", tmp_path)
    card, mask = card_rgb(2700, (130, 130, 130, 130))

    def analyze(margin: int):
        image = photo(card, mask, margin=margin, rotate_deg=1.0)
        start = time.process_time()
        result = grader_service.analyze_images(image, None, slab=None, analysis_id=f"m{margin}")
        return image.size[0] * image.size[1], time.process_time() - start, result

    threads = cv2.getNumThreads()
    cv2.setNumThreads(1)
    try:
        phone_px, phone_cpu, result = analyze(100)
        huge_px, huge_cpu, _ = analyze(1200)
    finally:
        cv2.setNumThreads(threads)
    assert phone_px > 11_000_000 and huge_px > 2.5 * phone_px
    assert huge_cpu < 1.5 * phone_cpu
    assert result.front is not None and 0.95 * MAX_CARD_W <= result.front.width <= MAX_CARD_W
    assert result.front.centering.lr[0] == pytest.approx(50.0, abs=1.0)
