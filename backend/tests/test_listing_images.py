"""Pictures under eBay's 500px minimum (error 25002) must never reach a listing.

Legacy scan sessions kept only a ~147x200 thumbnail of the card, and preferring
that over the full-res picture already on the listing is what made publishes
fail late with a cryptic error.
"""

import base64
import io

from PIL import Image

from app.services import listing_images

# Real shapes from production: the dim segment base64-decodes to the original size.
TINY_HOSTED = "https://i.ebayimg.com/00/s/MjAwWDE0Ng==/z/fakeTinyImage001/$_1.JPG?set_id=8800004005"
BIG_HOSTED = "https://i.ebayimg.com/00/s/MTA0MFg3NjI=/z/fakeBigImage0002/$_12.PNG?set_id=880000500F"
BIG_THUMB_VARIANT = "https://i.ebayimg.com/00/s/MTA0MFg3NjI=/z/fakeBigImage0002/$_1.PNG?set_id=880000500F"


def _data_uri(size: tuple[int, int]) -> str:
    buf = io.BytesIO()
    Image.new("RGB", size, (120, 120, 120)).save(buf, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def test_hosted_dims_is_none_when_unreadable():
    assert listing_images.hosted_dims("https://images.pokemontcg.io/sm4/84_hires.png") is None
    assert listing_images.hosted_dims("https://i.ebayimg.com/00/s/not-base64!/z/abc/$_12.JPG") is None


def test_unknown_dimensions_are_allowed_through():
    # Non-eBay hosts carry no dims; eBay itself is the final judge, so don't guess.
    assert listing_images.is_publishable("https://images.pokemontcg.io/sm4/84_hires.png")


def test_hosted_picture_is_judged_by_its_encoded_dims():
    assert not listing_images.is_publishable(TINY_HOSTED)
    assert listing_images.is_publishable(BIG_HOSTED)


def test_local_picture_is_measured():
    assert not listing_images.is_publishable(_data_uri((147, 200)))
    assert listing_images.is_publishable(_data_uri((600, 825)))


def test_upgrade_variant_targets_the_large_listing_size():
    assert listing_images.upgrade_variant(BIG_THUMB_VARIANT) == BIG_HOSTED
    assert listing_images.upgrade_variant(BIG_HOSTED) == BIG_HOSTED
    # A thumbnail of a genuinely tiny original stays as-is — there's nothing bigger.
    assert listing_images.upgrade_variant(TINY_HOSTED) == TINY_HOSTED
