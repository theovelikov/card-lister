"""Grader eBay ingest + PSA 9 regrade finder, with every eBay call mocked."""

from __future__ import annotations

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.services.grader as grader_service
from app.models.grader import AnalysisResult, Comps, GradeEstimate
from app.routers import grader
from app.services.cache_store import JsonCacheFile
from app.services.grader import comps, ebay_source, regrade_scan
from app.services.grader.comps import has_card_number, identity_query, is_exact_psa_grade
from app.services.grader.ebay_source import EbayFetchError, EbayUnavailable, Listing, parse_item_id
from app.services.grader.regrade_scan import dead_reason, expected_value
from tests.grader_helpers import slab_photo, synthetic_photo

# ── parsing ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("123456789012", "123456789012"),
        (" 123456789012 ", "123456789012"),
        ("https://www.ebay.com/itm/123456789012", "123456789012"),
        ("https://www.ebay.com/itm/Charizard-PSA-9/123456789012?hash=item1c&_skw=x#tab", "123456789012"),
        ("www.ebay.co.uk/itm/123456789012", "123456789012"),
        ("https://m.ebay.com/itm/123456789012?ul_noapp=true", "123456789012"),
        ("https://www.ebay.com/sch/i.html?item=123456789012&rt=nc", "123456789012"),
        ("https://cgi.ebay.de/ws/eBayISAPI.dll?ViewItem&item=123456789012", "123456789012"),
        ("https://www.ebay.com/itm/not-an-id", None),
        ("https://example.com/itm/123456789012", None),
        ("12345", None),
        ("hello", None),
        ("", None),
    ],
)
def test_parse_item_id(text, expected):
    assert parse_item_id(text) == expected


def test_largest_image_url():
    url = "https://i.ebayimg.com/images/g/fakeSlabImage003/s-l225.webp"
    assert ebay_source.largest_image_url(url) == "https://i.ebayimg.com/images/g/fakeSlabImage003/s-l1600.jpg"


@pytest.mark.parametrize(
    ("title", "ok"),
    [
        ("Charizard ex 223/197 PSA 9 MINT", True),
        ("PSA9 Umbreon VMAX TG23/TG30", True),
        ("Charizard PSA 9 4/102 Base Set", True),
        ("Lugia Holo #022 PSA 9 Celebrations Classic Collection", True),
        ("Charizard ex 223/197 PSA 9.5", False),
        ("Charizard ex 223/197 BGS 9", False),
        ("Charizard BGS 9 PSA quality", False),
        ("lot of 3 PSA 9 Pikachu", False),
        ("Pikachu x3 PSA 9", False),
        ("Charizard PSA 10 GEM MINT", False),
        ("Charizard PSA 9 10", False),
        ("Charizard PSA 9 & 10", False),
        ("Charizard PSA 9 OC", False),
        ("Charizard PSA graded", False),
    ],
)
def test_psa9_title_filter(title, ok):
    assert is_exact_psa_grade(title, "9") is ok


def test_comp_title_filter():
    assert is_exact_psa_grade("Charizard ex 223/197 PSA 10 GEM MINT", "10")
    assert not is_exact_psa_grade("Charizard ex 223/197 PSA 1", "10")
    assert not is_exact_psa_grade("Charizard ex 223/197 PSA 10", "1")
    assert has_card_number("Charizard ex #223 PSA 10", "223")
    assert has_card_number("Charizard ex 223/197 PSA 10", "223")
    assert not has_card_number("Charizard ex 1223/197 PSA 10", "223")
    assert has_card_number("Mew ex SV053 PSA 10", "SV53")
    assert not has_card_number("Blastoise 2/102 PSA 10", "10")  # the grade isn't a card number


def test_identity_query():
    ident = identity_query("🔥 Charizard ex 223/197 PSA 9 MINT Obsidian Flames Pokemon 2023 🔥")
    assert ident.query == "Charizard ex 223/197 Obsidian Flames"
    assert ident.number == "223"
    assert identity_query("Umbreon VMAX TG23/TG30 Brilliant Stars PSA 10 GEM MT").number == "TG23"
    assert identity_query("Pikachu SWSH039 Black Star Promo PSA 9 NM-MT").query == "Pikachu SWSH039 Black Star Promo"
    assert identity_query("Pikachu Entry Pack PSA 9").number is None


# ── EV ───────────────────────────────────────────────────────────────────────


def _grade(dist: dict[str, float]) -> GradeEstimate:
    return GradeEstimate(
        p10=dist["10"],
        distribution=dist,
        likely_grade="9",
        centering_cap=10,
        limiting_factor="",
        subgrades=[],
        regrade_mode=True,
    )


def _comps(v10: float | None, v9: float | None = None, v8: float | None = None) -> Comps:
    return Comps(v10=v10, v9=v9, v8=v8, v10_search_url="u10", v9_search_url="u9")


def test_expected_value():
    grade = _grade({"10": 0.2, "9": 0.6, "8": 0.15, "<=7": 0.05})
    # 0.2*500 + 0.6*120 + 0.2*80 - 110 - 40
    assert expected_value(grade, _comps(500, 120, 80), 110, 40) == pytest.approx(38.0)
    # v9 missing -> total_cost; v8 missing -> 0.6 * v9
    assert expected_value(grade, _comps(500), 100, 40) == pytest.approx(0.2 * 500 + 0.6 * 100 + 0.2 * 60 - 140)
    assert expected_value(grade, _comps(None, 120, 80), 110, 40) is None
    assert expected_value(grade, None, 110, 40) is None


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(grader_service, "UPLOAD_ROOT", tmp_path / "uploads" / "grader")


@pytest.fixture
def centered_analysis(uploads) -> AnalysisResult:
    return grader_service.analyze_images(synthetic_photo(), synthetic_photo(), slab=None, analysis_id="a1")


def test_dead_reasons(centered_analysis):
    assert dead_reason(centered_analysis) is None
    front = centered_analysis.front
    off = front.centering.model_copy(update={"lr": (62.2, 37.8), "worst": 62.2})
    shifted = centered_analysis.model_copy(update={"front": front.model_copy(update={"centering": off})})
    assert dead_reason(shifted) == "front centering 62/38"
    # Borderline (within line error of 55/45) stays alive: PSA judges centering by eye.
    marginal = front.centering.model_copy(update={"lr": (56.2, 43.8), "worst": 56.2})
    near = centered_analysis.model_copy(update={"front": front.model_copy(update={"centering": marginal})})
    assert dead_reason(near) is None
    assert dead_reason(centered_analysis.model_copy(update={"front": None})) == "no front image"
    # Unreliable auto centering never kills a candidate; the grade says to check the lines.
    unsure = front.model_copy(update={"centering": off.model_copy(update={"confidence": 0.3})})
    unsure_analysis = grader_service.recompute(centered_analysis.model_copy(update={"front": unsure}))
    assert dead_reason(unsure_analysis) is None
    assert any("verify the lines" in note for note in unsure_analysis.grade.notes)


# ── comps (search mocked, cache in tmp) ──────────────────────────────────────


def _summary(title: str, price: float, item_id: str = "1") -> dict:
    return {
        "legacyItemId": item_id,
        "title": title,
        "price": {"value": str(price)},
        "itemWebUrl": f"https://www.ebay.com/itm/{item_id}?hash=x",
        "image": {"imageUrl": f"https://i.ebayimg.com/images/g/K{item_id}/s-l225.jpg"},
        "additionalImages": [{"imageUrl": f"https://i.ebayimg.com/images/g/B{item_id}/s-l225.jpg"}],
        "shippingOptions": [{"shippingCost": {"value": "5.00"}}],
        "conditionId": "2750",
    }


@pytest.fixture
def comp_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(comps, "_CACHE", JsonCacheFile(tmp_path / "grader_comp_cache.json"))


def test_compute_comps_filters_and_caches(comp_cache, monkeypatch):
    calls: list[str] = []
    by_grade = {
        "10": [("Charizard ex 223/197 PSA 10", p) for p in (400, 420, 450, 500, 600)]
        + [("Charizard ex 199/197 PSA 10", 100), ("lot of 2 Charizard 223/197 PSA 10", 50)],
        "9": [("Charizard ex 223/197 PSA 9", p) for p in (120, 130, 150)] + [("Charizard 223/197 PSA 9.5", 20)],
        "8": [("Charizard ex 223/197 PSA 8", 70)],
    }

    async def fake_search(client, params):
        calls.append(params["q"])
        grade = params["q"].rsplit(" ", 1)[1]
        return {"itemSummaries": [_summary(t, p) for t, p in by_grade[grade]]}

    monkeypatch.setattr(comps, "search_items", fake_search)
    import asyncio

    result = asyncio.run(comps.compute_comps(None, "Charizard ex 223/197 PSA 9 MINT Obsidian Flames"))
    assert calls == [f"Charizard ex 223/197 Obsidian Flames PSA {g}" for g in (10, 9, 8)]
    assert (result.v10_count, result.v9_count, result.v8_count) == (5, 3, 1)
    assert result.v10 == pytest.approx(420 * 0.9)  # 20th percentile of 5 = 2nd lowest
    assert result.v9 == pytest.approx(120 * 0.9)
    assert result.v8 is None  # < MIN_GRADED_ACTIVE
    assert "Obsidian+Flames+PSA+10" in result.v10_search_url

    asyncio.run(comps.compute_comps(None, "Charizard ex 223/197 PSA 9 MINT Obsidian Flames"))
    assert len(calls) == 3  # served from cache


def test_compute_comps_skips_lower_grades_without_v10(comp_cache, monkeypatch):
    calls: list[str] = []

    async def fake_search(client, params):
        calls.append(params["q"])
        return {"itemSummaries": []}

    monkeypatch.setattr(comps, "search_items", fake_search)
    import asyncio

    result = asyncio.run(comps.compute_comps(None, "Rare Card 5/100 PSA 9"))
    assert result.v10 is None and len(calls) == 1


# ── router ───────────────────────────────────────────────────────────────────


@pytest.fixture
def client(inventory_db_path, uploads, comp_cache):
    app = FastAPI()
    app.include_router(grader.router)
    with TestClient(app) as c:
        yield c


def _listing(item_id: str = "123456789012", title: str = "Charizard ex 223/197 PSA 9 MINT") -> Listing:
    return ebay_source.listing_from_item(
        _summary(title, 100.0, item_id) | {"conditionDescriptors": [{"name": "Grade", "values": [{"content": "9"}]}]}
    )


def _fake_downloads(monkeypatch, module) -> list[int]:
    calls: list[int] = []

    async def fake_download(urls, limit=6, client=None):
        calls.append(len(urls))
        front, back = slab_photo(), slab_photo(borders=(26, 34, 30, 30))
        front.info["source_url"], back.info["source_url"] = urls[0], urls[1]
        return [front, back]

    monkeypatch.setattr(module, "download_images", fake_download)
    return calls


def test_analyze_ebay(client, monkeypatch):
    fetched: list[str] = []

    async def fake_fetch(item_id, client=None):
        fetched.append(item_id)
        return _listing(item_id)

    monkeypatch.setattr(ebay_source, "fetch_listing", fake_fetch)
    _fake_downloads(monkeypatch, ebay_source)

    resp = client.post("/api/grader/analyze-ebay", json={"url": "https://www.ebay.com/itm/x/123456789012?h=1"})
    assert resp.status_code == 200, resp.text
    result = AnalysisResult.model_validate(resp.json())
    assert (result.source, result.item_id, result.title) == ("ebay", "123456789012", "Charizard ex 223/197 PSA 9 MINT")
    assert result.listing_url == "https://www.ebay.com/itm/123456789012"
    assert result.slab.company == "PSA" and result.slab.grade == "9" and result.grade.regrade_mode
    assert result.front.source_url.endswith("/s-l225.jpg") and result.back is not None

    again = client.post("/api/grader/analyze-ebay", json={"url": "123456789012"})
    assert again.json()["id"] == result.id and fetched == ["123456789012"]
    fresh = client.post("/api/grader/analyze-ebay?refresh=true", json={"url": "123456789012"})
    assert fresh.json()["id"] != result.id and len(fetched) == 2


@pytest.mark.parametrize(("error", "status"), [(EbayUnavailable("no creds"), 503), (EbayFetchError("gone"), 502)])
def test_analyze_ebay_errors(client, monkeypatch, error, status):
    async def failing_fetch(item_id, client=None):
        raise error

    monkeypatch.setattr(ebay_source, "fetch_listing", failing_fetch)
    assert client.post("/api/grader/analyze-ebay", json={"url": "not a listing"}).status_code == 400
    resp = client.post("/api/grader/analyze-ebay", json={"url": "123456789012"})
    assert resp.status_code == status and str(error) in resp.json()["detail"]


def _wait_for_scan(client) -> dict:
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        status = client.get("/api/grader/regrade-scan/status").json()
        if not status["running"]:
            return status
        time.sleep(0.05)
    raise AssertionError("scan did not finish")


def test_regrade_scan_end_to_end(client, monkeypatch):
    pages = [
        _summary("Charizard ex 223/197 PSA 9 MINT", 100, "111111111111"),
        _summary("Blastoise 2/102 PSA 9", 60, "222222222222"),
        _summary("Venusaur 15/102 PSA 9.5", 60, "333333333333"),  # post-filtered out
        _summary("Mewtwo 10/102 PSA 9", 70, "444444444444"),  # its photos fail
    ]
    searches: list[dict] = []

    async def fake_search(client, params):
        searches.append(params)
        return {"itemSummaries": pages, "total": len(pages)}

    async def fake_comps(client, title):
        v10 = None if "Blastoise" in title else 600.0
        return _comps(v10, 150.0, 90.0)

    downloads = _fake_downloads(monkeypatch, ebay_source)
    real_download = ebay_source.download_images

    async def download(urls, limit=6, client=None):
        if "444444444444" in urls[0]:
            raise RuntimeError("decode exploded")
        return await real_download(urls, limit, client)

    monkeypatch.setattr(ebay_source, "download_images", download)
    monkeypatch.setattr(regrade_scan, "search_items", fake_search)
    monkeypatch.setattr(regrade_scan, "compute_comps", fake_comps)

    resp = client.post("/api/grader/regrade-scan", json={"max_listings": 50, "min_price": 30})
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]
    status = _wait_for_scan(client)
    assert status["job_id"] == job_id and status["error"] is None
    assert (status["total"], status["done"], status["failed"]) == (3, 3, 1)
    assert searches[0]["aspect_filter"] == "categoryId:183454,Grade:{9}"
    assert "price:[30..500]" in searches[0]["filter"] and searches[0]["sort"] == "newlyListed"
    assert len(downloads) == 2

    cands = client.get("/api/grader/regrade-candidates").json()["candidates"]
    by_id = {c["item_id"]: c for c in cands}
    assert list(by_id) == ["111111111111", "222222222222", "444444444444"]  # ev desc, nulls last
    zard = by_id["111111111111"]
    assert zard["ev"] is not None and zard["dead_reason"] is None and zard["total_cost"] == 105.0
    assert zard["comps"]["v10"] == 600.0 and zard["front_centering"] is not None and zard["worst_wear"] is not None
    assert zard["image_url"].endswith("s-l225.jpg") and zard["analysis_id"]
    assert by_id["222222222222"]["dead_reason"] == "no PSA 10 comps"
    assert by_id["444444444444"]["dead_reason"] == "analysis failed: decode exploded"

    # User fields survive a rescan; dismissed rows hide by default.
    patched = client.patch(
        "/api/grader/regrade-candidates/111111111111", json={"status": "bought", "actual_grade": "10"}
    )
    assert patched.status_code == 200 and patched.json()["status"] == "bought"
    client.patch("/api/grader/regrade-candidates/222222222222", json={"status": "dismissed"})
    assert client.post("/api/grader/regrade-scan", json={}).status_code == 200
    _wait_for_scan(client)
    assert len(downloads) == 2  # everything already analyzed: nothing re-downloaded
    client.post("/api/grader/regrade-scan", json={"rescan": True})
    _wait_for_scan(client)
    assert len(downloads) == 4

    cands = client.get("/api/grader/regrade-candidates?sort=price").json()["candidates"]
    assert [c["item_id"] for c in cands] == ["444444444444", "111111111111"]
    kept = cands[1]
    assert (kept["status"], kept["actual_grade"]) == ("bought", "10")
    everything = client.get("/api/grader/regrade-candidates?include_dismissed=true").json()["candidates"]
    assert len(everything) == 3

    # actual_grade: omitted leaves it, null clears it.
    assert (
        client.patch("/api/grader/regrade-candidates/111111111111", json={"status": "new"}).json()["actual_grade"]
        == "10"
    )
    cleared = client.patch("/api/grader/regrade-candidates/111111111111", json={"actual_grade": None}).json()
    assert cleared["actual_grade"] is None and cleared["status"] == "new"
    assert client.patch("/api/grader/regrade-candidates/nope", json={"status": "new"}).status_code == 404


def test_regrade_scan_conflict(client, monkeypatch):
    import asyncio

    release = asyncio.Event()

    async def slow_search(client, req):
        await release.wait()
        return []

    monkeypatch.setattr(regrade_scan, "search_psa9_listings", slow_search)
    assert client.post("/api/grader/regrade-scan", json={}).status_code == 200
    assert client.post("/api/grader/regrade-scan", json={}).status_code == 409
    client.portal.call(release.set)
    assert _wait_for_scan(client)["total"] == 0


def test_line_edit_rescores_its_candidate(client):
    from app.db import grader_db

    comps_ = _comps(600.0, 150.0, 90.0)
    analysis = grader_service.analyze_images(slab_photo(), None, slab=regrade_scan.REGRADE_SLAB, analysis_id="a2")
    analysis = analysis.model_copy(update={"source": "ebay", "item_id": "123456789012"})
    grader_db.save_analysis(analysis)
    listing = _listing()
    grader_db.upsert_candidate(regrade_scan.build_candidate(listing, analysis, comps_, 25.0))

    def move_left_line(dx: float) -> tuple[AnalysisResult, dict]:
        inner = analysis.front.lines.inner.model_copy(update={"left": analysis.front.lines.inner.left + dx})
        resp = client.post("/api/grader/analyses/a2/lines", json={"side": "front", "inner": inner.model_dump()})
        assert resp.status_code == 200, resp.text
        (cand,) = client.get("/api/grader/regrade-candidates").json()["candidates"]
        return AnalysisResult.model_validate(resp.json()), cand

    moved, cand = move_left_line(20)  # a user-set 58/42-ish front: trusted, so dead
    assert cand["dead_reason"].startswith("front centering") and cand["ev"] is None
    assert cand["p10"] == moved.grade.p10 and cand["front_centering"]["lr"] == list(moved.front.centering.lr)

    fixed, cand = move_left_line(1)  # back near centre: alive, EV from the stored comps and scan cost
    assert cand["dead_reason"] is None and cand["comps"]["v10"] == 600.0
    assert cand["ev"] == expected_value(fixed.grade, comps_, listing.total_cost, 25.0)


def test_failed_rescan_keeps_the_good_row(client, monkeypatch):
    async def fake_search(client, params):
        return {"itemSummaries": [_summary("Charizard ex 223/197 PSA 9 MINT", 100, "111111111111")], "total": 1}

    async def fake_comps(client, title):
        return _comps(600.0, 150.0, 90.0)

    _fake_downloads(monkeypatch, ebay_source)
    real_download = ebay_source.download_images
    broken = {"on": False}

    async def download(urls, limit=6, client=None):
        if broken["on"]:
            raise RuntimeError("cdn down")
        return await real_download(urls, limit, client)

    monkeypatch.setattr(ebay_source, "download_images", download)
    monkeypatch.setattr(regrade_scan, "search_items", fake_search)
    monkeypatch.setattr(regrade_scan, "compute_comps", fake_comps)

    client.post("/api/grader/regrade-scan", json={})
    _wait_for_scan(client)
    (good,) = client.get("/api/grader/regrade-candidates").json()["candidates"]
    assert good["analysis_id"] and good["ev"] is not None and good["dead_reason"] is None

    broken["on"] = True
    rescan_id = client.post("/api/grader/regrade-scan", json={"rescan": True}).json()["job_id"]
    assert _wait_for_scan(client)["failed"] == 1
    (after,) = client.get("/api/grader/regrade-candidates").json()["candidates"]
    assert after == good | {"scan_id": rescan_id}  # still matched by the rescan's search


def test_scan_stamps_its_matches(client, monkeypatch):
    from app.db import grader_db

    known, unmatched = _listing("222222222222"), _listing("999999999999")
    for listing in (known, unmatched):
        grader_db.upsert_candidate(regrade_scan.build_candidate(listing, None, None, 40.0, scan_id="old"))

    async def fake_search(client, params):
        pages = [
            _summary("Charizard ex 223/197 PSA 9 MINT", 100, "111111111111"),
            _summary(known.title, 100, "222222222222"),
        ]
        return {"itemSummaries": pages, "total": 2}

    async def fake_comps(client, title):
        return _comps(600.0, 150.0, 90.0)

    downloads = _fake_downloads(monkeypatch, ebay_source)
    monkeypatch.setattr(regrade_scan, "search_items", fake_search)
    monkeypatch.setattr(regrade_scan, "compute_comps", fake_comps)

    job_id = client.post("/api/grader/regrade-scan", json={"query": "charizard psa 9"}).json()["job_id"]
    assert _wait_for_scan(client)["total"] == 1 and len(downloads) == 1  # the known match isn't re-graded
    cands = client.get("/api/grader/regrade-candidates").json()["candidates"]
    scans = {c["item_id"]: c["scan_id"] for c in cands}
    assert scans == {"111111111111": job_id, "222222222222": job_id, "999999999999": "old"}

    # A restarted backend still reports the latest scan.
    monkeypatch.setattr(regrade_scan, "_job", regrade_scan._ScanJob(regrade_scan.RegradeScanStatus()))
    status = client.get("/api/grader/regrade-scan/status").json()
    assert (status["job_id"], status["query"], status["running"], status["total"]) == (
        job_id,
        "charizard psa 9",
        False,
        1,
    )
    assert status["finished_at"] and status["error"] is None
