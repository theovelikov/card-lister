"""Card-image proxy with on-disk caching and batch pre-warming.

Card image URLs in the DB point straight at remote CDNs (images.pokemontcg.io,
tcgplayer-cdn.tcgplayer.com). Hitting those on every session load is the cause of
slow image loads. This router downloads each image once to ``DATA_DIR/card_images``
and serves it from disk with immutable cache headers, so repeat loads — across any
session — are instant and survive CDN slowness/outages.

Two things make the *cold* path fast too:
  * A single module-level ``httpx.Client`` with connection keep-alive, so we don't
    pay a fresh TLS handshake to the CDN for every image.
  * ``POST /card-images/warm`` lets the frontend pre-download a whole table's images
    concurrently in the background, so by the time a row scrolls into view its image
    is already on disk.

Only an explicit host allowlist is fetched (SSRF guard); anything else is rejected.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

from app.config import DATA_DIR

logger = logging.getLogger(__name__)

router = APIRouter(tags=["card-images"])

# Only these hosts are ever fetched. Keep in sync with the frontend allowlist
# in frontend/src/lib/cardImage.ts.
ALLOWED_HOSTS = frozenset(
    {
        # Pokemon
        "images.pokemontcg.io",
        "limitlesstcg.nyc3.cdn.digitaloceanspaces.com",
        "assets.tcgdex.net",
        "static.tcgcollector.com",
        "images.scrydex.com",
        "media.pokipair.com",
        "tcg.mik.moe",
        "tcgplayer-cdn.tcgplayer.com",
        # MTG
        "cards.scryfall.io",
    }
)

# 1 year, immutable — card images at a given URL never change content.
_CACHE_CONTROL = "public, max-age=31536000, immutable"
_ALLOWED_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})

CACHE_DIR = DATA_DIR / "card_images"

# Shared client: connection keep-alive means sequential/parallel fetches to the
# same CDN reuse TLS connections instead of handshaking every time.
_client = httpx.Client(
    timeout=15.0,
    follow_redirects=True,
    limits=httpx.Limits(max_connections=48, max_keepalive_connections=24),
    headers={"User-Agent": "pokemon-card-lister/1.0"},
)

# Image warming is opportunistic. Six downloads fill the visible rows quickly
# without competing with cold-start pricing and identification for dozens of
# sockets at once.
_warm_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="card-warm")

# Per-URL locks so concurrent requests for the same image coalesce onto one
# download (the rest wait, then serve from disk) instead of all hitting the CDN.
_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}
_queued_urls: set[str] = set()


def _cache_path(url: str) -> Path:
    """Stable on-disk filename for a remote image URL."""
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
    ext = Path(urlparse(url).path).suffix.lower()
    if ext not in _ALLOWED_EXTS:
        ext = ".img"
    return CACHE_DIR / f"{digest}{ext}"


def _lock_for(url: str) -> threading.Lock:
    with _locks_guard:
        lk = _locks.get(url)
        if lk is None:
            lk = threading.Lock()
            _locks[url] = lk
        return lk


def _ensure_cached(url: str) -> Path | None:
    """Return the on-disk path for ``url``, downloading it once if needed.

    Concurrent callers for the same URL coalesce on a per-URL lock. Returns None
    if the download failed.
    """
    cached = _cache_path(url)
    if cached.exists():
        return cached
    with _lock_for(url):
        if cached.exists():  # filled while we waited on the lock
            return cached
        try:
            resp = _client.get(url)
            resp.raise_for_status()
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = cached.with_suffix(cached.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_bytes(resp.content)
            os.replace(tmp, cached)  # atomic publish
            return cached
        except Exception as e:
            logger.warning("card-image proxy fetch failed for %s: %s", url, e)
            return None


def resolve_card_image_path(ref: str, *, download: bool = True) -> Path | None:
    """Map a catalog image reference to a file on disk, or None.

    Catalog rows store their image two ways, and callers that want the *pixels*
    rather than a response (the scan/match alignment, offline harnesses) need
    both: a remote CDN URL, which goes through the same allowlist and
    ``_ensure_cached`` download the proxy route uses, and a local
    ``/card-images/<file>`` path for build/repair pipeline output, which reuses
    the same basename guard as the local route.

    ``download=False`` answers only from what is already cached — for batch
    tooling that would otherwise pull thousands of images.
    """
    if not ref:
        return None
    if ref.startswith("/card-images/") or not ref.startswith(("http://", "https://")):
        filename = ref.rsplit("/", 1)[-1]
        if filename != os.path.basename(filename) or filename.startswith("."):
            return None
        path = CACHE_DIR / filename
        if path.suffix.lower() not in _ALLOWED_EXTS or not path.is_file():
            return None
        return path

    if (urlparse(ref).hostname or "") not in ALLOWED_HOSTS:
        return None
    if not download:
        cached = _cache_path(ref)
        return cached if cached.exists() else None
    return _ensure_cached(ref)


@router.get("/card-images")
def proxy_card_image(url: str = Query(..., description="Remote CDN image URL to proxy")):
    """Serve a card image from local disk, downloading it once on first request.

    Sync ``def`` on purpose: FastAPI runs it in a threadpool so the network/disk
    IO never blocks the event loop.
    """
    host = urlparse(url).hostname or ""
    if host not in ALLOWED_HOSTS:
        # SSRF / open-proxy guard: only fetch known card CDNs.
        raise HTTPException(status_code=400, detail="host not allowed")

    cached = _ensure_cached(url)
    if cached is None:
        # Best-effort: let the browser hit the CDN directly so it still resolves.
        return RedirectResponse(url, status_code=302)
    return FileResponse(cached, headers={"Cache-Control": _CACHE_CONTROL})


@router.get("/card-images/{filename}")
def serve_local_card_image(filename: str):
    """Serve a locally-stored card image, e.g. ``/card-images/mcd24-6.png``.

    Some catalog rows store their image as a local file under
    ``DATA_DIR/card_images`` (build/repair pipeline output: promo/reprint sets
    like mcd24, wcd, svp, …) rather than a remote CDN URL. The ``?url=`` proxy
    route only handles remote fetches, so without this these rows render as a
    broken/"?" image throughout the UI (match panel, set-coverage grid, …).

    Path-traversal guarded (single basename only); 404 when absent.
    """
    if filename != os.path.basename(filename) or filename.startswith("."):
        raise HTTPException(status_code=404)
    path = CACHE_DIR / filename
    if path.suffix.lower() not in _ALLOWED_EXTS or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path, headers={"Cache-Control": _CACHE_CONTROL})


class WarmRequest(BaseModel):
    urls: list[str]


def _warm_one(url: str) -> None:
    try:
        _ensure_cached(url)
    finally:
        with _locks_guard:
            _queued_urls.discard(url)


@router.post("/card-images/warm")
def warm_card_images(req: WarmRequest):
    """Pre-download a batch of card images into the cache, in the background.

    Returns immediately; downloads continue on the warm pool. Already-cached and
    off-allowlist URLs are skipped. Lets the frontend warm a whole table's images
    on load so scrolling never waits on a cold CDN fetch.
    """
    queued = 0
    already = 0
    for url in dict.fromkeys(req.urls):  # dedup, preserve order
        host = urlparse(url).hostname or ""
        if host not in ALLOWED_HOSTS:
            continue
        if _cache_path(url).exists():
            already += 1
            continue
        # Repeated renders can submit the same URL before its first download
        # reaches disk. Coalesce those queued/in-flight jobs too.
        with _locks_guard:
            if url in _queued_urls:
                continue
            _queued_urls.add(url)
        try:
            _warm_pool.submit(_warm_one, url)
        except Exception:
            with _locks_guard:
                _queued_urls.discard(url)
            raise
        queued += 1
    return {"queued": queued, "cached": already}
