"""Link Scryfall token faces to the TCGplayer products that actually sell them.

Scryfall carries no ``tcgplayer_id`` for most tokens, so a token row joins to
nothing in its TCGCSV group and prices as blank. TCGplayer files tokens inside
the parent set's group in two shapes, both handled here: double-sided products
(one physical card, two faces) and single-faced token/emblem products.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterable

import requests

from app.models.card import CardPrices
from app.services.tcgcsv_api import MTG_CATEGORY_ID, TCGCSV_BASE

_HEADERS = {"Accept": "application/json", "User-Agent": "PokemonCardLister/1.0"}

# TCGplayer disambiguates same-named faces by collector number ("Cat (011)");
# Scryfall does not, so the parenthetical is dropped before names are compared.
_DISAMBIGUATOR = re.compile(r"\s*\(\d+\)")
_TOKEN_SUFFIX = re.compile(r"\s+token\s*$", re.IGNORECASE)
# TCGplayer writes emblems "Emblem - Basri Ket"; Scryfall "Basri Ket Emblem".
_EMBLEM_PREFIX = re.compile(r"^emblem\s*[-–—]\s*", re.IGNORECASE)


def _extended(product: dict, name: str) -> str | None:
    wanted = name.casefold()
    for item in product.get("extendedData") or []:
        if str(item.get("name", "")).casefold() == wanted:
            value = str(item.get("value") or "").strip()
            return value or None
    return None


def _split(value: str | None) -> list[str]:
    return [part.strip() for part in re.split(r"\s*//\s*", value or "") if part.strip()]


def token_pair_from_product(product: dict) -> dict | None:
    """Normalize one TCGCSV double-sided token product, or return ``None``."""
    name = str(product.get("name") or "").strip()
    numbers = _split(_extended(product, "Number"))
    if len(numbers) != 2 or "double-sided token" not in name.casefold():
        return None

    face_names = _split(re.sub(r"\s+Double-Sided Token\s*$", "", name, flags=re.IGNORECASE))
    type_lines = _split(_extended(product, "SubType"))
    if len(face_names) != 2:
        return None
    if len(type_lines) != 2:
        type_lines = []

    try:
        product_id = int(product["productId"])
    except (KeyError, TypeError, ValueError):
        return None
    return {
        "product_id": product_id,
        "physical_name": name,
        "physical_collector_number": " // ".join(numbers),
        "face_names": face_names,
        "face_type_lines": type_lines,
        "face_collector_numbers": numbers,
        "tcgplayer_url": product.get("url") or f"https://www.tcgplayer.com/product/{product_id}",
    }


def single_token_product(product: dict) -> dict | None:
    """Normalize one single-faced TCGCSV token or emblem product, or ``None``.

    Double-sided products carry two collector numbers and belong to
    ``token_pair_from_product``; ordinary cards carry no "Token"/"Emblem" marker
    in their name and are priced through their Scryfall product id as usual.
    """
    name = str(product.get("name") or "").strip()
    numbers = _split(_extended(product, "Number"))
    # Some double-sided products list only one of their two numbers; the name is
    # the reliable tell, so reject on that rather than on the number count alone.
    if len(numbers) != 1 or "//" in name or "double-sided" in name.casefold():
        return None

    face = _TOKEN_SUFFIX.sub("", name)
    if face == name:
        if not _EMBLEM_PREFIX.match(name):
            return None
        face = f"{_EMBLEM_PREFIX.sub('', name)} Emblem"

    try:
        product_id = int(product["productId"])
    except (KeyError, TypeError, ValueError):
        return None
    return {
        "product_id": product_id,
        "collector_number": numbers[0],
        "name_key": _name_key(face),
        "tcgplayer_url": product.get("url") or f"https://www.tcgplayer.com/product/{product_id}",
    }


def apply_single_token_products(conn: sqlite3.Connection, set_id: str, products: Iterable[dict]) -> int:
    """Pin single-faced token/emblem products onto their English face rows.

    Skips rows a double-sided pair already claimed: there the physical card is
    the two-faced product, and only a front+back scan can say which one. Run
    after ``apply_token_pairs`` so those rows are already marked.
    """
    updated = 0
    for product in products:
        single = single_token_product(product)
        if not single:
            continue
        row = conn.execute(
            """SELECT id, name FROM cards
               WHERE game='mtg' AND language='en' AND lower(set_id)=lower(?)
                 AND collector_number_raw=? AND token_products_json IS NULL""",
            (set_id, single["collector_number"]),
        ).fetchone()
        if row is None or _name_key(row["name"]) != single["name_key"]:
            continue
        conn.execute(
            "UPDATE cards SET tcgplayer_product_id=?, tcgplayer_url=? WHERE id=?",
            (single["product_id"], single["tcgplayer_url"], row["id"]),
        )
        updated += 1
    conn.commit()
    return updated


def apply_token_pairs(conn: sqlite3.Connection, set_id: str, products: Iterable[dict]) -> int:
    """Apply authoritative TCGplayer pair metadata to both English face rows."""
    linked = 0
    by_card_id: dict[str, list[dict]] = {}
    for product in products:
        pair = token_pair_from_product(product)
        if not pair:
            continue
        rows = []
        for number, name in zip(pair["face_collector_numbers"], pair["face_names"], strict=True):
            row = conn.execute(
                """SELECT id, name, type_line FROM cards
                   WHERE game='mtg' AND language='en' AND lower(set_id)=lower(?)
                     AND collector_number_raw=?""",
                (set_id, number),
            ).fetchone()
            if row is None or _name_key(row["name"]) != _name_key(name):
                rows = []
                break
            rows.append(row)
        if len(rows) != 2:
            continue

        type_lines = pair["face_type_lines"] or [row["type_line"] or "" for row in rows]
        for index, row in enumerate(rows):
            if type_lines[index]:
                conn.execute(
                    "UPDATE cards SET type_line=COALESCE(type_line, ?) WHERE id=?",
                    (type_lines[index], row["id"]),
                )
            by_card_id.setdefault(row["id"], []).append(
                {
                    **pair,
                    "face_type_lines": type_lines,
                    "paired_card_id": rows[1 - index]["id"],
                }
            )
        linked += 1

    # A token face can occur on many physical backs. Store every possibility;
    # only a front+back scan can select one without guessing.
    for card_id, options in by_card_id.items():
        conn.execute(
            """UPDATE cards SET token_products_json=?,
                 physical_name=NULL, physical_collector_number=NULL,
                 face_names_json=NULL, face_type_lines_json=NULL,
                 face_collector_numbers_json=NULL, paired_card_id=NULL,
                 tcgplayer_product_id=NULL, tcgplayer_url=NULL
               WHERE id=?""",
            (json.dumps(options), card_id),
        )
    conn.commit()
    return linked


def resolve_scanned_token_pair(front, back):
    """Select a physical product shared by two identified token faces."""
    if not front.token_products or not back.token_products:
        return front
    back_ids = {int(option["product_id"]) for option in back.token_products}
    matches = [option for option in front.token_products if int(option["product_id"]) in back_ids]
    if len(matches) != 1:
        return front
    option = matches[0]
    resolved = front.model_copy(deep=True)
    resolved.physical_name = option["physical_name"]
    resolved.physical_collector_number = option["physical_collector_number"]
    resolved.face_names = option["face_names"]
    resolved.face_type_lines = option["face_type_lines"]
    resolved.face_collector_numbers = option["face_collector_numbers"]
    resolved.paired_card_id = back.id
    resolved.tcgplayer_product_id = int(option["product_id"])
    resolved.tcgplayer_url = option["tcgplayer_url"]
    # The face rows carry no price of their own — a token face can be printed on
    # the back of several different physical products, so only the resolved pair
    # identifies which one to price. Price enrichment stores each option's prices
    # on the option; lift the chosen one onto the card.
    prices = option.get("prices")
    if prices:
        resolved.tcgplayer_prices = CardPrices.from_tcgcsv(prices)
        resolved.tcgplayer_price_market = _headline_market(prices)
    return resolved


def _headline_market(prices: dict) -> float | None:
    """The market price representing a physical token product."""
    for finish in ("Non-Foil", "Foil", "Etched"):
        market = (prices.get(finish) or {}).get("market")
        if market is not None:
            return market
    return next((v.get("market") for v in prices.values() if v.get("market") is not None), None)


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _name_key(name: str) -> str:
    """Comparison key for a face name, ignoring TCGplayer's "(011)" suffix."""
    return _key(_DISAMBIGUATOR.sub("", name or ""))


def sync_token_pairs(
    conn: sqlite3.Connection,
    set_ids: Iterable[str] | None = None,
    *,
    get_json: Callable[[str], dict] | None = None,
) -> int:
    """Fetch only relevant MTG groups from TCGCSV and link their token products.

    Returns the number of face rows given a product link — double-sided pairs
    first, then single-faced tokens and emblems for whatever the pairs left over.
    """
    if get_json is None:

        def get_json(url: str) -> dict:
            response = requests.get(url, headers=_HEADERS, timeout=30)
            response.raise_for_status()
            return response.json()

    if set_ids is None:
        db_rows = conn.execute(
            "SELECT DISTINCT set_id, set_name FROM cards WHERE game='mtg' AND set_series='token'"
        ).fetchall()
    else:
        requested = {s.casefold() for s in set_ids}
        db_rows = conn.execute(
            "SELECT DISTINCT set_id, set_name FROM cards WHERE game='mtg' AND set_series='token'"
        ).fetchall()
        db_rows = [row for row in db_rows if row["set_id"].casefold() in requested]

    token_sets = {
        row["set_id"]: {
            _key(row["set_id"].removeprefix("t")),
            _key(re.sub(r"\s+tokens?\s*$", "", row["set_name"], flags=re.IGNORECASE)),
        }
        for row in db_rows
    }
    if not token_sets:
        return 0

    groups = get_json(f"{TCGCSV_BASE}/{MTG_CATEGORY_ID}/groups").get("results", [])
    linked = 0
    for group in groups:
        group_keys = {_key(str(group.get("abbreviation") or "")), _key(str(group.get("name") or ""))}
        matching = [set_id for set_id, keys in token_sets.items() if keys & group_keys]
        if not matching:
            continue
        products = get_json(f"{TCGCSV_BASE}/{MTG_CATEGORY_ID}/{int(group['groupId'])}/products").get("results", [])
        for set_id in matching:
            linked += apply_token_pairs(conn, set_id, products)
            linked += apply_single_token_products(conn, set_id, products)
    return linked
