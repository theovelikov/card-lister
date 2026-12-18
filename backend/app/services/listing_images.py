"""Decide whether an image is good enough to put on an eBay listing.

eBay rejects any picture under 500px on its longest side with error 25002
("The resolution for provided picture(s) does not meet eBay's Picture Policy
requirements"), and it only does so at *publish* time — after the offer is
created — so an undersized picture surfaces as a cryptic late failure.

Two shapes of image reach the publish path and both are checked here:

* **eBay-hosted URLs** — ``https://i.ebayimg.com/00/s/<dims>/z/<id>/$_12.JPG``.
  The ``<dims>`` segment base64-decodes to the *original* upload dimensions
  (e.g. ``MTA0MFg3NjI=`` -> ``1040X762``), so no network round-trip is needed.
* **Local references** — ``/uploads/...`` paths or ``data:`` URIs, measured
  with a PIL header read.

Used both to *pick* the best image for a new listing
(``routers/inventory/locations.py``) and as a hard guard right before upload
(``ebay_inventory_primitives.upload_item_images``).
"""

from __future__ import annotations

import base64
import binascii
import io
import logging
import re

logger = logging.getLogger(__name__)

# eBay Picture Policy: 500px on the longest side (error 25002).
MIN_LONGEST_SIDE = 500

# Legacy eBay image URL: /00/s/<base64 dims>/z/<id>/$_<variant>.<ext>
_DIMS_RE = re.compile(r"/s/([^/]+)/")
_DIMS_DECODED_RE = re.compile(r"^(\d{1,5})[xX](\d{1,5})$")
_VARIANT_RE = re.compile(r"/\$_\d+\.(\w+)")

# $_12 is the large *listing* variant — the one to hand to eBay's APIs, which
# fetch and re-host it. It serves at most 500px on the longest side.
_LISTING_VARIANT = "$_12"

# $_10 serves the original upload at full size. Only for downloading the bytes
# ourselves (see scripts/repair_legacy_scan_previews.py) — eBay warns against
# passing viewing variants to the listing APIs.
_ORIGINAL_VARIANT = "$_10"


def is_hosted(url: str) -> bool:
    """True for an already-hosted absolute URL (as opposed to a local ref)."""
    return url.startswith(("http://", "https://"))


def hosted_dims(url: str) -> tuple[int, int] | None:
    """Original dimensions encoded in an eBay image URL, or None if unreadable.

    Note these are the dimensions of the *original upload*, and eBay writes them
    long-side-first regardless of orientation, so only ``max()`` is meaningful.
    The variant actually served may be smaller ($_12 caps at 500px).

    Returns None for non-eBay URLs and for malformed/undecodable dim segments —
    callers treat that as "unknown", not "too small".
    """
    match = _DIMS_RE.search(url)
    if not match:
        return None
    try:
        decoded = base64.b64decode(match.group(1), validate=True).decode("ascii")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    dims = _DIMS_DECODED_RE.match(decoded)
    if not dims:
        return None
    return int(dims.group(1)), int(dims.group(2))


def upgrade_variant(url: str) -> str:
    """Rewrite a thumbnail variant (``$_1``) to the large listing variant.

    Only applied when the URL's own dims say the original is big enough to be
    worth requesting; otherwise the URL is returned unchanged (a bigger variant
    of a tiny original is still a tiny original).
    """
    dims = hosted_dims(url)
    if dims is None or max(dims) < MIN_LONGEST_SIDE:
        return url
    return _VARIANT_RE.sub(lambda m: f"/{_LISTING_VARIANT}.{m.group(1)}", url, count=1)


def original_url(url: str) -> str:
    """Rewrite a hosted eBay URL to the variant that serves the full original.

    For fetching the bytes ourselves — never hand this to eBay's listing APIs.
    """
    return _VARIANT_RE.sub(lambda m: f"/{_ORIGINAL_VARIANT}.{m.group(1)}", url, count=1)


def local_dims(reference: str) -> tuple[int, int] | None:
    """Dimensions of a ``/uploads/...`` path, ``data:`` URI or raw base64.

    Returns None when the reference can't be read or decoded.
    """
    from PIL import Image

    from app.services.ebay_inventory_primitives import _load_image_bytes

    try:
        raw = _load_image_bytes(reference)
        with Image.open(io.BytesIO(raw)) as img:
            return img.size
    except Exception:  # unreadable file, bad base64, not an image
        logger.debug("Could not measure image reference %.60s", reference, exc_info=True)
        return None


def image_dims(reference: str) -> tuple[int, int] | None:
    """Dimensions of any image reference — hosted URL or local ref."""
    return hosted_dims(reference) if is_hosted(reference) else local_dims(reference)


def is_publishable(reference: str) -> bool:
    """True when the image is at least MIN_LONGEST_SIDE on its longest side.

    Unknown dimensions count as publishable: a hosted URL we can't parse may
    well be fine, and eBay is the final judge. Only images we can *prove* are
    undersized get rejected.
    """
    dims = image_dims(reference)
    return dims is None or max(dims) >= MIN_LONGEST_SIDE


def describe(reference: str) -> str:
    """Short '640x480' / 'unknown size' label for error messages."""
    dims = image_dims(reference)
    return f"{dims[0]}x{dims[1]}" if dims else "unknown size"
