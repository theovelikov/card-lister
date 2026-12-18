"""Tests for creating a NEW eBay listing out of selected inventory rows.

Covers the safety-critical create flow (`POST /locations/create-listing`), the
`bulk_publish` opt-out flags it relies on, and the card-resolution service.

Row-state transitions run against a real temp inventory DB (``inventory_db_path``
fixture); the eBay/network boundary (`bulk_publish`, ``end_listing``,
``revise_listing``) and card resolution are mocked so no network or catalog DB
is required.
"""

import contextlib
import sqlite3
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.inventory_db import add_location, get_location_by_id, get_locations_for_item
from app.routers.inventory.locations import CreateListingRequest, create_listing_from_locations
from app.services.ebay_inventory import bulk_publish
from app.services.inventory_card_resolution import resolve_card_for_row
from tests.conftest import _make_card, _make_listing_item, _make_settings

# ---------------------------------------------------------------------------
# Card resolution
# ---------------------------------------------------------------------------


@pytest.fixture
def cards_conn_factory(tmp_path):
    """A temp cards.db plus (add, connect) helpers. ``connect`` is what the
    resolution service is monkeypatched to use."""
    db_path = tmp_path / "cards.db"
    setup = sqlite3.connect(str(db_path))
    setup.execute(
        """CREATE TABLE cards (
            id TEXT PRIMARY KEY, name TEXT, number TEXT, set_id TEXT, set_name TEXT,
            language TEXT DEFAULT 'en', tcgplayer_url TEXT, tcgplayer_price_market REAL,
            image_url_large TEXT
        )"""
    )
    setup.commit()
    setup.close()

    def _add(**c):
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "INSERT INTO cards (id, name, number, set_id, set_name, language, "
            "tcgplayer_url, tcgplayer_price_market, image_url_large) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                c["id"],
                c.get("name", "Pikachu"),
                c["number"],
                c.get("set_id", "base1"),
                c["set_name"],
                c.get("language", "en"),
                c.get("tcgplayer_url"),
                c.get("tcgplayer_price_market"),
                c.get("image_url_large"),
            ),
        )
        conn.commit()
        conn.close()

    def _connect():
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        return conn

    return _add, _connect


def _resolution_patches(connect, scan_card_id):
    return (
        patch("app.services.inventory_card_resolution.get_card_connection", connect),
        patch("app.services.scan_preview_index.get_listing_card_id", return_value=scan_card_id),
    )


def test_resolve_scan_id_hit(cards_conn_factory):
    """The scan's chosen card id wins; number "6/96" validates against card "6"."""
    add, connect = cards_conn_factory
    add(id="base1-6", number="6", set_name="Base Set")
    # Deliberately wrong set on the row: the scan id path ignores it.
    row = {"card_number": "6/96", "storage_location": "Box-1", "set_name": "Wrong Set", "language": "en"}

    with contextlib.ExitStack() as stack:
        for p in _resolution_patches(connect, "base1-6"):
            stack.enter_context(p)
        card, source = resolve_card_for_row(row)

    assert source == "scan"
    assert card.id == "base1-6"


def test_resolve_scan_number_mismatch_falls_through(cards_conn_factory):
    """A scan id whose number disagrees with the row is rejected; identity wins."""
    add, connect = cards_conn_factory
    add(id="scan-hit", number="99", set_name="Base Set")  # scan points here (number 99)
    add(id="ident-hit", number="6", set_name="Base Set")  # row number 6 lives here
    row = {"card_number": "6/96", "storage_location": "Box-1", "set_name": "Base Set", "language": "en"}

    with contextlib.ExitStack() as stack:
        for p in _resolution_patches(connect, "scan-hit"):
            stack.enter_context(p)
        card, source = resolve_card_for_row(row)

    assert source == "identity"
    assert card.id == "ident-hit"


def test_resolve_language_strict(cards_conn_factory):
    """JA and EN printings share number+set; the row's language decides."""
    add, connect = cards_conn_factory
    add(id="en-1", number="10", set_name="Shared", language="en")
    add(id="ja-1", number="10", set_name="Shared", language="ja")

    with contextlib.ExitStack() as stack:
        for p in _resolution_patches(connect, None):
            stack.enter_context(p)
        ja_card, _ = resolve_card_for_row(
            {"card_number": "10", "storage_location": None, "set_name": "Shared", "language": "ja"}
        )
        en_card, _ = resolve_card_for_row(
            {"card_number": "10", "storage_location": None, "set_name": "Shared", "language": "en"}
        )
        none_card, none_src = resolve_card_for_row(
            {"card_number": "10", "storage_location": None, "set_name": "Shared", "language": "de"}
        )

    assert ja_card.id == "ja-1"
    assert en_card.id == "en-1"
    assert none_card is None and none_src == "none"


def test_resolve_store_exclusive_demoted(cards_conn_factory):
    """A store-exclusive twin is demoted below the normal variant even when cheaper."""
    add, connect = cards_conn_factory
    add(
        id="normal",
        number="20",
        set_name="Twins",
        tcgplayer_url="https://tcgplayer.com/product/1/teal-mask-cosmos-holo",
        tcgplayer_price_market=50.0,
    )
    add(
        id="excl",
        number="20",
        set_name="Twins",
        tcgplayer_url="https://tcgplayer.com/product/2/teal-mask-cosmos-holo-gamestop-exclusive",
        tcgplayer_price_market=5.0,
    )

    with contextlib.ExitStack() as stack:
        for p in _resolution_patches(connect, None):
            stack.enter_context(p)
        card, source = resolve_card_for_row(
            {"card_number": "20", "storage_location": None, "set_name": "Twins", "language": "en"}
        )

    assert source == "identity"
    assert card.id == "normal"  # exclusive demoted despite being the cheaper row


# ---------------------------------------------------------------------------
# bulk_publish opt-out flags
# ---------------------------------------------------------------------------


def _publish_internal_patches(new_id="NEW-1"):
    """Mock every network/DB boundary the new-listing publish path touches."""

    async def fake_inv(client, token, entries):
        return ({sku for sku, _item, _payload in entries}, {})

    async def fake_offers(client, token, prepared, export_settings, errors=None):
        return {sku: f"off-{sku}" for sku, _item in prepared}

    async def fake_pub(client, token, offer_map, errors=None):
        return {sku: new_id for sku in offer_map}

    async def fake_upload(item, client=None, token=None):
        return item

    return [
        patch("app.services.ebay_inventory.get_user_token", AsyncMock(return_value="tok")),
        patch("app.services.ebay_inventory.build_existing_titles_from_cache", return_value={}),
        patch("app.services.ebay_inventory.upload_item_images", AsyncMock(side_effect=fake_upload)),
        patch("app.services.ebay_inventory._bulk_create_inventory_items", AsyncMock(side_effect=fake_inv)),
        patch("app.services.ebay_inventory._bulk_create_offers", AsyncMock(side_effect=fake_offers)),
        patch("app.services.ebay_inventory._bulk_publish_offers", AsyncMock(side_effect=fake_pub)),
        patch("app.services.ebay_inventory_cache.inject_published_items", MagicMock()),
    ]


async def test_dedupe_existing_false_never_checks_existing(inventory_db_path):
    """dedupe_existing=False skips the _try_update_existing revise-the-source loop."""
    item = _make_listing_item(custom_label="Box-9")
    try_update = AsyncMock(return_value=None)

    with contextlib.ExitStack() as stack:
        for p in _publish_internal_patches("NEW-1"):
            stack.enter_context(p)
        stack.enter_context(patch("app.services.ebay_inventory._try_update_existing", try_update))
        result = await bulk_publish([item], _make_settings(), dedupe_existing=False)

    try_update.assert_not_awaited()
    assert result["published"] == 1
    published = result["results"][0]
    assert published["listing_id"] == "NEW-1"
    assert published["title"]  # published dicts now carry the final title


async def test_record_inventory_false_never_adds_location(inventory_db_path):
    """record_inventory=False leaves the local inventory untouched."""
    item = _make_listing_item(custom_label="Box-9")
    add_loc = MagicMock()

    with contextlib.ExitStack() as stack:
        for p in _publish_internal_patches("NEW-2"):
            stack.enter_context(p)
        stack.enter_context(patch("app.db.inventory_db.add_location", add_loc))
        result = await bulk_publish([item], _make_settings(), dedupe_existing=False, record_inventory=False)

    add_loc.assert_not_called()
    assert get_locations_for_item("NEW-2") == []
    assert result["published"] == 1


# ---------------------------------------------------------------------------
# create-listing endpoint
# ---------------------------------------------------------------------------


def _add_source_rows(item_id, storages, **kw):
    return [
        add_location(
            ebay_item_id=item_id,
            storage_location=s,
            card_name=kw.get("card_name", "Regigigas"),
            set_name=kw.get("set_name", "Crimson Invasion"),
            card_number=kw.get("card_number", "84/111"),
            condition=kw.get("condition", "LP"),
            finish=kw.get("finish", "Reverse Holo"),
            language=kw.get("language", "en"),
        )
        for s in storages
    ]


def _create_patches(*, card, publish, end=None, revise=None):
    return [
        patch("app.services.inventory_card_resolution.resolve_card_for_row", return_value=(card, "identity")),
        patch("app.services.ebay_inventory.bulk_publish", publish),
        patch("app.services.channel_move._scan_images_for_slot", return_value=[]),
        patch("app.routers.inventory.locations.end_listing", end or AsyncMock(return_value={"status": "ended"})),
        patch(
            "app.routers.inventory.locations.revise_listing", revise or AsyncMock(return_value={"status": "revised"})
        ),
    ]


def _published(new_id="NEW-1", title="MOCK TITLE"):
    async def publish(items, settings, language="en", *, dedupe_existing=True, record_inventory=True):
        return {"published": 1, "results": [{"status": "published", "listing_id": new_id, "title": title}]}

    return publish


async def test_rows_detached_and_flags_before_publish(inventory_db_path):
    """Rows are marked ended before publish; bulk_publish is called with both flags off."""
    ids = _add_source_rows("SRC-1", ["Box-1", "Box-2", "Box-3"])
    card = _make_card(image_url_large="http://img/large.png")

    seen = {}

    async def publish(items, settings, language="en", *, dedupe_existing=True, record_inventory=True):
        seen["dedupe_existing"] = dedupe_existing
        seen["record_inventory"] = record_inventory
        seen["statuses"] = {i: get_location_by_id(i)["status"] for i in ids}
        seen["item"] = items[0]
        return {"published": 1, "results": [{"status": "published", "listing_id": "NEW-1", "title": "T"}]}

    with contextlib.ExitStack() as stack:
        for p in _create_patches(card=card, publish=publish):
            stack.enter_context(p)
        result = await create_listing_from_locations(
            CreateListingRequest(location_ids=[ids[0]], finish="Holo", condition="NM", price=42.0)
        )

    assert seen["statuses"][ids[0]] == "ended"  # detached before publish
    assert seen["statuses"][ids[1]] == "available"  # sibling untouched
    assert seen["dedupe_existing"] is False
    assert seen["record_inventory"] is False
    assert seen["item"].quantity == 1
    assert seen["item"].price == 42.0
    assert seen["item"].custom_label == "Box-1"
    assert "http://img/large.png" in seen["item"].image_urls
    assert result["status"] == "ok"
    assert result["new_item_id"] == "NEW-1"


async def test_attach_updates_item_id_status_and_denorm(inventory_db_path):
    """On success the rows repoint to the new listing and adopt its condition/finish/title."""
    ids = _add_source_rows("SRC-1", ["Box-1", "Box-2"], finish="Reverse Holo", condition="LP")
    card = _make_card(image_url_large="http://img/large.png")

    with contextlib.ExitStack() as stack:
        for p in _create_patches(card=card, publish=_published("NEW-9", "MOCK TITLE")):
            stack.enter_context(p)
        result = await create_listing_from_locations(
            CreateListingRequest(location_ids=[ids[0]], finish="Holo", condition="NM", price=10.0)
        )

    row = get_location_by_id(ids[0])
    assert row["ebay_item_id"] == "NEW-9"
    assert row["status"] == "available"
    assert row["finish"] == "Holo"
    assert row["condition"] == "NM"
    assert row["title"] == "MOCK TITLE"
    assert result["title"] == "MOCK TITLE"
    # The untouched sibling still points at the source.
    assert get_location_by_id(ids[1])["ebay_item_id"] == "SRC-1"


async def test_source_revised_when_copies_remain(inventory_db_path):
    """A source with copies left is revised down, not ended."""
    ids = _add_source_rows("SRC-1", ["Box-1", "Box-2", "Box-3"])
    card = _make_card(image_url_large="http://img/large.png")
    revise = AsyncMock(return_value={"status": "revised"})
    end = AsyncMock(return_value={"status": "ended"})

    with contextlib.ExitStack() as stack:
        for p in _create_patches(card=card, publish=_published(), end=end, revise=revise):
            stack.enter_context(p)
        result = await create_listing_from_locations(
            CreateListingRequest(location_ids=[ids[0]], finish="Holo", condition="NM", price=5.0)
        )

    revise.assert_awaited_once()
    assert revise.await_args.kwargs["quantity"] == 2
    end.assert_not_awaited()
    assert result["source_updates"][0] == {"item_id": "SRC-1", "new_quantity": 2, "ebay": "revised"}


async def test_source_ended_when_last_copy_taken(inventory_db_path):
    """Taking the only copy ends the source listing."""
    ids = _add_source_rows("SRC-1", ["Box-1"])
    card = _make_card(image_url_large="http://img/large.png")
    revise = AsyncMock(return_value={"status": "revised"})
    end = AsyncMock(return_value={"status": "ended"})

    with contextlib.ExitStack() as stack:
        for p in _create_patches(card=card, publish=_published(), end=end, revise=revise):
            stack.enter_context(p)
        result = await create_listing_from_locations(
            CreateListingRequest(location_ids=[ids[0]], finish="Holo", condition="NM", price=5.0)
        )

    end.assert_awaited_once_with("SRC-1")
    revise.assert_not_awaited()
    assert result["source_updates"][0]["ebay"] == "ended"


async def test_rollback_to_available_on_publish_failure(inventory_db_path):
    """A publish exception rolls the ended rows back to available under the source."""
    ids = _add_source_rows("SRC-1", ["Box-1", "Box-2"])
    card = _make_card(image_url_large="http://img/large.png")

    async def publish(*args, **kwargs):
        raise RuntimeError("eBay unreachable")

    with contextlib.ExitStack() as stack:
        for p in _create_patches(card=card, publish=publish):
            stack.enter_context(p)
        with pytest.raises(HTTPException) as exc:
            await create_listing_from_locations(
                CreateListingRequest(location_ids=[ids[0]], finish="Holo", condition="NM", price=5.0)
            )

    assert exc.value.status_code == 502
    row = get_location_by_id(ids[0])
    assert row["status"] == "available"
    assert row["ebay_item_id"] == "SRC-1"


async def test_rollback_when_new_id_is_a_source(inventory_db_path):
    """If the 'new' listing id equals a source id, roll back — nothing was created."""
    ids = _add_source_rows("SRC-1", ["Box-1", "Box-2"])
    card = _make_card(image_url_large="http://img/large.png")

    with contextlib.ExitStack() as stack:
        for p in _create_patches(card=card, publish=_published(new_id="SRC-1")):
            stack.enter_context(p)
        with pytest.raises(HTTPException) as exc:
            await create_listing_from_locations(
                CreateListingRequest(location_ids=[ids[0]], finish="Holo", condition="NM", price=5.0)
            )

    assert exc.value.status_code == 502
    row = get_location_by_id(ids[0])
    assert row["status"] == "available"
    assert row["ebay_item_id"] == "SRC-1"


async def test_mixed_identity_rejected_400(inventory_db_path):
    """Selecting two different cards is a 400 and mutates nothing."""
    id1 = add_location(
        ebay_item_id="SRC-1",
        storage_location="Box-1",
        card_name="Regigigas",
        set_name="Crimson Invasion",
        card_number="84/111",
        language="en",
    )
    id2 = add_location(
        ebay_item_id="SRC-1",
        storage_location="Box-2",
        card_name="Charizard",
        set_name="Base Set",
        card_number="4/102",
        language="en",
    )
    card = _make_card(image_url_large="http://img/large.png")
    publish = AsyncMock()

    with contextlib.ExitStack() as stack:
        for p in _create_patches(card=card, publish=publish):
            stack.enter_context(p)
        with pytest.raises(HTTPException) as exc:
            await create_listing_from_locations(
                CreateListingRequest(location_ids=[id1, id2], finish="Holo", condition="NM", price=5.0)
            )

    assert exc.value.status_code == 400
    publish.assert_not_awaited()
    assert get_location_by_id(id1)["status"] == "available"
    assert get_location_by_id(id2)["status"] == "available"
