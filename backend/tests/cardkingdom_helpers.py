"""Shared setup for the Card Kingdom offer/sell tests.

Plain helpers only — the ``cardkingdom_card_db`` fixture they pair with lives in
conftest, so both test modules can request it without importing (and shadowing)
a fixture across modules.
"""

from __future__ import annotations

from app.db import inventory_db

# (id, name, number, set_id, set_name, language, game, scryfall_id, market)
CARDS = [
    ("mtg-akr-1-en", "Angel of Sanctions", "1", "akr", "Amonkhet Remastered", "en", "mtg", "uuid-angel", 2.00),
    ("mtg-akr-2-en", "Gust Walker", "2", "akr", "Amonkhet Remastered", "en", "mtg", "uuid-gust", 0.50),
    ("sv1-25", "Sprigatito", "25", "sv1", "Scarlet & Violet", "en", "pokemon", None, 1.00),
]

ANGEL_QUEUE_ITEM = {
    "card": {
        "id": "mtg-akr-1-en",
        "name": "Angel of Sanctions",
        "set_name": "Amonkhet Remastered",
        "number": "1",
        "set_id": "akr",
        "game": "mtg",
        "scryfall_id": "uuid-angel",
    },
    "finish": "Non-Foil",
    "quantity": 1,
}


class KeepOpenConnection:
    """Proxy that ignores close(), so one in-memory DB survives many callers."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def close(self) -> None:
        pass


def add_inventory_row(**overrides) -> dict:
    """An available, eBay-listed copy of Angel of Sanctions unless told otherwise."""
    row = {
        "ebay_item_id": "1111",
        "storage_location": "MTG1-1-1",
        "card_name": "Angel of Sanctions",
        "set_name": "Amonkhet Remastered",
        "card_number": "1",
        "condition": "NM",
        "finish": "Non-Foil",
        "language": "en",
        "title": "",
        "image_url": "",
    }
    row.update(overrides)
    inventory_db.add_location(**row)
    return row


def fake_buylist(**by_scryfall):
    """Stand in for ``validate()``, keyed by each item's Scryfall id.

    Each product is ``{price_buy, qty_buying?, variation?, edition?}``; the buy
    limit is spread across copies exactly as the real validator does.
    """

    def _validate(items):
        remaining = {key: value.get("qty_buying", 99) for key, value in by_scryfall.items()}
        results = []
        for index, item in enumerate(items):
            product = by_scryfall.get(item.card.scryfall_id)
            available = remaining.get(item.card.scryfall_id, 0) if product else 0
            accepted = min(item.quantity, available)
            if product:
                remaining[item.card.scryfall_id] = available - accepted
            results.append(
                {
                    "item_index": index,
                    "status": ("available" if accepted else "not_buying") if product else "unmatched",
                    "accepted_quantity": accepted,
                    "buy_price": product.get("price_buy") if product else None,
                    "variation": (product or {}).get("variation", ""),
                    "product_url": None,
                    "cardkingdom_edition": (product or {}).get("edition", ""),
                    "match_method": "scryfall_id" if product else None,
                }
            )
        return {"catalog_created_at": "2026-08-19", "results": results}

    return _validate
