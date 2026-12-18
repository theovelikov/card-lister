import json

from app.models.card import Card, get_tcgplayer_product_id
from app.services.mtg_token_pairs import (
    apply_single_token_products,
    apply_token_pairs,
    resolve_scanned_token_pair,
    single_token_product,
    token_pair_from_product,
)
from scripts.build_mtg_card_db import build_rows, upsert_rows

PRODUCT = {
    "productId": 220234,
    "name": "Eldrazi Spawn // Servo Double-Sided Token",
    "url": "https://www.tcgplayer.com/product/220234/example",
    "extendedData": [
        {"name": "Number", "value": "1 // 25"},
        {
            "name": "SubType",
            "value": "Token Creature — Eldrazi Spawn // Token Artifact Creature — Servo",
        },
    ],
}


def _face(name: str, number: str, type_line: str, scryfall_id: str) -> dict:
    return {
        "id": scryfall_id,
        "name": name,
        "lang": "en",
        "set": "t2xm",
        "set_name": "Double Masters Tokens",
        "set_type": "token",
        "collector_number": number,
        "layout": "token",
        "type_line": type_line,
        "games": ["paper"],
        "image_uris": {"large": f"https://cards.scryfall.io/{number}.jpg"},
    }


def test_links_both_identifiable_faces_to_physical_product(mem_db):
    rows = [
        *build_rows(_face("Eldrazi Spawn", "1", "Token Creature — Eldrazi Spawn", "spawn")),
        *build_rows(_face("Servo", "25", "Token Artifact Creature — Servo", "servo")),
    ]
    upsert_rows(mem_db, rows)

    assert apply_token_pairs(mem_db, "t2xm", [PRODUCT]) == 1

    stored = mem_db.execute("SELECT * FROM cards WHERE set_id='t2xm' ORDER BY collector_number_raw").fetchall()
    cards = [Card.from_row(dict(row)) for row in stored]
    spawn, servo = cards
    assert spawn.type_line == "Token Creature — Eldrazi Spawn"
    assert servo.type_line == "Token Artifact Creature — Servo"
    assert spawn.display_name == "Eldrazi Spawn"
    assert spawn.token_products and spawn.token_products[0]["paired_card_id"] == servo.id
    resolved = resolve_scanned_token_pair(spawn, servo)
    assert resolved.display_name == PRODUCT["name"]
    assert resolved.display_number == "1 // 25"
    assert resolved.paired_card_id == servo.id
    assert resolved.face_names == ["Eldrazi Spawn", "Servo"]
    assert resolved.face_type_lines == [
        "Token Creature — Eldrazi Spawn",
        "Token Artifact Creature — Servo",
    ]
    assert get_tcgplayer_product_id(resolved, "Non-Foil") == 220234
    assert json.loads(stored[0]["token_products_json"])[0]["product_id"] == 220234


def test_ignores_incomplete_or_non_token_products():
    assert token_pair_from_product({"productId": 1, "name": "Goblin"}) is None


def _single(product_id: int, name: str, number: str) -> dict:
    return {
        "productId": product_id,
        "name": name,
        "extendedData": [{"name": "Number", "value": number}],
    }


def test_normalizes_single_faced_token_and_emblem_products():
    """Scryfall names emblems "X Emblem"; TCGplayer writes "Emblem - X"."""
    token = single_token_product(_single(216689, "Griffin Token", "3"))
    emblem = single_token_product(_single(216708, "Emblem - Basri Ket", "16"))
    assert token and token["product_id"] == 216689 and token["collector_number"] == "3"
    assert emblem and emblem["name_key"] == single_token_product(_single(0, "Basri Ket Emblem Token", "16"))["name_key"]

    # An ordinary card carries no token marker, and a double-sided product that
    # lists only one of its two numbers must not be read as single-faced.
    assert single_token_product(_single(1, "Llanowar Elves", "314")) is None
    assert single_token_product(_single(2, "Saproling // Zombie Double-sided Token", "12")) is None


def test_links_single_faced_tokens_that_no_pair_claimed(mem_db):
    """Scryfall carries no tcgplayer_id for most tokens; without this, no price."""
    rows = [
        *build_rows(_face("Griffin", "3", "Token Creature — Griffin", "griffin")),
        *build_rows(_face("Basri Ket Emblem", "16", "Emblem — Basri Ket", "basri")),
        *build_rows(_face("Eldrazi Spawn", "1", "Token Creature — Eldrazi Spawn", "spawn")),
        *build_rows(_face("Servo", "25", "Token Artifact Creature — Servo", "servo")),
    ]
    upsert_rows(mem_db, rows)
    # Servo is a face of the double-sided product, so the pair keeps it.
    assert apply_token_pairs(mem_db, "t2xm", [PRODUCT]) == 1

    products = [
        _single(216689, "Griffin Token", "3"),
        _single(216708, "Emblem - Basri Ket", "16"),
        _single(999, "Servo Token", "25"),
    ]
    assert apply_single_token_products(mem_db, "t2xm", products) == 2

    linked = dict(mem_db.execute("SELECT collector_number_raw, tcgplayer_product_id FROM cards").fetchall())
    assert linked["3"] == 216689
    assert linked["16"] == 216708
    assert linked["25"] is None


def test_pair_matching_ignores_tcgplayer_number_disambiguator(mem_db):
    """TCGplayer splits same-named faces as "Cat (011)"; Scryfall does not."""
    rows = [
        *build_rows(_face("Cat", "11", "Token Creature — Cat", "cat11")),
        *build_rows(_face("Dog", "19", "Token Creature — Dog", "dog19")),
    ]
    upsert_rows(mem_db, rows)
    product = {
        "productId": 217772,
        "name": "Cat (011) // Dog Double-Sided Token",
        "extendedData": [{"name": "Number", "value": "11 // 19"}],
    }

    assert apply_token_pairs(mem_db, "t2xm", [product]) == 1
    stored = mem_db.execute("SELECT token_products_json FROM cards").fetchall()
    assert all(json.loads(row["token_products_json"])[0]["product_id"] == 217772 for row in stored)


def test_resolved_pair_carries_the_physical_products_price(mem_db):
    """A face row holds no price of its own; the resolved pair must supply one."""
    rows = [
        *build_rows(_face("Eldrazi Spawn", "1", "Token Creature — Eldrazi Spawn", "spawn")),
        *build_rows(_face("Servo", "25", "Token Artifact Creature — Servo", "servo")),
    ]
    upsert_rows(mem_db, rows)
    apply_token_pairs(mem_db, "t2xm", [PRODUCT])

    # Price enrichment stamps each option with the prices of that physical product.
    for row in mem_db.execute("SELECT id, token_products_json FROM cards").fetchall():
        options = json.loads(row["token_products_json"])
        for option in options:
            option["prices"] = {"Foil": {"market": 1.14, "low": 0.35, "product_id": 220234}}
        mem_db.execute("UPDATE cards SET token_products_json=? WHERE id=?", (json.dumps(options), row["id"]))

    stored = mem_db.execute("SELECT * FROM cards WHERE set_id='t2xm' ORDER BY collector_number_raw").fetchall()
    spawn, servo = (Card.from_row(dict(row)) for row in stored)
    assert spawn.tcgplayer_price_market is None

    resolved = resolve_scanned_token_pair(spawn, servo)
    assert resolved.tcgplayer_price_market == 1.14
    assert resolved.tcgplayer_prices.foil.market == 1.14
