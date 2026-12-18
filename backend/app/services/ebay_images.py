"""
Upload images to eBay Picture Services (EPS) via the Media API.

Replaces the Trading API ``UploadSiteHostedPictures`` call, which eBay
decommissions on 2026-09-30. The Media API flow is two hops:

1. ``POST /image/create_image_from_file`` with the bytes as multipart form-data
   returns ``201`` plus a ``Location`` header holding the image resource URI.
2. ``GET`` that URI returns the hosted ``imageUrl`` that can be referenced in
   Inventory API listings.

Uses the same ``sell.inventory`` OAuth scope we already request, so no
re-consent is needed. ``upload_image`` keeps its old signature and still
returns a single hosted URL string.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

import httpx

from app.config import settings
from app.services.ebay_auth import get_user_token

logger = logging.getLogger(__name__)

MEDIA_API_PROD = "https://apim.ebay.com/commerce/media/v1_beta"
MEDIA_API_SANDBOX = "https://apim.sandbox.ebay.com/commerce/media/v1_beta"


def _media_url() -> str:
    return MEDIA_API_SANDBOX if settings.ebay_use_sandbox else MEDIA_API_PROD


MAX_RETRIES = 2
RETRY_BACKOFFS = [1.0, 2.0]

_CONTENT_TYPES = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}


@contextlib.asynccontextmanager
async def _client_ctx(client: httpx.AsyncClient | None) -> AsyncIterator[httpx.AsyncClient]:
    """Borrow the caller's client without closing it, or own a short-lived one."""
    if client is not None:
        yield client
        return
    async with httpx.AsyncClient() as owned:
        yield owned


def _content_type(filename: str) -> str:
    lowered = filename.lower()
    for suffix, ctype in _CONTENT_TYPES.items():
        if lowered.endswith(suffix):
            return ctype
    return "image/jpeg"


async def _hosted_url(client: httpx.AsyncClient, image_uri: str, headers: dict[str, str]) -> str:
    """Resolve a Media API image resource URI to the EPS URL listings can use."""
    resp = await client.get(image_uri, headers=headers, timeout=30.0)
    if resp.status_code != 200:
        raise RuntimeError(f"eBay getImage failed: {resp.status_code} {resp.text[:300]}")
    body = resp.json()
    # imageUrl is the "$_1" EPS form — byte-identical in shape to the FullURL the
    # retired UploadSiteHostedPictures returned, so the rest of the pipeline
    # (listing_images.hosted_dims, upgrade_variant) keeps working unchanged.
    # The response also carries maxDimensionImageUrl ("$_57"), which serves the
    # full original, but that is a *viewing* variant: eBay's listing APIs want
    # the canonical URL and re-host from the original themselves.
    url = body.get("imageUrl") or body.get("maxDimensionImageUrl")
    if not url:
        raise RuntimeError(f"eBay getImage returned no image URL: {resp.text[:300]}")
    return url


async def upload_image(
    image_data: bytes,
    filename: str = "card.jpg",
    client: httpx.AsyncClient | None = None,
    token: str | None = None,
) -> str:
    """Upload an image to eBay Picture Services.

    Returns the publicly accessible eBay-hosted URL. Pass ``token`` when the
    caller already holds one to skip a per-image token lookup.
    """
    if token is None:
        token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    headers = {"Authorization": f"Bearer {token}"}
    create_url = f"{_media_url()}/image/create_image_from_file"

    last_error: Exception | None = None
    for attempt in range(1 + MAX_RETRIES):
        if attempt > 0:
            delay = RETRY_BACKOFFS[attempt - 1]
            logger.info("Retrying image upload (attempt %d) after %.1fs backoff", attempt + 1, delay)
            await asyncio.sleep(delay)

        try:
            async with _client_ctx(client) as c:
                resp = await c.post(
                    create_url,
                    headers=headers,
                    files={"image": (filename, image_data, _content_type(filename))},
                    timeout=30.0,
                )

                if resp.status_code != 201:
                    last_error = RuntimeError(f"eBay image upload failed: {resp.status_code} {resp.text[:300]}")
                    continue

                image_uri = resp.headers.get("Location")
                if not image_uri:
                    raise RuntimeError("eBay did not return an image resource URI")

                full_url = await _hosted_url(c, image_uri, headers)

            logger.info("Uploaded image to eBay: %s", full_url)
            return full_url

        except httpx.HTTPError as e:
            last_error = RuntimeError(f"eBay image upload network error: {e}")
            continue

    raise last_error or RuntimeError("eBay image upload failed after retries")
