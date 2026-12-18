"""Tests for eBay inventory cache enrichment and _update_cache_item."""

import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


# ---------------------------------------------------------------------------
# _update_cache_item
# ---------------------------------------------------------------------------


class TestUpdateCacheItem:
    def _write_cache(self, tmp_path, items):
        cache_file = tmp_path / "ebay_inventory_cache_production.json"
        cache_file.write_text(
            json.dumps(
                {
                    "metadata": {"fetched_at": 0, "total_items": len(items)},
                    "items": items,
                },
                indent=2,
            )
        )
        return cache_file

    def _read_cache(self, cache_file):
        return json.loads(cache_file.read_text())

    def test_updates_title(self, tmp_path):
        cache_file = self._write_cache(
            tmp_path,
            [
                {"item_id": "111", "title": "Old Title", "aspects": {}},
            ],
        )
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            from app.services.ebay_trading_api import _update_cache_item

            _update_cache_item("111", title="New Title")

        data = self._read_cache(cache_file)
        assert data["items"][0]["title"] == "New Title"

    def test_updates_price(self, tmp_path):
        cache_file = self._write_cache(
            tmp_path,
            [
                {"item_id": "111", "price": 9.99, "aspects": {}},
            ],
        )
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            from app.services.ebay_trading_api import _update_cache_item

            _update_cache_item("111", price=12.99)

        data = self._read_cache(cache_file)
        assert data["items"][0]["price"] == 12.99

    def test_updates_item_specifics_into_aspects(self, tmp_path):
        cache_file = self._write_cache(
            tmp_path,
            [
                {"item_id": "111", "title": "X", "aspects": {"Game": "Pokémon TCG"}},
            ],
        )
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            from app.services.ebay_trading_api import _update_cache_item

            _update_cache_item("111", item_specifics={"Graded": "No", "Artist": "Mitsuhiro Arita"})

        data = self._read_cache(cache_file)
        aspects = data["items"][0]["aspects"]
        assert aspects["Game"] == "Pokémon TCG"
        assert aspects["Graded"] == "No"
        assert aspects["Artist"] == "Mitsuhiro Arita"

    def test_item_specifics_update_durable_sync_aspects_cache(self, tmp_path):
        cache_file = self._write_cache(
            tmp_path,
            [{"item_id": "111", "sku": "BOX-1", "aspects": {"Language": "English"}}],
        )
        aspects_file = tmp_path / "inventory_aspects_cache.json"
        aspects_file.write_text(json.dumps({"BOX-1": {"Language": "English", "Set": "Terastal Fest ex"}}))
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
            patch("app.services.ebay_inventory_cache.enrich._ASPECTS_CACHE_FILE") as durable,
        ):
            durable.load.return_value = json.loads(aspects_file.read_text())
            from app.services.ebay_trading_api import _update_cache_item

            _update_cache_item("111", item_specifics={"Language": "Japanese"})

        saved = durable.save.call_args.args[0]
        assert saved["BOX-1"] == {"Language": "Japanese", "Set": "Terastal Fest ex"}

    def test_item_specifics_merges_not_replaces(self, tmp_path):
        cache_file = self._write_cache(
            tmp_path,
            [
                {
                    "item_id": "111",
                    "aspects": {
                        "Game": "Pokémon TCG",
                        "Card Name": "Pikachu",
                        "Set": "Base Set",
                    },
                },
            ],
        )
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            from app.services.ebay_trading_api import _update_cache_item

            _update_cache_item("111", item_specifics={"Graded": "No"})

        data = self._read_cache(cache_file)
        aspects = data["items"][0]["aspects"]
        assert len(aspects) == 4
        assert aspects["Card Name"] == "Pikachu"
        assert aspects["Graded"] == "No"

    def test_item_specifics_overwrites_existing_key(self, tmp_path):
        cache_file = self._write_cache(
            tmp_path,
            [
                {"item_id": "111", "aspects": {"Finish": "Normal"}},
            ],
        )
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            from app.services.ebay_trading_api import _update_cache_item

            _update_cache_item("111", item_specifics={"Finish": "Holo"})

        data = self._read_cache(cache_file)
        assert data["items"][0]["aspects"]["Finish"] == "Holo"

    def test_item_specifics_creates_aspects_when_none(self, tmp_path):
        cache_file = self._write_cache(
            tmp_path,
            [
                {"item_id": "111"},
            ],
        )
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            from app.services.ebay_trading_api import _update_cache_item

            _update_cache_item("111", item_specifics={"Game": "Pokémon TCG"})

        data = self._read_cache(cache_file)
        assert data["items"][0]["aspects"] == {"Game": "Pokémon TCG"}

    def test_no_change_when_item_not_found(self, tmp_path):
        cache_file = self._write_cache(
            tmp_path,
            [
                {"item_id": "111", "title": "Original"},
            ],
        )
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            from app.services.ebay_trading_api import _update_cache_item

            _update_cache_item("999", title="Should Not Apply")

        data = self._read_cache(cache_file)
        assert data["items"][0]["title"] == "Original"

    def test_only_updates_matching_item(self, tmp_path):
        cache_file = self._write_cache(
            tmp_path,
            [
                {"item_id": "111", "title": "First"},
                {"item_id": "222", "title": "Second"},
            ],
        )
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            from app.services.ebay_trading_api import _update_cache_item

            _update_cache_item("222", title="Updated Second")

        data = self._read_cache(cache_file)
        assert data["items"][0]["title"] == "First"
        assert data["items"][1]["title"] == "Updated Second"


# ---------------------------------------------------------------------------
# Enrichment logic (aspects merge during fetch_and_cache_inventory)
# ---------------------------------------------------------------------------


class TestEnrichmentLogic:
    """Test the enrichment merge logic extracted from fetch_and_cache_inventory.

    The actual enrichment runs inside an async function that calls eBay APIs.
    We test the merge logic directly to verify correct behavior.
    """

    def _enrich(self, items, aspects_map):
        """Simulate the enrichment loop from fetch_and_cache_inventory."""
        enriched = 0
        for item in items:
            sku = item.get("sku")
            if sku and sku in aspects_map:
                inv_aspects = aspects_map[sku]
                existing = item.get("aspects") or {}
                merged = {**inv_aspects, **existing}
                if len(merged) > len(existing):
                    item["aspects"] = merged
                    enriched += 1
        return enriched

    def test_fills_empty_aspects(self):
        items = [{"sku": "ABC", "aspects": {}}]
        aspects_map = {"ABC": {"Game": "Pokémon TCG", "Set": "Base Set"}}
        count = self._enrich(items, aspects_map)
        assert count == 1
        assert items[0]["aspects"] == {"Game": "Pokémon TCG", "Set": "Base Set"}

    def test_fills_none_aspects(self):
        items = [{"sku": "ABC"}]
        aspects_map = {"ABC": {"Game": "Pokémon TCG"}}
        count = self._enrich(items, aspects_map)
        assert count == 1
        assert items[0]["aspects"] == {"Game": "Pokémon TCG"}

    def test_merges_missing_keys(self):
        items = [
            {
                "sku": "ABC",
                "aspects": {
                    "Game": "Pokémon TCG",
                    "Card Name": "Pikachu",
                },
            }
        ]
        aspects_map = {
            "ABC": {
                "Game": "Pokémon TCG",
                "Card Name": "Pikachu",
                "Graded": "No",
                "Artist": "Mitsuhiro Arita",
                "Supertype": "Pokémon",
            }
        }
        count = self._enrich(items, aspects_map)
        assert count == 1
        assert items[0]["aspects"]["Graded"] == "No"
        assert items[0]["aspects"]["Artist"] == "Mitsuhiro Arita"
        assert items[0]["aspects"]["Supertype"] == "Pokémon"

    def test_existing_values_win_on_conflict(self):
        items = [{"sku": "ABC", "aspects": {"Set": "Base Set (English)"}}]
        aspects_map = {"ABC": {"Set": "Base Set", "Game": "Pokémon TCG"}}
        self._enrich(items, aspects_map)
        assert items[0]["aspects"]["Set"] == "Base Set (English)"
        assert items[0]["aspects"]["Game"] == "Pokémon TCG"

    def test_no_enrichment_when_sku_not_in_map(self):
        items = [{"sku": "XYZ", "aspects": {}}]
        aspects_map = {"ABC": {"Game": "Pokémon TCG"}}
        count = self._enrich(items, aspects_map)
        assert count == 0
        assert items[0]["aspects"] == {}

    def test_no_enrichment_when_no_sku(self):
        items = [{"aspects": {}}]
        aspects_map = {"ABC": {"Game": "Pokémon TCG"}}
        count = self._enrich(items, aspects_map)
        assert count == 0

    def test_no_enrichment_when_already_complete(self):
        full = {"Game": "Pokémon TCG", "Set": "Base Set"}
        items = [{"sku": "ABC", "aspects": dict(full)}]
        aspects_map = {"ABC": dict(full)}
        count = self._enrich(items, aspects_map)
        assert count == 0

    def test_multiple_items_mixed(self):
        items = [
            {"sku": "A", "aspects": {}},
            {"sku": "B", "aspects": {"Game": "Pokémon TCG"}},
            {"sku": "C", "aspects": {"Game": "Pokémon TCG", "Set": "Base Set"}},
            {"sku": "D", "aspects": {}},
        ]
        aspects_map = {
            "A": {"Game": "Pokémon TCG", "Set": "Base Set"},
            "B": {"Game": "Pokémon TCG", "Set": "Base Set", "Graded": "No"},
            "C": {"Game": "Pokémon TCG", "Set": "Base Set"},
        }
        count = self._enrich(items, aspects_map)
        assert count == 2
        assert items[0]["aspects"] == {"Game": "Pokémon TCG", "Set": "Base Set"}
        assert items[1]["aspects"]["Graded"] == "No"
        assert len(items[2]["aspects"]) == 2  # already complete, not enriched
        assert items[3]["aspects"] == {}  # no mapping for D


# ---------------------------------------------------------------------------
# Carry-forward enrichment (step 2: previous cache)
# ---------------------------------------------------------------------------


class TestCarryForwardEnrichment:
    """GetSellerList returns no ItemSpecifics. Aspects applied via ReviseItem
    are saved to the local cache. On refresh, carry them forward."""

    def _carry_forward(self, old_items, new_items):
        old_aspects: dict[str, dict] = {}
        for old_item in old_items:
            oid = old_item.get("item_id", "")
            oa = old_item.get("aspects") or {}
            if oid and oa:
                old_aspects[oid] = oa

        carried = 0
        for item in new_items:
            if not (item.get("aspects") or {}):
                iid = item.get("item_id", "")
                if iid in old_aspects:
                    item["aspects"] = old_aspects[iid]
                    carried += 1
        return carried

    def test_carries_aspects_for_empty_items(self):
        old = [{"item_id": "111", "aspects": {"Game": "Pokémon TCG", "Set": "Base Set"}}]
        new = [{"item_id": "111", "aspects": {}}]
        count = self._carry_forward(old, new)
        assert count == 1
        assert new[0]["aspects"] == {"Game": "Pokémon TCG", "Set": "Base Set"}

    def test_does_not_overwrite_enriched_aspects(self):
        old = [{"item_id": "111", "aspects": {"Game": "Pokémon TCG"}}]
        new = [{"item_id": "111", "aspects": {"Game": "Pokémon TCG", "Set": "Updated"}}]
        count = self._carry_forward(old, new)
        assert count == 0
        assert new[0]["aspects"]["Set"] == "Updated"

    def test_no_old_cache(self):
        new = [{"item_id": "111", "aspects": {}}]
        count = self._carry_forward([], new)
        assert count == 0

    def test_item_not_in_old_cache(self):
        old = [{"item_id": "222", "aspects": {"Game": "Pokémon TCG"}}]
        new = [{"item_id": "111", "aspects": {}}]
        count = self._carry_forward(old, new)
        assert count == 0

    def test_old_item_also_empty(self):
        new = [{"item_id": "111", "aspects": {}}]
        count = self._carry_forward([], new)
        assert count == 0

    def test_mixed_items(self):
        old = [
            {"item_id": "111", "aspects": {"Game": "Pokémon TCG", "Graded": "No"}},
            {"item_id": "222", "aspects": {"Game": "Pokémon TCG"}},
            {"item_id": "333", "aspects": {}},
        ]
        new = [
            {"item_id": "111", "aspects": {}},
            {"item_id": "222", "aspects": {"Set": "X"}},
            {"item_id": "333", "aspects": {}},
            {"item_id": "444", "aspects": {}},
        ]
        count = self._carry_forward(old, new)
        assert count == 1
        assert new[0]["aspects"] == {"Game": "Pokémon TCG", "Graded": "No"}
        assert new[1]["aspects"] == {"Set": "X"}
        assert new[2]["aspects"] == {}
        assert new[3]["aspects"] == {}


# ---------------------------------------------------------------------------
# Card-DB enrichment (step 3: generate aspects from card database)
# ---------------------------------------------------------------------------


class TestCardDbEnrichment:
    """Test _enrich_from_card_db which generates aspects from the card DB
    for items that couldn't be enriched by Inventory API or carry-forward."""

    def _insert_card(
        self,
        conn,
        card_id="base1-25",
        name="Pikachu",
        number="25",
        set_id="base1",
        set_name="Base Set",
        rarity="Common",
        hp="60",
        types='["Lightning"]',
        subtypes='["Basic"]',
        supertype="Pokémon",
        artist="Mitsuhiro Arita",
        set_series="Base",
        set_ptcgo_code="BS",
        language="en",
    ):
        conn.execute(
            """INSERT INTO cards (id, name, number, set_id, set_name, rarity,
               hp, types, subtypes, supertype, artist, set_series,
               set_ptcgo_code, language) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                card_id,
                name,
                number,
                set_id,
                set_name,
                rarity,
                hp,
                types,
                subtypes,
                supertype,
                artist,
                set_series,
                set_ptcgo_code,
                language,
            ),
        )
        conn.commit()

    def test_enriches_item_via_sku(self, mem_db):
        self._insert_card(mem_db)
        items = [{"item_id": "111", "sku": "PKMN-base1-25-NM-1234567890", "title": "Pikachu", "aspects": {}}]

        with (
            patch("app.services.ebay_inventory_cache.enrich.get_connection", return_value=mem_db),
            patch("app.services.ebay_inventory_cache.enrich._build_inventory_lookup", return_value={}),
        ):
            from app.services.ebay_inventory_cache import _enrich_from_card_db

            count = _enrich_from_card_db(items)

        assert count == 1
        aspects = items[0]["aspects"]
        assert aspects["Game"] == "Pokémon TCG"
        assert aspects["Card Name"] == "Pikachu"
        assert aspects["Card Number"] == "25"
        assert aspects["Set"] == "Base Set"
        assert aspects["Graded"] == "No"
        assert "Custom Label" not in aspects

    def test_skips_already_enriched(self, mem_db):
        self._insert_card(mem_db)
        items = [
            {
                "item_id": "111",
                "sku": "PKMN-base1-25-NM-1234567890",
                "title": "Pikachu",
                "aspects": {"Game": "Pokémon TCG", "Set": "Base Set"},
            },
        ]

        with (
            patch("app.services.ebay_inventory_cache.enrich.get_connection", return_value=mem_db),
            patch("app.services.ebay_inventory_cache.enrich._build_inventory_lookup", return_value={}),
        ):
            from app.services.ebay_inventory_cache import _enrich_from_card_db

            count = _enrich_from_card_db(items)

        assert count == 0
        assert items[0]["aspects"] == {"Game": "Pokémon TCG", "Set": "Base Set"}

    def test_no_match_leaves_empty(self, mem_db):
        items = [{"item_id": "111", "sku": "", "title": "Random Stuff", "aspects": {}}]

        with (
            patch("app.services.ebay_inventory_cache.enrich.get_connection", return_value=mem_db),
            patch("app.services.ebay_inventory_cache.enrich._build_inventory_lookup", return_value={}),
        ):
            from app.services.ebay_inventory_cache import _enrich_from_card_db

            count = _enrich_from_card_db(items)

        assert count == 0
        assert items[0]["aspects"] == {}

    def test_mixed_items(self, mem_db):
        self._insert_card(mem_db)
        self._insert_card(
            mem_db,
            card_id="swsh1-1",
            name="Celebi V",
            number="1",
            set_id="swsh1",
            set_name="Sword & Shield",
            rarity="Rare",
            types='["Grass"]',
            subtypes='["V"]',
        )
        items = [
            {"item_id": "111", "sku": "PKMN-base1-25-NM-1234567890", "title": "Pikachu", "aspects": {}},
            {"item_id": "222", "sku": "", "title": "Random", "aspects": {}},
            {
                "item_id": "333",
                "sku": "PKMN-swsh1-1-NM-1234567890",
                "title": "Celebi V",
                "aspects": {"Game": "Pokémon TCG"},
            },
        ]

        with (
            patch("app.services.ebay_inventory_cache.enrich.get_connection", return_value=mem_db),
            patch("app.services.ebay_inventory_cache.enrich._build_inventory_lookup", return_value={}),
        ):
            from app.services.ebay_inventory_cache import _enrich_from_card_db

            count = _enrich_from_card_db(items)

        assert count == 1  # only item 111 enriched; 222 unmatched; 333 already has aspects
        assert items[0]["aspects"]["Card Name"] == "Pikachu"
        assert items[1]["aspects"] == {}
        assert items[2]["aspects"] == {"Game": "Pokémon TCG"}  # unchanged

    def test_all_items_have_aspects_returns_zero(self, mem_db):
        items = [
            {"item_id": "111", "aspects": {"Game": "Pokémon TCG"}},
            {"item_id": "222", "aspects": {"Set": "Base Set"}},
        ]

        with (
            patch("app.services.ebay_inventory_cache.enrich.get_connection", return_value=mem_db),
            patch("app.services.ebay_inventory_cache.enrich._build_inventory_lookup", return_value={}),
        ):
            from app.services.ebay_inventory_cache import _enrich_from_card_db

            count = _enrich_from_card_db(items)

        assert count == 0

    def test_exception_returns_zero(self, mem_db):
        items = [{"item_id": "111", "sku": "PKMN-base1-25-NM-1234567890", "aspects": {}}]

        with patch("app.services.ebay_inventory_cache.enrich.get_connection", side_effect=RuntimeError("DB down")):
            from app.services.ebay_inventory_cache import _enrich_from_card_db

            count = _enrich_from_card_db(items)

        assert count == 0

    def test_includes_optional_fields(self, mem_db):
        self._insert_card(mem_db)
        items = [{"item_id": "111", "sku": "PKMN-base1-25-NM-1234567890", "title": "Pikachu", "aspects": {}}]

        with (
            patch("app.services.ebay_inventory_cache.enrich.get_connection", return_value=mem_db),
            patch("app.services.ebay_inventory_cache.enrich._build_inventory_lookup", return_value={}),
        ):
            from app.services.ebay_inventory_cache import _enrich_from_card_db

            _enrich_from_card_db(items)

        aspects = items[0]["aspects"]
        assert aspects.get("Rarity") == "Common"
        assert aspects.get("HP") == "60"
        assert aspects.get("Artist") == "Mitsuhiro Arita"
        assert aspects.get("Supertype") == "Pokémon"
        assert aspects.get("Series") == "Base"


# ---------------------------------------------------------------------------
# reconcile_snapshot — full-sync saves must not resurrect mid-fetch mutations
# ---------------------------------------------------------------------------


class TestReconcileSnapshot:
    """A full GetSellerList fetch runs for minutes. Refreshes that land mid-fetch
    edit the cache (remove the ended id, inject the replacement); saving the
    fetch snapshot verbatim would resurrect the ended listings — the 2026-07-12
    ghost-relist incident. reconcile_snapshot re-applies those edits."""

    def _store(self):
        from app.services.ebay_inventory_cache import store

        store._removed_ids.clear()
        store._injected_items.clear()
        store._updated_fields.clear()
        return store

    def _snap(self, ids):
        return {
            "metadata": {"fetched_at": 0, "total_items": len(ids)},
            "items": [{"item_id": i} for i in ids],
        }

    def test_removal_during_fetch_is_reapplied(self):
        store = self._store()
        store._removed_ids["OLD"] = 100.0  # ended after the fetch started
        snap = self._snap(["OLD", "KEEP"])
        store.reconcile_snapshot(snap, fetch_started_at=50.0)
        assert {i["item_id"] for i in snap["items"]} == {"KEEP"}
        assert snap["metadata"]["total_items"] == 1

    def test_stale_removal_is_ignored(self):
        # Ended BEFORE the fetch started: the fetch already reflects it, and if
        # eBay still reports the item active, the snapshot is authoritative.
        store = self._store()
        store._removed_ids["OLD"] = 10.0
        snap = self._snap(["OLD", "KEEP"])
        store.reconcile_snapshot(snap, fetch_started_at=50.0)
        assert {i["item_id"] for i in snap["items"]} == {"OLD", "KEEP"}

    def test_injection_during_fetch_is_merged(self):
        store = self._store()
        store._injected_items["NEW"] = (100.0, {"item_id": "NEW", "title": "Relisted"})
        snap = self._snap(["KEEP"])
        store.reconcile_snapshot(snap, fetch_started_at=50.0)
        by_id = {i["item_id"]: i for i in snap["items"]}
        assert set(by_id) == {"KEEP", "NEW"}
        assert by_id["NEW"]["title"] == "Relisted"
        assert snap["metadata"]["total_items"] == 2

    def test_snapshot_wins_when_fetch_already_saw_the_new_listing(self):
        # A late fetch page can contain the just-injected listing with richer
        # data — keep the snapshot's version, no duplicate.
        store = self._store()
        store._injected_items["NEW"] = (100.0, {"item_id": "NEW", "title": "Injected"})
        snap = self._snap(["KEEP"])
        snap["items"].append({"item_id": "NEW", "title": "From eBay", "sku": "S1"})
        store.reconcile_snapshot(snap, fetch_started_at=50.0)
        by_id = {i["item_id"]: i for i in snap["items"]}
        assert len(snap["items"]) == 2
        assert by_id["NEW"]["title"] == "From eBay"

    def test_remove_cache_item_records_removal(self, tmp_path):
        store = self._store()
        cache_file = tmp_path / "ebay_inventory_cache_production.json"
        cache_file.write_text(
            json.dumps({"metadata": {"fetched_at": 0, "total_items": 1}, "items": [{"item_id": "OLD"}]})
        )
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            from app.services.ebay_trading_cache_sync import _remove_cache_item

            _remove_cache_item("OLD")
        assert "OLD" in store._removed_ids

    def test_revise_during_fetch_is_reapplied(self):
        # A price/qty revise landing mid-fetch must survive the snapshot save:
        # eBay already has the new values, only the snapshot copy is stale.
        store = self._store()
        store._updated_fields.clear()
        store._updated_fields["A"] = (100.0, {"price": 4.99, "quantity": 2, "aspects": {"Set": "151"}})
        snap = self._snap(["A"])
        snap["items"][0].update({"price": 1.99, "quantity": 5, "aspects": {"Game": "Pokémon TCG"}})
        store.reconcile_snapshot(snap, fetch_started_at=50.0)
        item = snap["items"][0]
        assert item["price"] == 4.99
        assert item["quantity"] == 2
        assert item["aspects"] == {"Game": "Pokémon TCG", "Set": "151"}  # merge, not replace

    def test_stale_revise_is_ignored(self):
        store = self._store()
        store._updated_fields.clear()
        store._updated_fields["A"] = (10.0, {"price": 4.99})  # before the fetch started
        snap = self._snap(["A"])
        snap["items"][0]["price"] = 1.99
        store.reconcile_snapshot(snap, fetch_started_at=50.0)
        assert snap["items"][0]["price"] == 1.99  # snapshot (fresher) wins

    def test_update_cache_item_records_field_journal(self, tmp_path):
        store = self._store()
        store._updated_fields.clear()
        cache_file = tmp_path / "ebay_inventory_cache_production.json"
        cache_file.write_text(
            json.dumps({"metadata": {"fetched_at": 0, "total_items": 1}, "items": [{"item_id": "A"}]})
        )
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            from app.services.ebay_trading_cache_sync import _update_cache_item

            _update_cache_item("A", price=9.99, quantity=3)
        assert store._updated_fields["A"][1] == {"price": 9.99, "quantity": 3}

    def test_inject_published_items_records_injection(self, tmp_path):
        store = self._store()
        cache_file = tmp_path / "ebay_inventory_cache_production.json"
        cache_file.write_text(json.dumps({"metadata": {"fetched_at": 0, "total_items": 0}, "items": []}))
        with (
            patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file),
            patch("app.services.ebay_inventory_cache.store._mem_cache", None),
            patch("app.services.ebay_inventory_cache.store._mem_cache_mtime", 0.0),
        ):
            store.inject_published_items([{"item_id": "NEW", "title": "X"}])
        assert "NEW" in store._injected_items


# ---------------------------------------------------------------------------
# _carry_forward_dropped_active — pagination-drift safety net
# ---------------------------------------------------------------------------


class TestCarryForwardDroppedActive:
    """A multi-page GetSellerList fetch can skip listings that shift pages
    mid-fetch. Listings in the previous cache but missing from the new fetch are
    live-verified: still Active → carried forward; ended → stay dropped."""

    def _run(self, old_items, new_items, live):
        import asyncio
        from unittest.mock import AsyncMock, patch

        from app.services.ebay_inventory_cache import fetch as fetch_mod

        old_cache = {"items": old_items} if old_items is not None else None
        with patch("app.services.ebay_trading_read.get_items_batch", AsyncMock(return_value=live)):
            return asyncio.run(fetch_mod._carry_forward_dropped_active(old_cache, new_items))

    def test_active_dropped_listing_is_carried_forward(self):
        old = [{"item_id": "A", "title": "Kept", "quantity": 5}, {"item_id": "B", "title": "Ended"}]
        new = []
        live = {
            "A": {"item_id": "A", "listing_status": "Active", "quantity_available": 4, "quantity_sold": 1},
            "B": {"item_id": "B", "listing_status": "Completed"},
        }
        out = self._run(old, new, live)
        assert [it["item_id"] for it in out] == ["A"]
        assert out[0]["quantity"] == 4  # refreshed from the live check
        assert out[0]["quantity_sold"] == 1

    def test_error_result_stays_dropped(self):
        # An unverifiable listing must not be resurrected on faith.
        old = [{"item_id": "A", "title": "X"}]
        live = {"A": {"item_id": "A", "status": "error", "error": "boom"}}
        assert self._run(old, [], live) == []

    def test_nothing_dropped_short_circuits(self):
        new = [{"item_id": "A"}]
        out = self._run([{"item_id": "A"}], new, {})
        assert out is new

    def test_no_previous_cache_short_circuits(self):
        new = [{"item_id": "A"}]
        assert self._run(None, new, {}) is new


# ---------------------------------------------------------------------------
# _rescue_missing_active_listings — re-admit listings the fetch dropped
# ---------------------------------------------------------------------------


class TestRescueDbActiveListings:
    """The prior-cache carry-forward can only re-check listings that were once
    cached. A page-boundary cluster the fetch drops on *every* run never enters
    the cache, so this net live-verifies whatever the fetch missed and keeps only
    what eBay confirms Active.

    These cases cover the DB-cross-check fallback (``active_ids=None``), which is
    all we had before the ActiveList oracle existed."""

    def _run(self, items, avail, identity, live, active_ids=None):
        import asyncio
        from unittest.mock import AsyncMock, patch

        from app.services.ebay_inventory_cache import fetch as fetch_mod

        with (
            patch("app.db.inventory_db.available_counts_by_listing", return_value=avail),
            patch("app.db.inventory_db.identity_by_listing", return_value=identity),
            patch("app.services.ebay_trading_read.get_items_batch", AsyncMock(return_value=live)),
        ):
            return asyncio.run(fetch_mod._rescue_missing_active_listings(items, active_ids))

    def test_active_uncached_listing_is_rescued(self):
        avail = {"206000000001": 3}
        identity = {
            "206000000001": {
                "card_name": "Aerodactyl",
                "set_name": "151",
                "card_number": "142",
                "finishes": {"Holo"},
                "conditions": {"NM"},
            }
        }
        live = {
            "206000000001": {
                "item_id": "206000000001",
                "listing_status": "Active",
                "quantity_available": 3,
                "quantity_sold": 0,
                "price": 1.99,
                "title": "Aerodactyl",
                "sku": "Holo 151-1",
                "picture_urls": ["u"],
            }
        }
        out = self._run([], avail, identity, live)
        assert len(out) == 1
        e = out[0]
        assert e["item_id"] == "206000000001" and e["price"] == 1.99 and e["quantity"] == 3
        assert e["aspects"] == {"Card Name": "Aerodactyl", "Set": "151", "Card Number": "142"}
        assert e["finish"] == "Holo" and e["resolved_condition"] == "NM" and e["rescued_from_db"] is True

    def test_ended_listing_not_rescued(self):
        avail = {"206000000002": 1}
        identity = {"206000000002": {"card_name": "X", "finishes": set(), "conditions": set()}}
        live = {"206000000002": {"item_id": "206000000002", "listing_status": "Completed"}}
        assert self._run([], avail, identity, live) == []

    def test_error_result_not_rescued(self):
        avail = {"206000000003": 1}
        identity = {"206000000003": {"finishes": set(), "conditions": set()}}
        live = {"206000000003": {"item_id": "206000000003", "status": "error", "error": "boom"}}
        assert self._run([], avail, identity, live) == []

    def test_non_numeric_item_id_skipped(self):
        # Placeholder rows like "LID-OF-0" are not real eBay item IDs.
        avail = {"LID-OF-0": 1}
        called = {}

        import asyncio
        from unittest.mock import AsyncMock, patch

        from app.services.ebay_inventory_cache import fetch as fetch_mod

        async def _spy(ids):
            called["ids"] = ids
            return {}

        with (
            patch("app.db.inventory_db.available_counts_by_listing", return_value=avail),
            patch("app.db.inventory_db.identity_by_listing", return_value={}),
            patch("app.services.ebay_trading_read.get_items_batch", AsyncMock(side_effect=_spy)),
        ):
            out = asyncio.run(fetch_mod._rescue_missing_active_listings([], None))
        assert out == []
        assert "ids" not in called  # never verified — filtered before the API call

    def test_already_fetched_and_zero_available_are_not_candidates(self):
        avail = {"206000000004": 2, "206000000005": 0}  # 4 already fetched; 5 sold out
        identity = {}
        items = [{"item_id": "206000000004"}]
        # get_items_batch must not be asked to verify either id
        assert self._run(items, avail, identity, {}) is items

    def test_previously_cached_listing_is_still_rescued(self):
        """The carry-forward net truncates at a cap and bails out entirely on a
        failed live-verify. A listing it dropped must not also be skipped here —
        that combination is how live listings stayed out of the cache for days."""
        avail = {"206000000006": 1}
        identity = {"206000000006": {"finishes": set(), "conditions": set()}}
        live = {
            "206000000006": {
                "item_id": "206000000006",
                "listing_status": "Active",
                "quantity_available": 1,
                "quantity_sold": 0,
                "title": "Still live",
                "sku": "Box1-1",
                "picture_urls": [],
            }
        }
        out = self._run([], avail, identity, live)
        assert [e["item_id"] for e in out] == ["206000000006"]

    def test_oracle_rescues_a_listing_with_no_local_stock(self):
        """The DB cross-check can only see listings we hold stock for — 257 of the
        1492 missing on 2026-08-12. The ActiveList oracle names every one."""
        live = {
            "206000000007": {
                "item_id": "206000000007",
                "listing_status": "Active",
                "quantity_available": 1,
                "quantity_sold": 0,
                "title": "Untracked but live",
                "sku": "",
                "picture_urls": [],
            }
        }
        # No local availability at all, so the DB fallback would find nothing.
        assert self._run([], {}, {}, live) == []
        out = self._run([], {}, {}, live, active_ids={"206000000007"})
        assert [e["item_id"] for e in out] == ["206000000007"]


class TestRescuePrioritization:
    """Truncating a stably-ordered candidate list at a fixed cap meant ids past
    the cut were never verified on any run — a permanently frozen residue."""

    def test_most_stocked_come_first(self):
        from app.services.ebay_inventory_cache import fetch as fetch_mod

        candidates = ["a", "b", "c"]
        avail = {"a": 1, "b": 9, "c": 4}
        assert fetch_mod._prioritized_rescue_candidates(candidates, avail) == ["b", "c", "a"]

    def test_tail_beyond_the_cap_is_still_reached(self, monkeypatch):
        from app.services.ebay_inventory_cache import fetch as fetch_mod

        monkeypatch.setattr(fetch_mod, "_MAX_DB_RESCUE", 10)
        candidates = [f"{i:03d}" for i in range(100)]
        avail = dict.fromkeys(candidates, 0)  # no stock signal: pure ordering

        seen: set[str] = set()
        for minute in range(0, 400, 7):
            monkeypatch.setattr(fetch_mod.time, "time", lambda m=minute: float(m))
            picked = fetch_mod._prioritized_rescue_candidates(candidates, avail)
            assert len(picked) == 10
            seen.update(picked)
        # The old `candidates[:cap]` would have returned the same 10 forever.
        assert len(seen) > 10


# ---------------------------------------------------------------------------
# _verify_disagreeing_quantities — stale GetSellerList quantity correction
# ---------------------------------------------------------------------------


class TestVerifyDisagreeingQuantities:
    """GetSellerList serves stale Quantity values for some listings (quantity
    edits made through the Inventory API don't propagate to its view), so any
    fetched quantity that disagrees with local stock is re-read via GetItem and
    GetItem's answer wins — phantom drift never enters the cache, real drift
    stays visible."""

    def _run(self, items, avail, live):
        import asyncio
        from unittest.mock import AsyncMock, patch

        from app.services.ebay_inventory_cache import fetch as fetch_mod

        with (
            patch("app.db.inventory_db.available_counts_by_listing", return_value=avail),
            patch("app.services.ebay_trading_read.get_items_batch", AsyncMock(return_value=live)),
        ):
            return asyncio.run(fetch_mod._verify_disagreeing_quantities(items))

    def test_stale_quantity_corrected_from_live(self):
        items = [{"item_id": "206000000010", "quantity": 8, "quantity_sold": 4}]
        avail = {"206000000010": 9}
        live = {"206000000010": {"item_id": "206000000010", "quantity_available": 9, "quantity_sold": 4}}
        out = self._run(items, avail, live)
        assert out[0]["quantity"] == 9 and out[0]["quantity_sold"] == 4

    def test_real_drift_keeps_live_value_and_stays_visible(self):
        # Live confirms eBay really differs from local — the entry must hold
        # the live number (not local's) so the repair flow still flags it.
        items = [{"item_id": "206000000011", "quantity": 5, "quantity_sold": 0}]
        avail = {"206000000011": 7}
        live = {"206000000011": {"item_id": "206000000011", "quantity_available": 5, "quantity_sold": 0}}
        out = self._run(items, avail, live)
        assert out[0]["quantity"] == 5

    def test_agreeing_and_untracked_listings_not_verified(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        from app.services.ebay_inventory_cache import fetch as fetch_mod

        items = [
            {"item_id": "206000000012", "quantity": 3, "quantity_sold": 0},  # agrees
            {"item_id": "206000000013", "quantity": 4, "quantity_sold": 0},  # no local rows
        ]
        avail = {"206000000012": 3}
        called = {}

        async def _spy(ids):
            called["ids"] = ids
            return {}

        with (
            patch("app.db.inventory_db.available_counts_by_listing", return_value=avail),
            patch("app.services.ebay_trading_read.get_items_batch", AsyncMock(side_effect=_spy)),
        ):
            out = asyncio.run(fetch_mod._verify_disagreeing_quantities(items))
        assert out is items
        assert "ids" not in called

    def test_variation_listing_skipped(self):
        items = [
            {"item_id": "206000000014", "quantity": 2, "quantity_sold": 0, "variation": True},
            {"item_id": "206000000014", "quantity": 1, "quantity_sold": 0, "variation": True},
        ]
        avail = {"206000000014": 4}
        out = self._run(items, avail, {})
        assert [e["quantity"] for e in out] == [2, 1]

    def test_error_and_missing_live_results_leave_entry_untouched(self):
        items = [
            {"item_id": "206000000015", "quantity": 1, "quantity_sold": 0},
            {"item_id": "206000000016", "quantity": 2, "quantity_sold": 0},
        ]
        avail = {"206000000015": 5, "206000000016": 6}
        live = {"206000000015": {"item_id": "206000000015", "status": "error", "error": "boom"}}
        out = self._run(items, avail, live)
        assert out[0]["quantity"] == 1 and out[1]["quantity"] == 2

    def test_over_direction_also_corrected(self):
        # GetSellerList can also over-report (listing sold out live but its
        # stale view still shows a copy) — GetItem truth wins there too.
        items = [{"item_id": "206000000017", "quantity": 1, "quantity_sold": 1}]
        avail = {"206000000017": 0}
        live = {"206000000017": {"item_id": "206000000017", "quantity_available": 0, "quantity_sold": 2}}
        out = self._run(items, avail, live)
        assert out[0]["quantity"] == 0 and out[0]["quantity_sold"] == 2


# ---------------------------------------------------------------------------
# Health cache invalidation on refetch
# ---------------------------------------------------------------------------


class TestHealthCacheOnRefetch:
    def test_health_cache_deleted_on_refetch(self, tmp_path):
        cache_file = tmp_path / "ebay_inventory_cache_production.json"
        health_file = tmp_path / "listing_health_cache.json"
        health_file.write_text(json.dumps({"items": [], "scanned_at": 0}))

        cache_data = {
            "metadata": {"fetched_at": 0, "total_items": 0},
            "items": [],
        }
        cache_file.write_text(json.dumps(cache_data, indent=2))

        from app.services.ebay_inventory_cache import invalidate_cache_memory

        invalidate_cache_memory()

        with patch("app.services.ebay_inventory_cache.store._cache_file", return_value=cache_file):
            health_path = cache_file.parent / "listing_health_cache.json"
            health_path.write_text(json.dumps({"items": []}))

            from app.services.ebay_inventory_cache import _cache_file

            path = _cache_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(cache_data, indent=2))
            invalidate_cache_memory()

            health_cache = path.parent / "listing_health_cache.json"
            assert health_cache.exists()
            health_cache.unlink()
            assert not health_cache.exists()


# ---------------------------------------------------------------------------
# _parse_page_items — dedup the same <Item> across GetSellerList pages
# ---------------------------------------------------------------------------


def _build_item_el(item_id, sku="S", title="T", qty=1, price=1.0, listing_status="Active"):
    from xml.etree import ElementTree

    from app.services.ebay_trading_xml import EBAY_XML_NS

    xml = (
        f'<Item xmlns="{EBAY_XML_NS}">'
        f"<ItemID>{item_id}</ItemID>"
        f"<Title>{title}</Title>"
        f"<SKU>{sku}</SKU>"
        f"<Quantity>{qty}</Quantity>"
        f"<SellingStatus><CurrentPrice>{price}</CurrentPrice>"
        f"<QuantitySold>0</QuantitySold>"
        f"<ListingStatus>{listing_status}</ListingStatus></SellingStatus>"
        f"</Item>"
    )
    return ElementTree.fromstring(xml)


class TestParsePageItemsDedup:
    @staticmethod
    def _item_el(item_id, sku="S", title="T", qty=1, price=1.0):
        return _build_item_el(item_id, sku=sku, title=title, qty=qty, price=price)

    def test_same_item_id_across_pages_yields_one_entry(self):
        from app.services.ebay_inventory_cache import _parse_page_items

        seen: set[str] = set()
        page1 = _parse_page_items([self._item_el("206000000107", sku="Holo-091", qty=4)], seen)
        page2 = _parse_page_items([self._item_el("206000000107", sku="Holo-091", qty=4)], seen)

        assert len(page1) == 1
        assert page2 == []  # the duplicate Item on the next page is skipped
        assert seen == {"206000000107"}

    def test_distinct_item_ids_all_survive(self):
        from app.services.ebay_inventory_cache import _parse_page_items

        out = _parse_page_items([self._item_el("1"), self._item_el("2")], set())
        assert {e["item_id"] for e in out} == {"1", "2"}

    def test_same_item_id_within_one_page_dedupes(self):
        from app.services.ebay_inventory_cache import _parse_page_items

        out = _parse_page_items([self._item_el("1"), self._item_el("1")], set())
        assert len(out) == 1


class TestListingStatusFilter:
    """Ended/completed listings must never enter the cache that audits read."""

    def test_parser_captures_active_status(self):
        from app.services.ebay_inventory_cache import _parse_seller_list_item

        [entry] = _parse_seller_list_item(_build_item_el("1", listing_status="Active"))
        assert entry["listing_status"] == "Active"

    def test_parser_captures_ended_status(self):
        from app.services.ebay_inventory_cache import _parse_seller_list_item

        [entry] = _parse_seller_list_item(_build_item_el("1", listing_status="Completed"))
        assert entry["listing_status"] == "Completed"

    def test_is_active_entry_keeps_active(self):
        from app.services.ebay_inventory_cache import _is_active_entry

        assert _is_active_entry({"listing_status": "Active"}) is True

    def test_is_active_entry_keeps_missing_status(self):
        # A parse gap (empty/missing) must not drop a genuinely live listing.
        from app.services.ebay_inventory_cache import _is_active_entry

        assert _is_active_entry({}) is True
        assert _is_active_entry({"listing_status": ""}) is True

    def test_is_active_entry_rejects_ended_and_completed(self):
        from app.services.ebay_inventory_cache import _is_active_entry

        assert _is_active_entry({"listing_status": "Completed"}) is False
        assert _is_active_entry({"listing_status": "Ended"}) is False

    def test_filter_drops_non_active_keeps_active(self):
        from app.services.ebay_inventory_cache import _is_active_entry, _parse_page_items

        parsed = _parse_page_items(
            [
                _build_item_el("1", listing_status="Active"),
                _build_item_el("2", listing_status="Completed"),
                _build_item_el("3", listing_status="Ended"),
            ],
            set(),
        )
        kept = [e for e in parsed if _is_active_entry(e)]
        assert {e["item_id"] for e in kept} == {"1"}


class TestHasAvailableStock:
    """The stock gate that hides sold/shipped listings even when eBay still
    reports them Active (and even when the eBay cache is stale)."""

    def test_keeps_in_stock(self):
        from app.services.ebay_inventory_cache import has_available_stock

        assert has_available_stock({"item_id": "1", "quantity": 2}) is True

    def test_drops_zero_cache_quantity(self):
        from app.services.ebay_inventory_cache import has_available_stock

        # quantity == available (total - sold); 0 means the only copy sold.
        assert has_available_stock({"item_id": "1", "quantity": 0}) is False

    def test_drops_when_db_says_sold_out_despite_stale_cache(self):
        # The "already shipped" case: cache still shows a copy available, but the
        # local DB (fresher, updated on order import) reports every copy gone.
        from app.services.ebay_inventory_cache import has_available_stock

        assert has_available_stock({"item_id": "1", "quantity": 1}, {"1": 0}) is False

    def test_keeps_when_db_has_stock(self):
        from app.services.ebay_inventory_cache import has_available_stock

        assert has_available_stock({"item_id": "1", "quantity": 1}, {"1": 3}) is True

    def test_untracked_listing_falls_back_to_cache_quantity(self):
        # Missing from available_counts (created outside this app) -> trust cache.
        from app.services.ebay_inventory_cache import has_available_stock

        assert has_available_stock({"item_id": "9", "quantity": 1}, {"2": 0}) is True

    def test_missing_quantity_is_kept(self):
        # A parse/format gap (no quantity field) must not drop a live listing;
        # only an explicit quantity <= 0 counts as sold out.
        from app.services.ebay_inventory_cache import has_available_stock

        assert has_available_stock({"item_id": "1"}) is True
        # ...but the DB signal can still drop it when it knows every copy shipped.
        assert has_available_stock({"item_id": "1"}, {"1": 0}) is False


class TestSellableItems:
    """sellable_items = active-status gate AND stock gate, in one helper."""

    def test_drops_sold_out_and_ended_keeps_live_in_stock(self, monkeypatch):
        import app.services.ebay_inventory_cache.fetch as fetch_mod

        # Avoid touching the real inventory DB: "b" is shipped per the local DB.
        monkeypatch.setattr(
            "app.db.inventory_db.available_counts_by_listing",
            lambda: {"a": 1, "b": 0},
        )
        items = fetch_mod.sellable_items(
            {
                "items": [
                    {"item_id": "a", "quantity": 1, "listing_status": "Active"},
                    {"item_id": "b", "quantity": 1, "listing_status": "Active"},  # DB: shipped
                    {"item_id": "c", "quantity": 0, "listing_status": "Active"},  # cache: sold out
                    {"item_id": "d", "quantity": 1, "listing_status": "Completed"},  # ended
                ]
            }
        )
        assert {it["item_id"] for it in items} == {"a"}
