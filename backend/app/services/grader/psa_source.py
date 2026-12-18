"""PSA's own cert scans as grader input, in place of a slab listing's eBay photos.

PSA has photographed every card it grades since ~Oct 2021: studio slab shots
and, on some certs, card-only raw scans, far sharper than a seller's phone
photos. Each cert's public psacard.com page lists them (read by ``psa_web``);
answers are cached in ``psa_cert_images`` so each cert is read at most once (an
empty answer is re-asked after ``EMPTY_RESULT_TTL``). ``listing_images`` is the
entry point: PSA scans when there are any, else the listing's photos.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx
from PIL import Image

from app.db import grader_db
from app.services.grader import ebay_source, psa_web
from app.services.grader.ebay_source import Listing

logger = logging.getLogger(__name__)

EMPTY_RESULT_TTL = timedelta(days=30)
_CERT_RE = re.compile(r"^\d{7,10}$")

PhotoSource = Literal["psa", "ebay"]


def cert_number(listing: Listing) -> str | None:
    """The listing's PSA cert number (7-10 digits), only for a PSA slab."""
    if listing.company != "PSA":
        return None
    digits = re.sub(r"\D", "", listing.aspects.get("Certification Number", ""))
    return digits if _CERT_RE.match(digits) else None


async def _cached(cert: str) -> list[str] | None:
    """The cached answer for ``cert`` while still fresh (non-empty: forever; empty: 30 days)."""
    cached = await asyncio.to_thread(grader_db.get_psa_cert_images, cert)
    if cached is None:
        return None
    urls, fetched_at = cached
    if urls or datetime.now(UTC) - fetched_at < EMPTY_RESULT_TTL:
        return urls
    return None


async def cert_image_urls(cert: str) -> list[str] | None:
    """PSA's scan URLs for ``cert``, front first; ``[]`` when PSA has none.

    The cache, then the cert's psacard.com page. None when unknown right now:
    cert-page lookups off or cooling down, or the page couldn't be read (none
    of which is cached)."""
    cached = await _cached(cert)
    if cached is not None:
        return cached
    if not psa_web.available():
        return None
    urls = await psa_web.cert_image_urls(cert)
    if urls is not None:
        await asyncio.to_thread(grader_db.save_psa_cert_images, cert, urls)
    return urls


async def listing_images(
    listing: Listing, client: httpx.AsyncClient, limit: int
) -> tuple[list[Image.Image], PhotoSource]:
    """The photos to grade a listing from, and where they came from.

    PSA's cert scans (off the cert's psacard.com page) when the listing is a
    PSA slab with a cert and PSA has scans of it (all of them:
    ``pick_front_back`` keeps the widest clean crop per side, so raw scans beat
    slab shots); otherwise up to ``limit`` of the listing's own photos."""
    cert = cert_number(listing)
    if cert is not None:
        urls = await cert_image_urls(cert)
        if urls:
            images = await ebay_source.download_images(urls, len(urls), client)
            if images:
                return images, "psa"
            logger.warning("PSA cert %s: no scan downloaded; using the listing photos", cert)
    return await ebay_source.download_images(listing.image_urls, limit, client), "ebay"
