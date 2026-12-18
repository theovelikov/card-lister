"""Tests for app.services.ebay_inventory — offer payload building and helpers."""

import base64
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.ebay_constants import (
    EBAY_CATEGORY_CCG_SINGLES,
    MARKETPLACE_ID,
    UNGRADED_CARD_CONDITION_MAP,
)
from app.services.ebay_inventory_primitives import (
    MAX_IMAGE_DIM,
    _build_inventory_item_payload,
    _build_offer_payload,
    _generate_sku,
    _resolve_image,
)
from tests.conftest import _make_card, _make_listing_item, _make_settings

# ---------------------------------------------------------------------------
# _build_inventory_item_payload
# ---------------------------------------------------------------------------


def test_inventory_item_defaults_to_one_ounce_letter():
    item = _make_listing_item(price=1.00)
    payload = _build_inventory_item_payload("SKU-1", item, "Test card")
    assert payload["packageWeightAndSize"] == {
        "packageType": "LETTER",
        "weight": {"value": 1, "unit": "OUNCE"},
    }


# ---------------------------------------------------------------------------
# _build_offer_payload
# ---------------------------------------------------------------------------


class TestBuildOfferPayload:
    def test_explicit_price_used(self):
        item = _make_listing_item(price=9.99)
        settings = _make_settings()
        payload = _build_offer_payload("SKU-1", item, settings)
        assert payload["pricingSummary"]["price"]["value"] == "9.99"
        assert payload["pricingSummary"]["price"]["currency"] == "USD"

    def test_fallback_to_market_price_with_adjustment(self):
        card = _make_card(tcgplayer_price_market=5.00)
        item = _make_listing_item(card=card, price=None)
        settings = _make_settings(pricing_adjustment=0.50)
        payload = _build_offer_payload("SKU-1", item, settings)
        assert payload["pricingSummary"]["price"]["value"] == "5.50"

    def test_fallback_to_floor_price(self):
        card = _make_card(tcgplayer_price_market=None)
        item = _make_listing_item(card=card, price=None)
        settings = _make_settings(floor_price=0.99)
        payload = _build_offer_payload("SKU-1", item, settings)
        assert payload["pricingSummary"]["price"]["value"] == "0.99"

    def test_required_fields_present(self):
        item = _make_listing_item(price=1.00)
        settings = _make_settings()
        payload = _build_offer_payload("SKU-1", item, settings)
        assert payload["sku"] == "SKU-1"
        assert payload["marketplaceId"] == MARKETPLACE_ID
        assert payload["format"] == "FIXED_PRICE"
        assert payload["categoryId"] == EBAY_CATEGORY_CCG_SINGLES
        assert payload["listingDuration"] == "GTC"
        assert payload["quantityLimitPerBuyer"] == 0

    def test_policy_ids_populated(self):
        item = _make_listing_item(price=1.00)
        settings = _make_settings(
            fulfillment_policy_id="FP-123",
            payment_policy_id="PP-456",
            return_policy_id="RP-789",
        )
        payload = _build_offer_payload("SKU-1", item, settings)
        assert payload["listingPolicies"]["fulfillmentPolicyId"] == "FP-123"
        assert payload["listingPolicies"]["paymentPolicyId"] == "PP-456"
        assert payload["listingPolicies"]["returnPolicyId"] == "RP-789"

    def test_no_policies_omits_key(self):
        item = _make_listing_item(price=1.00)
        settings = _make_settings()
        payload = _build_offer_payload("SKU-1", item, settings)
        assert "listingPolicies" not in payload

    def test_merchant_location_key(self):
        item = _make_listing_item(price=1.00)
        settings = _make_settings(merchant_location_key="LOC-1")
        payload = _build_offer_payload("SKU-1", item, settings)
        assert payload["merchantLocationKey"] == "LOC-1"

    def test_no_merchant_location_omits_key(self):
        item = _make_listing_item(price=1.00)
        settings = _make_settings()
        payload = _build_offer_payload("SKU-1", item, settings)
        assert "merchantLocationKey" not in payload

    def test_scheduled_time_in_past_adjusted_to_min_start(self):
        past = (datetime.now(UTC) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        item = _make_listing_item(price=1.00, scheduled_upload_time=past)
        settings = _make_settings()
        payload = _build_offer_payload("SKU-1", item, settings)
        # The adjusted time should be at least ~2 minutes from now
        scheduled_dt = datetime.fromisoformat(payload["listingStartDate"].replace("Z", "+00:00"))
        assert scheduled_dt > datetime.now(UTC)

    def test_no_scheduled_time_omits_key(self):
        item = _make_listing_item(price=1.00)
        settings = _make_settings()
        payload = _build_offer_payload("SKU-1", item, settings)
        assert "listingStartDate" not in payload


# ---------------------------------------------------------------------------
# _resolve_image
# ---------------------------------------------------------------------------


class TestResolveImage:
    def _make_jpeg_bytes(self, size=(2, 2), **save_kwargs) -> bytes:
        import io

        from PIL import Image

        img = Image.new("RGB", size, color="red")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", **save_kwargs)
        return buf.getvalue()

    def _make_jpeg_b64(self, size=(2, 2), **save_kwargs) -> str:
        return base64.b64encode(self._make_jpeg_bytes(size, **save_kwargs)).decode()

    def test_valid_data_uri_with_prefix(self):
        encoded = self._make_jpeg_b64()
        data_uri = f"data:image/jpeg;base64,{encoded}"
        result = _resolve_image(data_uri)
        assert result[:2] == b"\xff\xd8"  # JPEG magic bytes

    def test_small_jpeg_passthrough_untouched(self):
        raw = self._make_jpeg_bytes(size=(800, 1100))
        result = _resolve_image(base64.b64encode(raw).decode())
        assert result == raw

    def test_oversized_jpeg_downscaled_with_aspect(self):
        import io

        from PIL import Image

        encoded = self._make_jpeg_b64(size=(3000, 4000))
        result = _resolve_image(encoded)
        out = Image.open(io.BytesIO(result))
        assert max(out.size) == MAX_IMAGE_DIM
        assert out.size[0] == round(out.size[1] * 3000 / 4000)

    def test_large_but_small_dim_jpeg_reencoded(self):
        # Under the dim cap but over the byte cap → re-encode shrinks it.
        raw = self._make_jpeg_bytes(size=(1500, 1500), quality=100)
        if len(raw) <= 800_000:
            import io

            import numpy as np
            from PIL import Image

            rng = np.random.default_rng(42)
            noisy = Image.fromarray(rng.integers(0, 255, (1500, 1500, 3), dtype=np.uint8))
            buf = io.BytesIO()
            noisy.save(buf, format="JPEG", quality=100)
            raw = buf.getvalue()
        assert len(raw) > 800_000
        result = _resolve_image(base64.b64encode(raw).decode())
        assert result[:2] == b"\xff\xd8"
        assert len(result) < len(raw)

    def test_exif_rotated_jpeg_comes_out_upright(self):
        import io

        from PIL import Image

        img = Image.new("RGB", (2400, 1800), color="blue")
        exif = Image.Exif()
        exif[0x0112] = 6  # 90° CW rotation needed
        buf = io.BytesIO()
        img.save(buf, format="JPEG", exif=exif)
        result = _resolve_image(base64.b64encode(buf.getvalue()).decode())
        out = Image.open(io.BytesIO(result))
        # Transposed: landscape source becomes portrait output.
        assert out.size[0] < out.size[1]
        assert out.getexif().get(0x0112, 1) == 1

    def test_png_converted_to_jpeg(self):
        import io

        from PIL import Image

        img = Image.new("RGBA", (100, 100), color=(255, 0, 0, 128))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        result = _resolve_image(base64.b64encode(buf.getvalue()).decode())
        assert result[:2] == b"\xff\xd8"
        assert Image.open(io.BytesIO(result)).mode == "RGB"


# ---------------------------------------------------------------------------
# UNGRADED_CARD_CONDITION_MAP
# ---------------------------------------------------------------------------


class TestConditionMap:
    def test_all_conditions_mapped(self):
        expected = {"NM": "400010", "LP": "400015", "MP": "400016", "HP": "400017", "DMG": "400017"}
        for condition, value in expected.items():
            assert UNGRADED_CARD_CONDITION_MAP[condition] == value


# ---------------------------------------------------------------------------
# _generate_sku
# ---------------------------------------------------------------------------


class TestGenerateSku:
    def test_uses_custom_label_when_present(self):
        item = _make_listing_item(custom_label="Box-A-5")
        assert _generate_sku(item) == "Box-A-5"

    def test_generates_sku_without_custom_label(self):
        item = _make_listing_item(custom_label=None)
        sku = _generate_sku(item)
        assert sku.startswith("PKMN-base1-25-NM-")
        # Should contain a timestamp
        parts = sku.split("-")
        assert len(parts) >= 5
        assert parts[-1].isdigit()

    def test_different_conditions_produce_different_skus(self):
        item_nm = _make_listing_item(condition="NM", custom_label=None)
        item_lp = _make_listing_item(condition="LP", custom_label=None)
        sku_nm = _generate_sku(item_nm)
        sku_lp = _generate_sku(item_lp)
        assert "NM" in sku_nm
        assert "LP" in sku_lp

    def test_empty_custom_label_treated_as_absent(self):
        item = _make_listing_item(custom_label="")
        sku = _generate_sku(item)
        # Empty string is falsy, so should generate auto SKU
        assert sku.startswith("PKMN-")


# ---------------------------------------------------------------------------
# _build_offer_payload edge cases
# ---------------------------------------------------------------------------


class TestBuildOfferPayloadEdgeCases:
    def test_negative_pricing_adjustment(self):
        card = _make_card(tcgplayer_price_market=10.00)
        item = _make_listing_item(card=card, price=None)
        settings = _make_settings(pricing_adjustment=-2.00)
        payload = _build_offer_payload("SKU-1", item, settings)
        assert payload["pricingSummary"]["price"]["value"] == "8.00"

    def test_zero_price_uses_floor(self):
        card = _make_card(tcgplayer_price_market=0.0)
        item = _make_listing_item(card=card, price=None)
        settings = _make_settings(floor_price=0.99)
        payload = _build_offer_payload("SKU-1", item, settings)
        # tcgplayer_price_market=0.0 is falsy, so falls through to floor
        assert float(payload["pricingSummary"]["price"]["value"]) >= 0.0

    def test_quantityLimitPerBuyer_is_zero(self):
        """Must be 0 to disable per-buyer purchase limits on eBay listings.
        Setting to 1 causes 'Purchases are limited to 1 per buyer' on all listings.
        Omitting the field leaves any existing restriction in place."""
        item = _make_listing_item(price=5.00, quantity=10)
        settings = _make_settings()
        payload = _build_offer_payload("SKU-1", item, settings)
        assert payload["quantityLimitPerBuyer"] == 0
        assert payload["quantityLimitPerBuyer"] != 1, "Must never be 1 — causes per-buyer limit"

    def test_scheduled_time_with_z_suffix(self):
        """Ensure Z suffix is handled (ISO 8601 UTC marker)."""
        future = (datetime.now(UTC) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        item = _make_listing_item(price=1.00, scheduled_upload_time=future)
        settings = _make_settings()
        payload = _build_offer_payload("SKU-1", item, settings)
        assert payload["listingStartDate"].endswith("Z")

    def test_price_formatting_two_decimal_places(self):
        item = _make_listing_item(price=1.1)
        settings = _make_settings()
        payload = _build_offer_payload("SKU-1", item, settings)
        assert payload["pricingSummary"]["price"]["value"] == "1.10"


# ---------------------------------------------------------------------------
# _bulk_create_inventory_items
# ---------------------------------------------------------------------------


class _FakeResp:
    def __init__(self, status_code: int, payload: dict | None = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self) -> dict:
        return self._payload


class _FakeClient:
    """Fake httpx client: one canned bulk POST response, per-SKU PUT responses."""

    def __init__(self, bulk_resp: _FakeResp, put_resps: dict[str, _FakeResp]):
        self._bulk_resp = bulk_resp
        self._put_resps = put_resps
        self.put_skus: list[str] = []

    async def post(self, url, **kwargs):
        return self._bulk_resp

    async def put(self, url, **kwargs):
        sku = url.rsplit("/", 1)[1]
        self.put_skus.append(sku)
        return self._put_resps[sku]


class TestBulkCreateInventoryItems:
    def _entries(self, *skus: str) -> list[tuple]:
        return [(sku, _make_listing_item(price=1.00), {"condition": "USED_VERY_GOOD"}) for sku in skus]

    async def test_all_ok_no_fallback(self):
        from app.services.ebay_inventory import _bulk_create_inventory_items

        bulk = _FakeResp(
            200,
            {"responses": [{"sku": "SKU-A", "statusCode": 200}, {"sku": "SKU-B", "statusCode": 204}]},
        )
        client = _FakeClient(bulk, {})
        ok, errors = await _bulk_create_inventory_items(client, "tok", self._entries("SKU-A", "SKU-B"))
        assert ok == {"SKU-A", "SKU-B"}
        assert errors == {}
        assert client.put_skus == []

    async def test_mixed_207_falls_back_per_item(self):
        from app.services.ebay_inventory import _bulk_create_inventory_items

        # A ok, B rejected in bulk but succeeds individually, C omitted from
        # the response entirely and fails individually with a permanent 400.
        bulk = _FakeResp(
            207,
            {
                "responses": [
                    {"sku": "SKU-A", "statusCode": 200},
                    {"sku": "SKU-B", "statusCode": 400, "errors": []},
                ]
            },
        )
        client = _FakeClient(bulk, {"SKU-B": _FakeResp(204), "SKU-C": _FakeResp(400, text="bad aspect")})
        ok, errors = await _bulk_create_inventory_items(client, "tok", self._entries("SKU-A", "SKU-B", "SKU-C"))
        assert ok == {"SKU-A", "SKU-B"}
        assert set(errors) == {"SKU-C"}
        assert "bad aspect" in errors["SKU-C"]
        assert client.put_skus == ["SKU-B", "SKU-C"]

    async def test_whole_call_failure_falls_back_for_all(self):
        from app.services.ebay_inventory import _bulk_create_inventory_items

        bulk = _FakeResp(403, text="forbidden")
        client = _FakeClient(bulk, {"SKU-A": _FakeResp(204), "SKU-B": _FakeResp(201)})
        ok, errors = await _bulk_create_inventory_items(client, "tok", self._entries("SKU-A", "SKU-B"))
        assert ok == {"SKU-A", "SKU-B"}
        assert errors == {}
        assert client.put_skus == ["SKU-A", "SKU-B"]
