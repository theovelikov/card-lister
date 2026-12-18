"""Shared helpers extracted from scripts/build_card_db.py.

build_card_db.py re-exports these names (refactor-shim) so existing importers
keep working unchanged.
"""

from scripts.cardbuild.image_hash import (
    IMAGES_DIR,
    SESSION,
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
    download_image,
)
from scripts.cardbuild.limitless import LIMITLESS_BASE, LIMITLESS_CDN, limitless_get
from scripts.cardbuild.normalize import (
    KEEP_FULL_NUMBER_SETS,
    _clean_product_name,
    _normalize_card_number,
    normalize_card_number,
)
from scripts.cardbuild.set_metadata import TCGCSV_SUPPLEMENTAL_SETS

__all__ = [
    "IMAGES_DIR",
    "KEEP_FULL_NUMBER_SETS",
    "LIMITLESS_BASE",
    "LIMITLESS_CDN",
    "SESSION",
    "TCGCSV_SUPPLEMENTAL_SETS",
    "_clean_product_name",
    "_normalize_card_number",
    "compute_artwork_dhash",
    "compute_artwork_hue_phash",
    "compute_artwork_phash",
    "download_image",
    "limitless_get",
    "normalize_card_number",
]
