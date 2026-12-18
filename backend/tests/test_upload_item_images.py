"""upload_item_images must host every non-http image reference before eBay sees it.

eBay rejects server-relative imageUrls (error 25721 "Incorrect URL format"),
so local /uploads/ scan paths and data URIs have to be uploaded to EPS and
replaced with hosted URLs, while already-hosted http(s) URLs pass through.

It also drops pictures eBay would reject as under-resolution (error 25002,
500px on the longest side), so test images here are card-sized on purpose.
"""

import base64
import io
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

from app.models.card import Card, EbayListingItem
from app.services.ebay_inventory_primitives import upload_item_images

pytestmark = pytest.mark.asyncio


def _png_data_uri(size: tuple[int, int] = (600, 825)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _make_item(**kwargs) -> EbayListingItem:
    card = Card(id="sm4-84", name="Regigigas", number="84", set_id="sm4", set_name="Crimson Invasion")
    return EbayListingItem(card=card, condition="NM", finish="Holo", price=2.99, quantity=1, **kwargs)


async def test_local_image_urls_get_uploaded_and_replaced(tmp_path):
    slot_png = tmp_path / "img_0131.png"
    Image.new("RGB", (600, 825), (30, 30, 200)).save(slot_png, format="PNG")

    uploaded: list[str] = []

    async def fake_upload(image_bytes, filename, client=None, token=None):
        assert image_bytes[:2] == b"\xff\xd8"  # resolved to JPEG, not raw PNG
        uploaded.append(filename)
        return f"https://i.ebayimg.com/{filename}"

    with (
        patch("app.services.ebay_inventory_primitives._UPLOADS_DIR", tmp_path),
        patch("app.services.ebay_inventory_primitives.upload_image", AsyncMock(side_effect=fake_upload)),
    ):
        item = _make_item(image_urls=["/uploads/img_0131.png", "https://images.pokemontcg.io/sm4/84_hires.png"])
        result = await upload_item_images(item)

    assert uploaded == ["image_1.jpg"]
    assert result.image_urls == [
        "https://i.ebayimg.com/image_1.jpg",
        "https://images.pokemontcg.io/sm4/84_hires.png",
    ]
    assert all(u.startswith("http") for u in result.image_urls)


async def test_data_uri_and_b64_fields_combine_in_order():
    async def fake_upload(image_bytes, filename, client=None, token=None):
        return f"https://i.ebayimg.com/{filename}"

    with patch("app.services.ebay_inventory_primitives.upload_image", AsyncMock(side_effect=fake_upload)):
        item = _make_item(front_image_b64=_png_data_uri(), image_urls=[_png_data_uri()])
        result = await upload_item_images(item)

    assert result.image_urls == ["https://i.ebayimg.com/front.jpg", "https://i.ebayimg.com/image_1.jpg"]


async def test_hosted_url_keeps_its_place_ahead_of_an_uploaded_one(tmp_path):
    """Declared order is the listing's picture order — eBay shows the first as the gallery.

    Catalog art (hosted) followed by the stock card back (local) has to come back
    in that order, not with the uploaded back promoted ahead of the artwork.
    """
    back_png = tmp_path / "card_back_pokemon.jpg"
    Image.new("RGB", (746, 1028), (20, 30, 120)).save(back_png, format="JPEG")

    async def fake_upload(image_bytes, filename, client=None, token=None):
        return f"https://i.ebayimg.com/{filename}"

    catalog = "https://images.pokemontcg.io/sm4/84_hires.png"
    with (
        patch("app.services.ebay_inventory_primitives._ASSETS_DIR", tmp_path),
        patch("app.services.ebay_inventory_primitives.upload_image", AsyncMock(side_effect=fake_upload)),
    ):
        item = _make_item(image_urls=[catalog, "/assets/card_back_pokemon.jpg"])
        result = await upload_item_images(item)

    assert result.image_urls == [catalog, "https://i.ebayimg.com/image_2.jpg"]


async def test_all_hosted_urls_pass_through_without_upload():
    upload = AsyncMock()
    with patch("app.services.ebay_inventory_primitives.upload_image", upload):
        item = _make_item(image_urls=["https://images.pokemontcg.io/sm4/84_hires.png"])
        result = await upload_item_images(item)

    upload.assert_not_awaited()
    assert result.image_urls == ["https://images.pokemontcg.io/sm4/84_hires.png"]


async def test_undersized_scan_is_dropped_in_favour_of_a_hosted_picture():
    """A legacy 147x200 thumbnail must never be uploaded — eBay rejects it at publish."""
    upload = AsyncMock()
    hosted = "https://i.ebayimg.com/00/s/MTA0MFg3NjI=/z/abc/$_12.JPG"
    with patch("app.services.ebay_inventory_primitives.upload_image", upload):
        item = _make_item(image_urls=[_png_data_uri((147, 200)), hosted])
        result = await upload_item_images(item)

    upload.assert_not_awaited()
    assert result.image_urls == [hosted]


async def test_only_undersized_pictures_raises_with_dimensions():
    with patch("app.services.ebay_inventory_primitives.upload_image", AsyncMock()):
        item = _make_item(image_urls=[_png_data_uri((147, 200))])
        with pytest.raises(RuntimeError, match=r"147x200"):
            await upload_item_images(item)


async def test_local_image_upload_failure_raises():
    with patch(
        "app.services.ebay_inventory_primitives.upload_image",
        AsyncMock(side_effect=RuntimeError("EPS down")),
    ):
        item = _make_item(image_urls=[_png_data_uri()])
        with pytest.raises(RuntimeError, match=r"(?i)image 1"):
            await upload_item_images(item)
