"""eBay listings as grader input: parse a listing link, fetch it, download its photos.

Everything here is a read-only eBay Browse API call (app token) or a plain image
download from eBay's CDN. ``analyze_listing`` turns a listing plus its decoded
photos into a saved-ready ``AnalysisResult`` tagged ``source="ebay"``.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import parse_qs, urlparse

import cv2
import httpx
from PIL import Image

from app.models.grader import AnalysisResult, Slab
from app.services.ebay_pricing import BROWSE_SEARCH_URL, _get_oauth_token
from app.services.grading import parse_grading

logger = logging.getLogger(__name__)

GET_ITEM_BY_LEGACY_URL = "https://api.ebay.com/buy/browse/v1/item/get_item_by_legacy_id"
MARKETPLACE_HEADER = {"X-EBAY-C-MARKETPLACE-ID": "EBAY_US"}
IMAGE_TIMEOUT_S = 15.0
# eBay's CDN serves any size up to the original; 1600 is the largest variant.
_SIZE_RE = re.compile(r"/s-l\d+\.(?:jpe?g|png|webp)(?=$|\?)", re.IGNORECASE)
_LARGEST_VARIANT = "/s-l1600.jpg"
# Anything bigger than this is not a listing photo; refuse to decode it.
_MAX_IMAGE_PIXELS = 40_000_000

_ITEM_ID_RE = re.compile(r"^\d{9,15}$")


class EbayUnavailable(RuntimeError):
    """No eBay app credentials configured (or the token request failed)."""


class EbayFetchError(RuntimeError):
    """eBay answered, but not with a usable listing."""


@dataclass
class Listing:
    item_id: str
    title: str
    listing_url: str
    price: float
    shipping: float
    image_urls: list[str]  # as listed, primary first; download_images upsizes them
    company: str | None
    grade: str | None
    condition_id: int | None
    aspects: dict[str, str] = field(default_factory=dict)
    thumbnail_url: str | None = None

    @property
    def total_cost(self) -> float:
        return round(self.price + self.shipping, 2)


def parse_item_id(url_or_id: str) -> str | None:
    """eBay item id from a bare id or any eBay listing URL (any site, mobile, ``?item=``)."""
    text = url_or_id.strip()
    if _ITEM_ID_RE.match(text):
        return text
    parsed = urlparse(text if "://" in text else f"https://{text}")
    host = (parsed.hostname or "").lower()
    if not re.search(r"(^|\.)ebay\.[a-z.]+$", host):
        return None
    for value in parse_qs(parsed.query).get("item", []):
        if _ITEM_ID_RE.match(value):
            return value
    segments = [s for s in parsed.path.split("/") if s]
    if "itm" in segments:
        for segment in reversed(segments[segments.index("itm") + 1 :]):
            if _ITEM_ID_RE.match(segment):
                return segment
    return None


def largest_image_url(url: str) -> str:
    """Rewrite an eBay CDN ``s-l<N>`` image URL to the largest (1600px) JPEG variant."""
    return _SIZE_RE.sub(_LARGEST_VARIANT, url, count=1)


def _money(obj: dict[str, Any] | None) -> float:
    try:
        return float((obj or {}).get("value") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _image_urls(item: dict[str, Any]) -> list[str]:
    raw = [item.get("image", {}).get("imageUrl"), *(i.get("imageUrl") for i in item.get("additionalImages") or [])]
    return list(dict.fromkeys(u for u in raw if u))


def _aspects(item: dict[str, Any]) -> dict[str, str]:
    """Item specifics plus condition descriptors (where Browse puts a slab's grader/grade)."""
    aspects = {a["name"]: str(a.get("value", "")) for a in item.get("localizedAspects") or [] if a.get("name")}
    for desc in item.get("conditionDescriptors") or []:
        values = [v.get("content", "") for v in desc.get("values") or []]
        if desc.get("name") and values:
            aspects.setdefault(desc["name"], values[0])
    return aspects


def listing_from_item(item: dict[str, Any]) -> Listing:
    """Build a ``Listing`` from a Browse item or item summary."""
    aspects = _aspects(item)
    try:
        condition_id: int | None = int(item.get("conditionId") or 0) or None
    except (TypeError, ValueError):
        condition_id = None
    title = item.get("title") or ""
    grading = parse_grading({"title": title, "aspects": aspects, "condition_id": condition_id})
    item_id = str(item.get("legacyItemId") or "")
    options = item.get("shippingOptions") or []
    return Listing(
        item_id=item_id,
        title=title,
        listing_url=(item.get("itemWebUrl") or f"https://www.ebay.com/itm/{item_id}").split("?")[0],
        price=_money(item.get("price")),
        shipping=_money(options[0].get("shippingCost")) if options else 0.0,
        image_urls=_image_urls(item),
        company=grading.company,
        grade=grading.grade,
        condition_id=condition_id,
        aspects=aspects,
        thumbnail_url=item.get("image", {}).get("imageUrl"),
    )


async def browse_get(client: httpx.AsyncClient, url: str, params: dict[str, str]) -> httpx.Response:
    """GET a Browse API endpoint with the app token. Raises ``EbayUnavailable`` without credentials."""
    token = await _get_oauth_token(client)
    if not token:
        raise EbayUnavailable("eBay app credentials are not configured")
    headers = {"Authorization": f"Bearer {token}", **MARKETPLACE_HEADER}
    return await client.get(url, params=params, headers=headers, timeout=15.0)


async def search_items(client: httpx.AsyncClient, params: dict[str, str]) -> dict[str, Any]:
    """One Browse ``item_summary/search`` page. Raises ``EbayFetchError`` on a non-200."""
    resp = await browse_get(client, BROWSE_SEARCH_URL, params)
    if resp.status_code != 200:
        raise EbayFetchError(f"eBay search failed ({resp.status_code}): {_error_message(resp)}")
    return resp.json()


def _error_message(resp: httpx.Response) -> str:
    try:
        errors = resp.json().get("errors") or []
    except ValueError:
        return resp.text[:200]
    return "; ".join(str(e.get("longMessage") or e.get("message") or e) for e in errors) or resp.text[:200]


async def fetch_listing(item_id: str, client: httpx.AsyncClient | None = None) -> Listing:
    """Fetch one listing by legacy item id (Browse ``get_item_by_legacy_id``)."""
    if client is None:
        async with httpx.AsyncClient() as own:
            return await fetch_listing(item_id, own)
    resp = await browse_get(client, GET_ITEM_BY_LEGACY_URL, {"legacy_item_id": item_id})
    if resp.status_code != 200:
        message = _error_message(resp)
        if "item_group" in message.lower() or "item group" in message.lower():
            raise EbayFetchError("Multi-variation listings aren't supported; open a single-card listing")
        raise EbayFetchError(f"eBay item {item_id} not available ({resp.status_code}): {message}")
    return listing_from_item(resp.json())


async def _download_one(client: httpx.AsyncClient, url: str) -> Image.Image | None:
    """The largest variant of ``url``, falling back to ``url`` itself if that 404s."""
    try:
        for candidate in dict.fromkeys((largest_image_url(url), url)):
            resp = await client.get(candidate, timeout=IMAGE_TIMEOUT_S, follow_redirects=True)
            if resp.status_code == 404:
                continue
            resp.raise_for_status()
            return await asyncio.to_thread(_decode, resp.content, candidate)
        logger.warning("Grader image not found: %s", url)
    except (httpx.HTTPError, OSError, ValueError) as exc:
        logger.warning("Grader image download failed for %s: %s", url, exc)
    return None


def _decode(data: bytes, url: str) -> Image.Image:
    with Image.open(io.BytesIO(data)) as img:
        if img.width * img.height > _MAX_IMAGE_PIXELS:
            raise ValueError(f"image too large ({img.width}x{img.height})")
        rgb = img.convert("RGB")
    rgb.info["source_url"] = url
    return rgb


async def download_images(
    urls: list[str], limit: int = 6, client: httpx.AsyncClient | None = None
) -> list[Image.Image]:
    """Download and decode up to ``limit`` listing photos (RGB), in order, skipping failures.

    Each URL is fetched at its largest CDN variant (``largest_image_url``);
    each image's ``info["source_url"]`` is the URL actually downloaded."""
    if client is None:
        async with httpx.AsyncClient() as own:
            return await download_images(urls, limit, own)
    images = await asyncio.gather(*(_download_one(client, u) for u in urls[:limit]))
    return [img for img in images if img is not None]


# Rectify flags that mean the crop isn't a trustworthy card: such a photo is only
# used when no photo of that side rectified cleanly.
_UNRELIABLE_FLAGS = frozenset({"card_not_detected", "card_fills_frame", "card_not_located_in_slab", "card_cut_off"})


@dataclass(frozen=True)
class _PhotoRead:
    image: Image.Image
    is_back: bool
    reliable: bool
    card_width: int  # rectified card width, px: the photo's definition


def _read_photo(image: Image.Image) -> _PhotoRead:
    from app.services.grader.rectify import rectify
    from app.services.identification.card_back import is_card_back

    try:
        rect = rectify(image, slab_hint=True)
        is_back = is_card_back(Image.fromarray(cv2.cvtColor(rect.image, cv2.COLOR_BGR2RGB)))
    except (cv2.error, ValueError) as exc:
        logger.warning("Card-back check failed: %s", exc)
        return _PhotoRead(image, False, False, 0)
    reliable = not _UNRELIABLE_FLAGS.intersection(rect.flags)
    return _PhotoRead(image, is_back, reliable, rect.image.shape[1])


def _best(reads: list[_PhotoRead]) -> Image.Image:
    """The clean crop with the most pixels across the card; without any clean one, the first photo.

    ``reads`` is non-empty and in listing order. Width is only compared among
    clean crops: a bad crop (a label close-up, a photo of the slab at an angle)
    is often the widest of all."""
    reliable = [r for r in reads if r.reliable]
    return max(reliable, key=lambda r: r.card_width).image if reliable else reads[0].image


def pick_front_back(images: list[Image.Image]) -> tuple[Image.Image, Image.Image | None]:
    """Choose the card front and back among a listing's photos. CPU-heavy: call from a thread.

    Each photo is rectified (a slab's back shows the card back through the
    plastic) and checked with the card-back detector. Listings often show a
    side twice (full slab shot + close-up), so per side the photo whose card
    rectified cleanly and widest in px — the most definition — wins. Without a
    detected back the photo order stands: [0] front, [1] back.
    """
    if not images:
        raise ValueError("no images")
    reads = [_read_photo(image) for image in images]
    fronts = [r for r in reads if not r.is_back]
    backs = [r for r in reads if r.is_back]
    if not backs:
        return images[0], images[1] if len(images) > 1 else None
    if not fronts:
        return _best(backs), None  # only backs: analyze_images grades it as a lone back
    return _best(fronts), _best(backs)


def analyze_listing(
    listing: Listing, images: list[Image.Image], slab: Slab, *, photo_source: Literal["ebay", "psa"] = "ebay"
) -> AnalysisResult:
    """Grade a listing's photos and tag the result with the listing. CPU-heavy: call from a thread.

    ``photo_source`` says whether ``images`` are the listing's photos or PSA's cert scans."""
    from app.services.grader import analyze_images
    from app.services.grader.psa_source import cert_number

    front, back = pick_front_back(images)
    urls = (front.info.get("source_url"), back.info.get("source_url") if back is not None else None)
    result = analyze_images(front, back, slab=slab, analysis_id=uuid.uuid4().hex, source_urls=urls)
    return result.model_copy(
        update={
            "source": "ebay",
            "item_id": listing.item_id,
            "listing_url": listing.listing_url,
            "title": listing.title,
            "cert_number": cert_number(listing),
            "photo_source": photo_source,
        }
    )
