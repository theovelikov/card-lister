"""Detection regressions from the September audit, using anonymized evidence."""

import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest

from app.services import inventory_service
from app.services.ebay_cache_analysis import _identity_key, _normalize_finish_value, _resolve_language
from scripts import audit_duplicate_listings

PAIRS = json.loads((Path(__file__).parent / "fixtures/combine_duplicates_audit.json").read_text())


def detect(items, inventory=None, hidden=()):
    with (
        patch.object(inventory_service, "identity_by_listing", return_value=inventory or {}),
        patch.object(inventory_service, "sellable_items", side_effect=lambda cached: cached["items"]),
        patch.object(inventory_service, "get_hidden_combine_ids", return_value=set(hidden)),
        patch.object(inventory_service, "get_sold_item_ids", return_value=set()),
    ):
        result = inventory_service.build_combinable_groups({"items": items})
    return [*result["groups"], *result["fuzzy_groups"]]


def members(group):
    return {it["item_id"] for it in [group["primary"], *group["duplicates"]]}


@pytest.mark.parametrize("pair", PAIRS, ids=[p["items"][0]["inventory_identity"]["card_name"] for p in PAIRS])
def test_audit_pair_detected_and_classified(pair):
    items = [{**it, "quantity": 1, "price": 2} for it in pair["items"]]
    inventory = {it["item_id"]: it["inventory_identity"] for it in items}
    groups = detect(items, inventory)
    assert len(groups) == 1
    assert members(groups[0]) == {"A", "B"}
    expected_confidence = "high" if pair["cause"] == "native_set_name_erased" else "medium"
    assert groups[0]["confidence"] == expected_confidence
    with patch.object(audit_duplicate_listings, "identity_by_listing", return_value=inventory):
        classes = audit_duplicate_listings.classify_near_duplicates(items, set())
    assert not classes.get("lang_year_variant")
    assert not classes.get("finish_variant")


def card(iid="A", title=None, **aspects):
    return {
        "item_id": iid,
        "quantity": 1,
        "price": 2,
        "title": title or "Pikachu - Base Set (NM) Holo 25/100",
        "aspects": {
            "Card Name": "Pikachu",
            "Card Number": "25",
            "Set": "Base Set",
            "Language": "English",
            "Finish": "Holo",
            **aspects,
        },
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("Finish", "Reverse Holo"),
        ("Language", "Japanese"),
        ("Card Number", "26"),
        ("Set", "Jungle"),
        ("Graded", "Yes"),
    ],
)
def test_exact_title_cannot_override_aspects(field, value):
    assert detect([card(), card("B", **{field: value})]) == []


def test_exact_title_cannot_override_condition():
    assert detect([card(), {**card("B"), "resolved_condition": "LP"}]) == []


@pytest.mark.parametrize("suffix", ["1st Edition", "1999"])
def test_printing_and_language_separate(suffix):
    assert detect([card(), card("B", title=card()["title"] + " " + suffix)]) == []


def test_complete_group_and_hidden_eligibility():
    items = [card(), card("B"), card("C", title="Pokemon Pikachu 25/100 Base Set Holo NM TCG")]
    assert [members(g) for g in detect(items)] == [{"A", "B", "C"}]
    assert [members(g) for g in detect(items, hidden={"A"})] == [{"B", "C"}]
    with patch.object(audit_duplicate_listings, "identity_by_listing", return_value={}):
        assert audit_duplicate_listings.classify_near_duplicates(items, {"A", "B"})["identical"] == [items]


def test_unknown_and_conflicting_language_stay_separate():
    unknown = card("B", Language="")
    assert _resolve_language(unknown, {"language": "en"}) == "unknown"
    assert detect([card(), unknown]) == []
    conflicting = card("B", title=card()["title"] + " [JPN]")
    assert _resolve_language(conflicting, None) == "conflicting"
    assert detect([card(), conflicting]) == []


@pytest.mark.parametrize(
    "raw,number,name,expected",
    [
        ("131 Normal", "132", "Noibat", "131_normal"),
        ("F Normal", "66", "Nidoran ♂", "f_normal"),
        ("1st Edition Normal", "66", "Nidoran", "1st_edition_normal"),
        ("Non-Holofoil", "66", "Nidoran", "normal"),
        ("Poké Ball Reverse Holo", "66", "Nidoran", "poke_ball_reverse_holo"),
    ],
)
def test_finish_cleanup_requires_context(raw, number, name, expected):
    assert _normalize_finish_value(raw, number=number, name=name) == expected


def test_native_set_falls_back_to_complete_title_without_aspects():
    item = deepcopy(PAIRS[8]["items"][0])
    item["aspects"] = {}
    key, source = _identity_key(item, item["inventory_identity"])
    assert key == "wochien ex|hazard,snow|15"
    assert source == "title"
    item["title"] = "Wo-Chien ex 015/71 (NM) Holo [JPN]"
    assert _identity_key(item, item["inventory_identity"])[0] is None


@pytest.mark.parametrize("set_name", ["Jungle", "XY Black Star Promos"])
def test_different_sets_do_not_fall_through_title_tier(set_name):
    items = [
        card(title="Pikachu - SWSH Black Star Promos (NM) Holo 25/100", Set=""),
        card("B", title=f"Pikachu - {set_name} (NM) Holo 25/100", Set=""),
    ]
    assert detect(items) == []


@pytest.mark.parametrize("field,value", [("Card Name", "Raichu"), ("Card Number", "26"), ("Set", "Jungle")])
def test_inventory_cannot_override_explicit_aspect_identity(field, value):
    entry = {"card_name": "Pikachu", "set_name": "Base Set", "card_number": "25", "language": "en"}
    assert detect([card(), card("B", **{field: value})], {"A": entry, "B": entry}) == []


def test_inventory_name_cannot_override_exact_title():
    entry = {"card_name": "Raichu", "set_name": "Base Set", "card_number": "25", "language": "en"}
    assert detect([{**card(), "aspects": {}}, {**card("B"), "aspects": {}}], {"A": entry, "B": entry}) == []


@pytest.mark.parametrize("finish", ["Normal", "Non-Holofoil", "Poké Ball Reverse Holo"])
def test_title_finish_is_preserved_against_holo_aspect(finish):
    other = card("B", title=f"Pikachu - Base Set (NM) {finish} 25/100")
    assert detect([card(), other]) == []


def test_hidden_member_cannot_split_price_cluster():
    items = [card(), card("B"), card("C", title=card()["title"] + " TCG")]
    for item, price in zip(items, (1, 1.3, 1.7), strict=True):
        item["price"] = price
        item["aspects"]["Language"] = ""
    assert [members(g) for g in detect(items, hidden={"A"})] == [{"B", "C"}]


def test_language_rejects_contaminated_and_multiple_specifics():
    item = card(Language="English / Japanese")
    assert _resolve_language(item, None) == "conflicting"
    item = card(Set="Team Rocket", Language="Japanese")
    assert _resolve_language(item, {"language": "en"}) == "unknown"


def test_inventory_aggregation_preserves_conflicts_and_ignores_blank_default_language():
    from app.db.inventory_db import queries

    valid = {
        "ebay_item_id": "A",
        "card_name": "Pikachu",
        "set_name": "Base Set",
        "card_number": "25",
        "language": "ja",
        "condition": "NM",
        "finish": "Holo",
    }
    blank = {**valid, "card_name": "", "set_name": "", "card_number": "", "language": "en"}
    with patch.object(queries, "get_inventory_db") as db:
        rows = db.return_value.__enter__.return_value.execute.return_value
        rows.fetchall.return_value = [valid, blank]
        assert queries.identity_by_listing()["A"]["language"] == "ja"
        rows.fetchall.return_value = [valid, {**valid, "language": "en", "card_number": "26"}]
        entry = queries.identity_by_listing()["A"]
    assert entry["identity_conflicts"] == {"language", "card_number"}
    assert _identity_key(card(), entry) == (None, "disputed")


@pytest.mark.parametrize(
    "pair_index,field,value",
    [
        pytest.param(7, "finishes", ["Reverse Holo"], id="finishes-native-aspect-fallback"),
        pytest.param(8, "finishes", ["Reverse Holo"], id="finishes-native-title-fallback"),
        pytest.param(8, "conditions", ["LP"], id="conditions-native-title-fallback"),
    ],
)
def test_native_set_fallback_retains_stocked_conflicts(pair_index, field, value):
    items = deepcopy(PAIRS[pair_index]["items"])
    items[0]["inventory_identity"][field] = value
    inventory = {it["item_id"]: it["inventory_identity"] for it in items}
    groups = detect(items, inventory)
    assert len(groups) == 1
    assert groups[0]["confidence"] == "medium"
    with patch.object(audit_duplicate_listings, "identity_by_listing", return_value=inventory):
        classes = audit_duplicate_listings.classify_near_duplicates(items, set())
    assert classes["needs_review"] == [items]
    items[1]["title"] = items[0]["title"]
    assert detect(items, inventory) == []


@pytest.mark.parametrize(
    "abbreviation,full",
    [
        ("SWSH", "Sword & Shield"),
        ("SV", "Scarlet & Violet"),
        ("SM", "Sun & Moon"),
        ("BW", "Black & White"),
        ("ME", "Mega Evolution"),
    ],
)
def test_same_era_promo_spelling_and_cross_era_separation(abbreviation, full):
    from app.services.ebay_cache_analysis import _identity_set_tokens, _set_key_compatible

    abbreviated = _identity_set_tokens(f"{abbreviation} Black Star Promos")
    expanded = _identity_set_tokens(f"{full} Black Star Promos")
    assert _set_key_compatible(abbreviated, expanded)
    assert not _set_key_compatible(abbreviated, _identity_set_tokens("XY Black Star Promos"))
    assert not _set_key_compatible(abbreviated, _identity_set_tokens("Black Star Promos"))
    items = [
        card(
            title=f"Pikachu - {abbreviation} Black Star Promos (NM) Holo 25/100",
            Set=f"{abbreviation} Black Star Promos",
        ),
        card("B", title=f"Pikachu - {full} Black Star Promos (NM) Holo 25/100", Set=f"{full} Black Star Promos"),
    ]
    assert [members(g) for g in detect(items)] == [{"A", "B"}]
