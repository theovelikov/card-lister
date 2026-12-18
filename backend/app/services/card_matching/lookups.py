"""Lookup-table builders and SKU/aspect/inventory matchers for card matching."""

from __future__ import annotations

import html
import re
import sqlite3

from app.db.inventory_db import _get_connection as get_inv_connection
from app.services.condition_resolution import _KNOWN_CONDITIONS, is_managed_sku, sku_body
from app.services.store_exclusive import (
    is_store_exclusive_url,
    store_name_from_url,
    title_mentions_store,
)

_JAPANESE_RE = re.compile(r"\bJapanese\b|\bJP\b|\bJPN\b", re.IGNORECASE)


def _demote_store_exclusives(ids: list[str], title: str, conn: sqlite3.Connection) -> list[str]:
    """Stable-sort card ids so retail-store-exclusive variants sink below normal
    ones — unless the listing title explicitly names that variant's store.

    Looks up each id's tcgplayer_url in one round-trip. Used to disambiguate
    candidates that tie on number+set (e.g. a normal Cosmos Holo promo vs. its
    GameStop/EB Games exclusive twin)."""
    if len(ids) < 2:
        return ids
    placeholders = ",".join("?" * len(ids))
    url_by_id = {
        r["id"]: r["tcgplayer_url"]
        for r in conn.execute(f"SELECT id, tcgplayer_url FROM cards WHERE id IN ({placeholders})", ids).fetchall()
    }

    def _demoted(cid: str) -> bool:
        url = url_by_id.get(cid)
        if not is_store_exclusive_url(url):
            return False
        # Keep the exclusive prioritized only when the title names its store.
        return not title_mentions_store(title, store_name_from_url(url))

    return sorted(ids, key=_demoted)


def _pick_card_for_language(
    rows: list,
    title: str,
    conn: sqlite3.Connection | None = None,
) -> str | None:
    """When multiple cards share number+set_name, pick the one matching the listing language.

    When *conn* is supplied and several same-language candidates remain, retail
    store-exclusive variants are demoted below normal ones (see
    _demote_store_exclusives)."""
    if not rows:
        return None
    if len(rows) == 1:
        return rows[0]["id"]
    is_jp = bool(_JAPANESE_RE.search(title))
    pool = [r["id"] for r in rows if r["id"].startswith("ja-") == is_jp]
    if not pool:
        return None if is_jp else rows[0]["id"]
    if len(pool) > 1 and conn is not None:
        pool = _demote_store_exclusives(pool, title, conn)
    return pool[0]


def parse_card_id_from_sku(sku: str) -> str | None:
    if not is_managed_sku(sku):
        return None
    body = sku_body(sku)
    parts = body.rsplit("-", 2)
    if len(parts) < 3:
        return None
    card_id, condition, timestamp = parts
    if condition not in _KNOWN_CONDITIONS or not timestamp.isdigit():
        return None
    return card_id


def _match_card_from_aspects(aspects: dict, conn: sqlite3.Connection) -> str | None:
    # eBay Trading API returns aspect values HTML-escaped ("Sword &amp; Shield…")
    card_number = html.unescape(aspects.get("Card Number") or "").strip()
    set_name = html.unescape(aspects.get("Set") or "").strip()
    if not card_number or not set_name:
        return None
    rows = conn.execute(
        "SELECT id, tcgplayer_url, tcgplayer_price_market FROM cards WHERE number = ? AND set_name = ?",
        (card_number, set_name),
    ).fetchall()
    if not rows:
        return None
    if len(rows) == 1:
        return rows[0]["id"]
    # Several products tie on number+set (e.g. a normal Cosmos Holo promo and
    # its GameStop/EB Games exclusive twins). The eBay aspects carry no store
    # name, so prefer the non-store-exclusive variant — and the cheapest one,
    # since the inflated exclusive prices would otherwise win on rowid order.
    non_excl = [r for r in rows if not is_store_exclusive_url(r["tcgplayer_url"])]
    candidates = non_excl or list(rows)
    candidates.sort(key=lambda r: (r["tcgplayer_price_market"] is None, r["tcgplayer_price_market"] or 0.0))
    return candidates[0]["id"]


def _build_inventory_lookup() -> dict[str, dict]:
    """Build a lookup from ebay_item_id -> {card_number, set_name, finish, condition}
    using the local inventory database."""
    try:
        inv_conn = get_inv_connection()
        rows = inv_conn.execute(
            "SELECT ebay_item_id, card_name, set_name, card_number, condition, finish "
            "FROM inventory WHERE card_number != '' AND set_name != ''"
        ).fetchall()
        inv_conn.close()
        lookup: dict[str, dict] = {}
        for row in rows:
            item_id = row["ebay_item_id"]
            if item_id and item_id not in lookup:
                lookup[item_id] = {
                    "card_name": row["card_name"],
                    "set_name": row["set_name"],
                    "card_number": row["card_number"],
                    "condition": row["condition"],
                    "finish": row["finish"],
                }
        return lookup
    except (OSError, sqlite3.Error):
        return {}


def _match_card_from_inventory(
    item_id: str, title: str, inv_lookup: dict[str, dict], cards_conn: sqlite3.Connection
) -> tuple[str | None, str | None]:
    """Try to match a card using local inventory data. Returns (card_id, finish)."""
    inv = inv_lookup.get(item_id)
    if not inv:
        return None, None
    rows = cards_conn.execute(
        "SELECT id FROM cards WHERE number = ? AND set_name = ?",
        (inv["card_number"], inv["set_name"]),
    ).fetchall()
    card_id = _pick_card_for_language(rows, title, cards_conn)
    if card_id:
        return card_id, inv.get("finish", "")
    return None, None


def _build_set_name_list(conn: sqlite3.Connection) -> list[str]:
    """Get all set names sorted longest-first for greedy substring matching."""
    rows = conn.execute("SELECT DISTINCT set_name FROM cards ORDER BY LENGTH(set_name) DESC").fetchall()
    return [r["set_name"] for r in rows]


def _build_ptcgo_lookup(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Build a mapping from PTCGO set code (uppercased) to list of set_names."""
    rows = conn.execute(
        "SELECT DISTINCT set_ptcgo_code, set_name FROM cards "
        "WHERE set_ptcgo_code IS NOT NULL AND set_ptcgo_code != '' AND set_ptcgo_code != 'None'"
    ).fetchall()
    lookup: dict[str, list[str]] = {}
    for r in rows:
        code = r["set_ptcgo_code"].upper()
        if code not in lookup:
            lookup[code] = []
        if r["set_name"] not in lookup[code]:
            lookup[code].append(r["set_name"])
    return lookup
