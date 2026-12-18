"""PSA cert scans as grader input, with every psacard.com and eBay call mocked."""

from __future__ import annotations

import asyncio
import io
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.services.grader as grader_service
from app.config import settings
from app.db import grader_db
from app.models.grader import AnalysisResult
from app.routers import grader
from app.services.grader import ebay_source, psa_web, regrade_scan
from app.services.grader.ebay_source import Listing
from app.services.grader.psa_source import cert_image_urls, cert_number, listing_images
from tests.grader_helpers import slab_photo

CERT = "100000001"
CDN = "https://d1htnxwo4o0jhw.cloudfront.net/cert/200000002"
PSA_URLS = [f"{CDN}/F.jpg", f"{CDN}/B.jpg"]


def _listing(title: str = "Charizard ex 223/197 PSA 9 MINT", cert: str | None = CERT) -> Listing:
    descriptors = [{"name": "Grade", "values": [{"content": "9"}]}]
    if cert is not None:
        descriptors.append({"name": "Certification Number", "values": [{"content": cert}]})
    return ebay_source.listing_from_item(
        {
            "legacyItemId": "123456789012",
            "title": title,
            "price": {"value": "100"},
            "image": {"imageUrl": "https://i.ebayimg.com/images/g/K1/s-l225.jpg"},
            "additionalImages": [{"imageUrl": "https://i.ebayimg.com/images/g/B1/s-l225.jpg"}],
            "conditionId": "2750",
            "conditionDescriptors": descriptors,
        }
    )


def _jpeg() -> bytes:
    buf = io.BytesIO()
    slab_photo().save(buf, format="JPEG")
    return buf.getvalue()


class FakeWeb:
    """A mock transport: any image URL serves a slab photo."""

    def __init__(self) -> None:
        self.jpeg = _jpeg()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=self.jpeg, headers={"content-type": "image/jpeg"})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


class FakeCertPage:
    """Stands in for ``psa_web``: ``on`` is its availability; records each cert looked up, answers ``urls``."""

    def __init__(self) -> None:
        self.on = True
        self.urls: list[str] | None = PSA_URLS
        self.certs: list[str] = []

    async def lookup(self, cert: str) -> list[str] | None:
        self.certs.append(cert)
        return self.urls


def _cert_page_html(*payload_images: dict[str, str]) -> str:
    """A cert page embedding its data the way psacard.com does: RSC JSON inside a JS string."""
    payload = {"cert": {"certNumber": CERT, "grade": "GEM MT 10", "images": list(payload_images)}}
    rsc = json.dumps(json.dumps(payload, separators=(",", ":")))
    return f"<html><body><dt>Item Grade</dt><script>self.__next_f.push([1,{rsc}])</script></body></html>"


def _run(web: FakeWeb, coro_fn):
    async def go():
        async with web.client() as client:
            return await coro_fn(client)

    return asyncio.run(go())


@pytest.fixture(autouse=True)
def page(inventory_db_path, monkeypatch) -> FakeCertPage:
    """psacard.com lookups on, served by a FakeCertPage instead of Chrome."""
    fake = FakeCertPage()
    monkeypatch.setattr(settings, "psa_web_lookups", True)
    monkeypatch.setattr(psa_web, "available", lambda: fake.on)
    monkeypatch.setattr(psa_web, "cert_image_urls", fake.lookup)
    return fake


# ── cert_number ──────────────────────────────────────────────────────────────


def test_cert_number():
    assert cert_number(_listing()) == CERT
    assert cert_number(_listing(cert="Cert # 1000-00001")) == CERT
    assert cert_number(_listing(title="Charizard ex 223/197 BGS 9")) is None
    assert cert_number(_listing(cert="n/a")) is None
    assert cert_number(_listing(cert="123456")) is None
    assert cert_number(_listing(cert=None)) is None


# ── cert page parsing ────────────────────────────────────────────────────────


def test_parse_cert_page():
    front, back = ({"imageId": i, "originalPath": f"{CDN}/{i}.jpg", "smallPath": f"{CDN}/{i}-s.jpg"} for i in "FB")
    scans = _cert_page_html(front, back)
    assert r"\"originalPath\":\"https://" in scans
    assert psa_web.parse_cert_page(200, scans) == PSA_URLS
    assert psa_web.parse_cert_page(200, scans + scans) == PSA_URLS
    assert psa_web.parse_cert_page(200, _cert_page_html()) == []
    assert psa_web.parse_cert_page(404, "<html>Not Found</html>") == []
    challenge = '<title>Just a moment...</title><script src="/cdn-cgi/challenge-platform/h/g/orchestrate"></script>'
    assert psa_web.parse_cert_page(200, challenge) is None
    assert psa_web.parse_cert_page(403, challenge) is None
    assert psa_web.parse_cert_page(200, "<html>Something else</html>") is None


def test_cloudfront_urls_are_not_resized():
    assert ebay_source.largest_image_url(f"{CDN}/F.jpg") == f"{CDN}/F.jpg"


# ── cert_image_urls ──────────────────────────────────────────────────────────


def test_lookups_off_reads_nothing(page):
    page.on = False
    assert asyncio.run(cert_image_urls(CERT)) is None
    assert page.certs == []


def test_fetches_then_serves_from_cache(page):
    assert asyncio.run(cert_image_urls(CERT)) == PSA_URLS
    assert asyncio.run(cert_image_urls(CERT)) == PSA_URLS
    assert page.certs == [CERT]
    assert grader_db.get_psa_cert_images(CERT)[0] == PSA_URLS


def test_unknown_answer_is_not_cached(page):
    page.urls = None
    assert asyncio.run(cert_image_urls(CERT)) is None
    assert asyncio.run(cert_image_urls(CERT)) is None
    assert page.certs == [CERT, CERT]
    assert grader_db.get_psa_cert_images(CERT) is None


def test_empty_result_cached_for_30_days(page):
    page.urls = []
    assert asyncio.run(cert_image_urls(CERT)) == []
    assert asyncio.run(cert_image_urls(CERT)) == []
    assert len(page.certs) == 1
    grader_db.save_psa_cert_images(CERT, [], datetime.now(UTC) - timedelta(days=31))
    assert asyncio.run(cert_image_urls(CERT)) == []
    assert len(page.certs) == 2


# ── listing_images ───────────────────────────────────────────────────────────


def test_listing_images_uses_psa_scans():
    images, source = _run(FakeWeb(), lambda c: listing_images(_listing(), c, 6))
    assert source == "psa" and len(images) == 2
    assert [img.info["source_url"] for img in images] == PSA_URLS


@pytest.mark.parametrize("case", ["no cert", "lookups off", "no PSA images"])
def test_listing_images_falls_back_to_ebay(case, page):
    listing = _listing(cert=None if case == "no cert" else CERT)
    page.on = case != "lookups off"
    page.urls = []
    images, source = _run(FakeWeb(), lambda c: listing_images(listing, c, 6))
    assert source == "ebay" and len(images) == 2
    assert all(img.info["source_url"].endswith("/s-l1600.jpg") for img in images)


# ── regrade scan: search summaries carry no cert ────────────────────────────


@pytest.mark.parametrize("lookups_on", [True, False])
def test_scan_fetches_full_listing_for_cert(lookups_on, page, monkeypatch):
    page.on = lookups_on
    calls: list[str] = []

    async def fake_fetch(item_id, client=None):
        calls.append(item_id)
        return _listing()

    monkeypatch.setattr(regrade_scan, "fetch_listing", fake_fetch)
    summary = _listing(cert=None)
    result = _run(FakeWeb(), lambda c: regrade_scan._with_cert(c, summary))
    assert (cert_number(result) == CERT) is lookups_on
    assert calls == (["123456789012"] if lookups_on else [])


# ── router ───────────────────────────────────────────────────────────────────


def test_analyze_ebay_records_psa_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(grader_service, "UPLOAD_ROOT", tmp_path / "uploads" / "grader")
    web = FakeWeb()

    async def fake_fetch(item_id, client=None):
        return _listing()

    monkeypatch.setattr(ebay_source, "fetch_listing", fake_fetch)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(grader.httpx, "AsyncClient", lambda: real_client(transport=httpx.MockTransport(web)))
    app = FastAPI()
    app.include_router(grader.router)
    with TestClient(app) as client:
        resp = client.post("/api/grader/analyze-ebay", json={"url": "123456789012"})
    assert resp.status_code == 200, resp.text
    result = AnalysisResult.model_validate(resp.json())
    assert (result.photo_source, result.cert_number) == ("psa", CERT)
    assert result.front.source_url.startswith(CDN)
