"""_collect_images picks the best picture available for a new listing.

The ordering that matters: a usable scan of the actual card beats the listing's
existing picture, which beats catalog stock art — but an undersized scan (the
legacy 147x200 thumbnails) is skipped entirely rather than sent to eBay.
"""

import base64
import io
from unittest.mock import patch

from PIL import Image

from app.models.card import Card
from app.routers.inventory.locations import _collect_images

BIG_HOSTED_FRONT = "https://i.ebayimg.com/00/s/MTA0MFg3NjI=/z/front/$_12.JPG"
BIG_HOSTED_BACK = "https://i.ebayimg.com/00/s/MTA0MFg3NjI=/z/back/$_12.JPG"


def _data_uri(size: tuple[int, int], color: tuple[int, int, int] = (120, 120, 120)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _card() -> Card:
    return Card(
        id="sv8pt5-78",
        name="Noctowl",
        number="78",
        set_id="sv8pt5",
        set_name="Prismatic Evolutions",
        image_url_large="https://images.pokemontcg.io/sv8pt5/78_hires.png",
    )


def _row(**kwargs) -> dict:
    return {"storage_location": "Box1 - 23-12", "ebay_item_id": "206000000105", "image_url": "", **kwargs}


def _collect(scans: list[str], cache_items: list[dict], row: dict | None = None):
    with (
        patch("app.services.channel_move._scan_images_for_slot", return_value=scans),
        patch("app.services.ebay_inventory_cache.load_cache", return_value={"items": cache_items}),
    ):
        return _collect_images([row or _row()], _card())


def test_usable_scan_wins():
    scan_front = _data_uri((600, 825), (200, 30, 30))
    scan_back = _data_uri((600, 825), (30, 30, 200))
    urls, source = _collect([scan_front, scan_back], [])
    assert urls == [scan_front, scan_back]
    assert source == "scan"


def test_undersized_scan_falls_back_to_the_listing_pictures():
    cache = [{"item_id": "206000000105", "image_urls": [BIG_HOSTED_FRONT, BIG_HOSTED_BACK]}]
    urls, source = _collect([_data_uri((147, 200)), _data_uri((146, 200))], cache)
    # Both sides of the card come along — the single inventory.image_url loses the back.
    assert urls == [BIG_HOSTED_FRONT, BIG_HOSTED_BACK]
    assert source == "listing"


def test_thumbnail_variant_of_a_hosted_picture_is_upgraded():
    row = _row(ebay_item_id="", image_url="https://i.ebayimg.com/00/s/MTA0MFg3NjI=/z/front/$_1.JPG")
    urls, source = _collect([_data_uri((147, 200))], [], row)
    assert urls == [BIG_HOSTED_FRONT]
    assert source == "listing"


def test_no_usable_photo_falls_back_to_catalog_art():
    urls, source = _collect([_data_uri((147, 200))], [], _row(ebay_item_id="", image_url=""))
    assert urls == ["https://images.pokemontcg.io/sv8pt5/78_hires.png"]
    assert source == "catalog"


def test_row_pinned_to_catalog_art_keeps_it_over_a_perfectly_good_scan():
    """The seller chose stock art for this copy when listing it — honour that on re-list."""
    scan = _data_uri((600, 825))
    urls, source = _collect([scan], [], _row(use_catalog_images=1))
    assert urls == ["https://images.pokemontcg.io/sv8pt5/78_hires.png", "/assets/card_back_pokemon.jpg"]
    assert source == "catalog_pinned"  # not "catalog" — callers must not warn about a deliberate choice


def test_undersized_listing_picture_is_rejected_too():
    row = _row(ebay_item_id="", image_url="https://i.ebayimg.com/00/s/MjAwWDE0Ng==/z/tiny/$_1.JPG")
    urls, source = _collect([], [], row)
    assert source == "catalog"
    assert urls == ["https://images.pokemontcg.io/sv8pt5/78_hires.png"]
