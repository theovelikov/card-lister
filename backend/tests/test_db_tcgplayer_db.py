"""Tests for app.db.tcgplayer_db — TCGPlayer inventory tracking.

Covers add_location, location_exists, update_location_by_storage,
upsert_export, and the re-export-after-set-change scenario.
"""

from unittest.mock import patch

from app.db.tcgplayer_db import (
    _natural_sort_key,
    add_export_item,
    add_location,
    add_pullsheet_upload,
    claim_pull_sheet_print,
    complete_fulfillment_run,
    complete_shipping_run,
    count_by_status,
    create_fulfillment_run,
    create_shipping_run,
    find_pullsheet_uploads_by_order_ids,
    get_available_location,
    get_available_locations,
    get_export_items,
    get_exports,
    get_fulfillment_run,
    get_inventory_by_sku,
    get_latest_fulfillment_run,
    get_locations_for_sku,
    get_shipping_run,
    get_tcgplayer_orders,
    location_exists,
    mark_sold,
    record_fulfillment_run_import,
    release_pull_sheet_print,
    total_count,
    update_location_by_storage,
    upsert_export,
    upsert_pullsheet_orders,
)


def test_find_pullsheet_uploads_by_order_ids_guards_duplicate_orders(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        upload_id = add_pullsheet_upload("pull.csv", 2, 1, 0, ["ORDER-1"], '{"items": []}')

        matches = find_pullsheet_uploads_by_order_ids(["ORDER-1", "ORDER-2"])

        assert len(matches) == 1
        assert matches[0]["id"] == upload_id
        assert matches[0]["overlap"] == ["ORDER-1"]


def test_pullsheet_order_ledger_and_shipping_run(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        upload_id = add_pullsheet_upload("pull.csv", 3, 2, 0, ["ORDER-1", "ORDER-2"])
        upsert_pullsheet_orders(upload_id, {"ORDER-1": 2, "ORDER-2": 1})
        row_id = add_location("SKU-100", "tcg1-1-1")
        mark_sold(row_id, "ORDER-1")

        orders = get_tcgplayer_orders("pulled")
        assert [(order["order_id"], order["card_count"]) for order in orders] == [
            ("ORDER-1", 2),
            ("ORDER-2", 1),
        ]

        run_id = create_shipping_run(["ORDER-1"])
        assert get_shipping_run(run_id)["order_ids"] == ["ORDER-1"]
        assert complete_shipping_run(run_id) == 1
        assert get_shipping_run(run_id)["status"] == "done"
        by_id = {order["order_id"]: order for order in get_tcgplayer_orders()}
        assert by_id["ORDER-1"]["status"] == "shipped"
        assert by_id["ORDER-2"]["status"] == "pulled"
        assert get_shipping_run(run_id)["unconfirmed"] == []


def test_complete_shipping_run_leaves_unconfirmed_orders_awaiting_shipment(tcgplayer_db_path):
    """An order the extension never found is never shipped on a guess.

    Absence from the portal page is not proof of shipment — the row may just not
    have rendered — so these stay 'pulled' for the operator to resolve.
    """
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        upload_id = add_pullsheet_upload("pull.csv", 3, 2, 0, ["ORDER-1", "ORDER-2"])
        upsert_pullsheet_orders(upload_id, {"ORDER-1": 2, "ORDER-2": 1})
        row_id = add_location("SKU-100", "tcg1-1-1")
        mark_sold(row_id, "ORDER-2")

        run_id = create_shipping_run(["ORDER-1", "ORDER-2"])
        # ORDER-2 never appeared on the page; UNKNOWN isn't in the run at all and
        # must not be recorded against it.
        complete_shipping_run(run_id, unconfirmed=["ORDER-2", "UNKNOWN"])

        run = get_shipping_run(run_id)
        assert run["status"] == "done"
        assert run["unconfirmed"] == ["ORDER-2"]
        statuses = {order["order_id"]: order["status"] for order in get_tcgplayer_orders()}
        assert statuses == {"ORDER-1": "shipped", "ORDER-2": "pulled"}
        # The sold inventory behind the unconfirmed order must not flip either.
        assert count_by_status() == {"sold": 1}


def test_pull_sheet_print_claimed_once_and_survives_reconcile(tcgplayer_db_path):
    """The pull-sheet print is claimable exactly once, and a completed run stays
    reconcilable via get_latest_fulfillment_run after the arming tab is gone."""
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        run_id = create_fulfillment_run()
        record_fulfillment_run_import(run_id, 1, 2, '{"items": [], "orders_processed": 1}')
        complete_fulfillment_run(run_id, slips_printed=True)

        # A done run of any status is reconcilable on mount (active-only lookups
        # would miss it, which is the whole bug we're guarding against).
        latest = get_latest_fulfillment_run()
        assert latest is not None
        assert latest["run_id"] == run_id
        assert latest["status"] == "done"
        assert latest["pull_sheet_printed"] == 0
        assert latest["result_json"]  # the sheet is still renderable from here

        # First claimant prints; every later caller (other tab, later poll) is denied.
        assert claim_pull_sheet_print(run_id) is True
        assert claim_pull_sheet_print(run_id) is False
        assert get_fulfillment_run(run_id)["pull_sheet_printed"] == 1

        # A failed print releases the claim so a retry can pick it back up.
        assert release_pull_sheet_print(run_id) is True
        assert claim_pull_sheet_print(run_id) is True


# ---------------------------------------------------------------------------
# add_location
# ---------------------------------------------------------------------------


def test_add_location_returns_row_id(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        row_id = add_location(
            tcgplayer_sku_id="SKU-100",
            storage_location="tcg1-5-1",
            card_name="Pikachu",
            set_name="Base Set",
            card_number="25",
            condition="NM",
            finish="Normal",
        )
    assert isinstance(row_id, int)
    assert row_id > 0


def test_add_location_different_storage_creates_separate_rows(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        id1 = add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-1")
        id2 = add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-2")
    assert id1 != id2


# ---------------------------------------------------------------------------
# location_exists
# ---------------------------------------------------------------------------


def test_location_exists_true(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-1")
        assert location_exists("SKU-100", "tcg1-5-1") is True


def test_location_exists_false_wrong_sku(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-1")
        assert location_exists("SKU-999", "tcg1-5-1") is False


def test_location_exists_false_no_rows(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        assert location_exists("SKU-100", "tcg1-5-1") is False


# ---------------------------------------------------------------------------
# update_location_by_storage
# ---------------------------------------------------------------------------


def test_update_location_by_storage_updates_existing(tcgplayer_db_path):
    """Updating a storage location with a new SKU replaces all metadata."""
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        original_id = add_location(
            tcgplayer_sku_id="SKU-OLD",
            storage_location="tcg1-5-82",
            card_name="Boss's Orders",
            set_name="Battle Academy 2024",
            card_number="172",
            condition="NM",
            finish="Normal",
        )

        updated_id = update_location_by_storage(
            storage_location="tcg1-5-82",
            tcgplayer_sku_id="SKU-NEW",
            card_name="Boss's Orders",
            set_name="Paldea Evolved",
            card_number="172",
            condition="NM",
            finish="Normal",
        )

        assert updated_id == original_id

        # Verify the row was updated, not duplicated
        assert total_count() == 1
        locs = get_locations_for_sku("SKU-NEW")
        assert len(locs) == 1
        assert locs[0]["set_name"] == "Paldea Evolved"
        assert locs[0]["storage_location"] == "tcg1-5-82"

        # Old SKU should have no locations
        assert get_locations_for_sku("SKU-OLD") == []


def test_update_location_by_storage_returns_none_when_missing(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        result = update_location_by_storage(
            storage_location="nonexistent-1",
            tcgplayer_sku_id="SKU-100",
            card_name="Pikachu",
            set_name="Base Set",
        )
    assert result is None


def test_update_location_preserves_status(tcgplayer_db_path):
    """Updating metadata should not reset the sold/available status."""
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        row_id = add_location(
            tcgplayer_sku_id="SKU-OLD",
            storage_location="tcg1-5-10",
            card_name="Charizard",
            set_name="Base Set",
        )
        mark_sold(row_id, order_id="ORDER-1")

        updated_id = update_location_by_storage(
            storage_location="tcg1-5-10",
            tcgplayer_sku_id="SKU-NEW",
            card_name="Charizard",
            set_name="Evolutions",
        )

        assert updated_id == row_id
        locs = get_locations_for_sku("SKU-NEW")
        assert len(locs) == 1
        assert locs[0]["status"] == "sold"
        assert locs[0]["order_id"] == "ORDER-1"


# ---------------------------------------------------------------------------
# Re-export after set change (integration scenario)
# ---------------------------------------------------------------------------


def test_reexport_after_set_change(tcgplayer_db_path):
    """Simulates: export card → change set → re-export. Old row updated, no duplicates."""
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        # Initial export
        add_location(
            tcgplayer_sku_id="8012534",
            storage_location="tcg1-5-82",
            card_name="Boss's Orders",
            set_name="Battle Academy 2024",
            card_number="172",
            condition="NM",
            finish="Normal",
        )
        assert total_count() == 1

        # Re-export: user changed set from "Battle Academy 2024" → "Paldea Evolved"
        new_sku = "9999999"
        # location_exists returns False (different SKU)
        assert location_exists(new_sku, "tcg1-5-82") is False

        # update_location_by_storage finds the existing row at this storage
        updated_id = update_location_by_storage(
            storage_location="tcg1-5-82",
            tcgplayer_sku_id=new_sku,
            card_name="Boss's Orders",
            set_name="Paldea Evolved",
            card_number="172",
            condition="NM",
            finish="Normal",
        )
        assert updated_id is not None

        # Still only one row, now with updated metadata
        assert total_count() == 1
        inventory = get_inventory_by_sku()
        assert len(inventory) == 1
        assert inventory[0]["tcgplayer_sku_id"] == new_sku
        assert inventory[0]["set_name"] == "Paldea Evolved"


def test_reexport_same_sku_updates_metadata(tcgplayer_db_path):
    """Re-exporting with the same SKU but updated metadata refreshes the row."""
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        add_location(
            tcgplayer_sku_id="SKU-100",
            storage_location="tcg1-5-1",
            card_name="Pikachu",
            set_name="Base Set",
        )

        # Same SKU, same storage, but set_name changed
        updated_id = update_location_by_storage(
            storage_location="tcg1-5-1",
            tcgplayer_sku_id="SKU-100",
            card_name="Pikachu",
            set_name="Evolutions",
        )
        assert updated_id is not None
        assert total_count() == 1

        locs = get_locations_for_sku("SKU-100")
        assert locs[0]["set_name"] == "Evolutions"


# ---------------------------------------------------------------------------
# get_locations_for_sku
# ---------------------------------------------------------------------------


def test_get_locations_for_sku(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-1")
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-2")
        add_location(tcgplayer_sku_id="SKU-200", storage_location="tcg1-5-3")
        locs = get_locations_for_sku("SKU-100")
    assert len(locs) == 2
    assert {l["storage_location"] for l in locs} == {"tcg1-5-1", "tcg1-5-2"}


# ---------------------------------------------------------------------------
# get_available_location / get_available_locations (FIFO)
# ---------------------------------------------------------------------------


def test_get_available_location_fifo(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-1")
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-2")
        loc = get_available_location("SKU-100")
    assert loc is not None
    assert loc["storage_location"] == "tcg1-5-1"


def test_get_available_locations_respects_limit(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        for i in range(5):
            add_location(tcgplayer_sku_id="SKU-100", storage_location=f"tcg1-5-{i}")
        locs = get_available_locations("SKU-100", limit=3)
    assert len(locs) == 3


def test_get_available_location_excludes_sold(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        id1 = add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-1")
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-2")
        mark_sold(id1, order_id="ORDER-1")
        loc = get_available_location("SKU-100")
    assert loc is not None
    assert loc["storage_location"] == "tcg1-5-2"


def test_natural_sort_key_segments():
    assert _natural_sort_key("tcg1-7-77") == ["tcg", 1, "-", 7, "-", 77, ""]


def test_natural_sort_key_ordering():
    locations = ["tcg1-27-15", "tcg1-7-77", "tcg1-3-1", "tcg2-1-1"]
    assert sorted(locations, key=_natural_sort_key) == [
        "tcg1-3-1",
        "tcg1-7-77",
        "tcg1-27-15",
        "tcg2-1-1",
    ]


def test_natural_sort_key_same_section_different_slots():
    locations = ["tcg1-7-152", "tcg1-7-77", "tcg1-7-78", "tcg1-7-3"]
    assert sorted(locations, key=_natural_sort_key) == [
        "tcg1-7-3",
        "tcg1-7-77",
        "tcg1-7-78",
        "tcg1-7-152",
    ]


def test_get_available_locations_ordered_by_storage_location(tcgplayer_db_path):
    """Cards inserted out of order should still be returned sorted by
    storage_location so the pull sheet follows physical box order.

    Simulates the real Dawn inventory layout: cards in boxes 3, 6, 7, 12, 13,
    18, 19 — inserted in arbitrary DB order but should come back as
    tcg1-3-60, tcg1-3-61, tcg1-6-172, tcg1-7-152, tcg1-12-12, ...
    """
    dawn_sku = "8973177"
    locations = [
        "tcg1-12-12",
        "tcg1-7-152",
        "tcg1-3-60",
        "tcg1-19-122",
        "tcg1-6-172",
        "tcg1-3-61",
        "tcg1-13-141",
        "tcg1-12-89",
    ]
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        for loc in locations:
            add_location(
                tcgplayer_sku_id=dawn_sku,
                storage_location=loc,
                card_name="Dawn",
                set_name="Phantasmal Flames",
                condition="NM",
                finish="Normal",
            )
        result = get_available_locations(dawn_sku, limit=8)

    result_locs = [r["storage_location"] for r in result]
    assert result_locs == [
        "tcg1-3-60",
        "tcg1-3-61",
        "tcg1-6-172",
        "tcg1-7-152",
        "tcg1-12-12",
        "tcg1-12-89",
        "tcg1-13-141",
        "tcg1-19-122",
    ]


def test_get_available_locations_sequential_pull_across_boxes(tcgplayer_db_path):
    """Requesting a subset of cards should grab the lowest storage locations
    first, so the picker walks boxes in order (3 → 6 → 7) not random."""
    sku = "8973177"
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        for loc in ["tcg1-7-77", "tcg1-3-60", "tcg1-12-12", "tcg1-3-61", "tcg1-6-172", "tcg1-7-78"]:
            add_location(tcgplayer_sku_id=sku, storage_location=loc, card_name="Dawn", condition="NM", finish="Normal")
        result = get_available_locations(sku, limit=3)

    result_locs = [r["storage_location"] for r in result]
    assert result_locs == ["tcg1-3-60", "tcg1-3-61", "tcg1-6-172"]


def test_get_available_locations_skips_sold_keeps_order(tcgplayer_db_path):
    """Sold cards should be skipped but remaining cards stay in location order."""
    sku = "8973177"
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        id1 = add_location(
            tcgplayer_sku_id=sku, storage_location="tcg1-3-60", card_name="Dawn", condition="NM", finish="Normal"
        )
        add_location(
            tcgplayer_sku_id=sku, storage_location="tcg1-3-61", card_name="Dawn", condition="NM", finish="Normal"
        )
        add_location(
            tcgplayer_sku_id=sku, storage_location="tcg1-6-172", card_name="Dawn", condition="NM", finish="Normal"
        )
        add_location(
            tcgplayer_sku_id=sku, storage_location="tcg1-7-77", card_name="Dawn", condition="NM", finish="Normal"
        )
        mark_sold(id1, order_id="OLD-ORDER")

        result = get_available_locations(sku, limit=3)

    result_locs = [r["storage_location"] for r in result]
    assert result_locs == ["tcg1-3-61", "tcg1-6-172", "tcg1-7-77"]


# ---------------------------------------------------------------------------
# mark_sold
# ---------------------------------------------------------------------------


def test_mark_sold(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        row_id = add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-1")
        mark_sold(row_id, order_id="ORDER-42")
        locs = get_locations_for_sku("SKU-100")
    assert locs[0]["status"] == "sold"
    assert locs[0]["order_id"] == "ORDER-42"
    assert locs[0]["sold_at"] is not None


# ---------------------------------------------------------------------------
# count_by_status / total_count
# ---------------------------------------------------------------------------


def test_count_by_status(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        id1 = add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-1")
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-2")
        mark_sold(id1)
        counts = count_by_status()
    assert counts["available"] == 1
    assert counts["sold"] == 1


def test_total_count(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        assert total_count() == 0
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-1")
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-2")
        assert total_count() == 2


# ---------------------------------------------------------------------------
# get_inventory_by_sku (reporting)
# ---------------------------------------------------------------------------


def test_get_inventory_by_sku_groups_correctly(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        add_location(tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-1", card_name="Pikachu", set_name="Base Set")
        id2 = add_location(
            tcgplayer_sku_id="SKU-100", storage_location="tcg1-5-2", card_name="Pikachu", set_name="Base Set"
        )
        add_location(
            tcgplayer_sku_id="SKU-200", storage_location="tcg1-5-3", card_name="Charizard", set_name="Base Set"
        )
        mark_sold(id2)
        inventory = get_inventory_by_sku()

    assert len(inventory) == 2
    sku_map = {g["tcgplayer_sku_id"]: g for g in inventory}
    assert sku_map["SKU-100"]["available_count"] == 1
    assert sku_map["SKU-100"]["sold_count"] == 1
    assert len(sku_map["SKU-100"]["locations"]) == 2
    assert sku_map["SKU-200"]["available_count"] == 1


def test_get_inventory_by_sku_filters_multiple_prefixes(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        add_location(tcgplayer_sku_id="SKU-A", storage_location="tcg1-5-1", card_name="A", set_name="Base Set")
        add_location(tcgplayer_sku_id="SKU-B", storage_location="tcg6-10-1", card_name="B", set_name="Base Set")
        add_location(tcgplayer_sku_id="SKU-C", storage_location="tcg11-15-1", card_name="C", set_name="Base Set")

        both = get_inventory_by_sku(location_prefixes=["tcg1-5", "tcg6-10"])
        one = get_inventory_by_sku(location_prefixes=["tcg11-15"])
        empty = get_inventory_by_sku(location_prefixes=[])

    assert {g["tcgplayer_sku_id"] for g in both} == {"SKU-A", "SKU-B"}
    assert {g["tcgplayer_sku_id"] for g in one} == {"SKU-C"}
    # Empty list behaves like no filter — returns everything.
    assert {g["tcgplayer_sku_id"] for g in empty} == {"SKU-A", "SKU-B", "SKU-C"}


# ---------------------------------------------------------------------------
# Export log: upsert_export / add_export_item / get_exports / get_export_items
# ---------------------------------------------------------------------------


def test_upsert_export_creates_new(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        export_id = upsert_export("session-1", card_count=5, language="en")
    assert isinstance(export_id, int)
    assert export_id > 0


def test_upsert_export_replaces_on_same_session(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        id1 = upsert_export("session-1", card_count=5)
        add_export_item(id1, tcgplayer_sku_id="SKU-100", card_name="Pikachu")

        # Re-export same session — should reuse export id and clear old items
        id2 = upsert_export("session-1", card_count=10)
        assert id2 == id1

        items = get_export_items(id2)
        assert len(items) == 0  # old items deleted

        exports = get_exports()
        assert len(exports) == 1
        assert exports[0]["card_count"] == 10


def test_upsert_export_different_sessions(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        id1 = upsert_export("session-1", card_count=5)
        id2 = upsert_export("session-2", card_count=3)
    assert id1 != id2


def test_add_and_get_export_items(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        export_id = upsert_export("session-1", card_count=2)
        add_export_item(
            export_id,
            tcgplayer_sku_id="SKU-100",
            card_name="Pikachu",
            set_name="Base Set",
            storage_location="tcg1-5-1",
            price=2.50,
        )
        add_export_item(
            export_id,
            tcgplayer_sku_id="SKU-200",
            card_name="Charizard",
            set_name="Base Set",
            storage_location="tcg1-5-2",
            price=50.00,
        )
        items = get_export_items(export_id)
    assert len(items) == 2
    assert items[0]["card_name"] == "Pikachu"
    assert items[1]["price"] == 50.00


def test_get_exports_returns_all(tcgplayer_db_path):
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", tcgplayer_db_path):
        upsert_export("session-1", card_count=1)
        upsert_export("session-2", card_count=2)
        exports = get_exports()
    assert len(exports) == 2
    session_ids = {e["session_id"] for e in exports}
    assert session_ids == {"session-1", "session-2"}
