"""upload_image must go through the Media API, not the decommissioned
Trading API UploadSiteHostedPictures call (retired 2026-09-30).

The flow is create_image_from_file -> Location header -> getImage -> imageUrl.
"""

import httpx
import pytest

from app.services import ebay_images

pytestmark = pytest.mark.asyncio

IMAGE_URI = "https://apim.ebay.com/commerce/media/v1_beta/image/abc123"
HOSTED = "https://i.ebayimg.com/00/s/MTA0MFg3NjI=/z/abc123/$_12.JPG"


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_uploads_via_media_api_and_resolves_hosted_url():
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url)))
        assert request.headers["authorization"] == "Bearer tok"
        if request.method == "POST":
            assert "create_image_from_file" in str(request.url)
            assert request.headers["content-type"].startswith("multipart/form-data")
            return httpx.Response(201, headers={"Location": IMAGE_URI})
        return httpx.Response(200, json={"imageUrl": HOSTED, "expirationDate": "2026-10-30T00:00:00Z"})

    async with _client(handler) as client:
        url = await ebay_images.upload_image(b"\xff\xd8jpeg", "front.jpg", client=client, token="tok")

    assert url == HOSTED
    assert seen == [("POST", f"{ebay_images._media_url()}/image/create_image_from_file"), ("GET", IMAGE_URI)]


async def test_returns_canonical_url_not_the_max_dimension_viewing_variant():
    """imageUrl matches the old FullURL shape; $_57 is a viewing variant that
    would bypass listing_images.upgrade_variant and reach eBay unrecognised."""
    canonical = HOSTED.replace("$_12", "$_1")
    viewing = HOSTED.replace("$_12", "$_57")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(201, headers={"Location": IMAGE_URI})
        return httpx.Response(200, json={"imageUrl": canonical, "maxDimensionImageUrl": viewing})

    async with _client(handler) as client:
        assert await ebay_images.upload_image(b"x", "f.jpg", client=client, token="tok") == canonical


async def test_retries_then_raises_on_persistent_failure(monkeypatch):
    async def _instant(_delay):
        return None

    monkeypatch.setattr(ebay_images.asyncio, "sleep", _instant)
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(500, text="boom")

    async with _client(handler) as client:
        with pytest.raises(RuntimeError, match="eBay image upload failed"):
            await ebay_images.upload_image(b"x", "f.jpg", client=client, token="tok")

    assert attempts == 1 + ebay_images.MAX_RETRIES
