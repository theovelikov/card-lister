"""Market-price-at-sale snapshots for sold order line items.

The sold-vs-market analysis needs to know what the market said a card was
worth *when it sold*. That isn't stored anywhere historically, so:

- ``snapshot_market_for_new_sales`` runs during order sync, while the sold
  listing is usually still present in the cached price audit, and stamps the
  line item with the audit's condition-adjusted market price
  (``market_source='sale_sync'``).
- ``backfill_market_proxy`` fills whatever's left using *today's* market
  (audit cache, then a title→card match against the cards DB), labelled
  ``market_source='proxy_current'`` so the UI can caveat it. Pokémon singles
  move, so proxy rows are an approximation that fades with age.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from app.db.inventory_db import get_inventory_db

logger = logging.getLogger(__name__)

SOURCE_SALE_SYNC = "sale_sync"
SOURCE_PROXY = "proxy_current"


def _audit_price_map() -> dict[str, tuple[float, float | None]]:
    """item_id -> (market_price, target_price) from the cached price audit."""
    try:
        from app.services.price_audit import load_cached_audit

        audit = load_cached_audit()
    except Exception as e:  # snapshots are best-effort, never block order sync
        logger.warning("Could not load price audit for market snapshot: %s", e)
        return {}
    out: dict[str, tuple[float, float | None]] = {}
    for it in (audit or {}).get("items", []):
        iid = it.get("item_id")
        market = it.get("market_price")
        if iid and market:
            out[iid] = (market, it.get("target_price"))
    return out


def _unsnapshotted_rows(conn) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT id, ebay_item_id, title, sku FROM order_line_items WHERE market_price IS NULL"
        ).fetchall()
    ]


def _stamp(conn, row_id: int, market: float, target: float | None, source: str, now: str) -> None:
    conn.execute(
        "UPDATE order_line_items SET market_price = ?, target_price = ?, market_source = ?, market_captured_at = ? "
        "WHERE id = ?",
        (round(market, 2), round(target, 2) if target else None, source, now, row_id),
    )


def snapshot_market_for_new_sales() -> int:
    """Stamp un-snapshotted line items from the current price audit cache.

    Called right after order sync persists new orders — the sold listing is
    normally still in the audit cache at that point. Returns rows stamped.
    """
    prices = _audit_price_map()
    if not prices:
        return 0
    now = datetime.now(UTC).isoformat()
    stamped = 0
    with get_inventory_db() as conn:
        for row in _unsnapshotted_rows(conn):
            hit = prices.get(row["ebay_item_id"])
            if hit:
                _stamp(conn, row["id"], hit[0], hit[1], SOURCE_SALE_SYNC, now)
                stamped += 1
    return stamped


def backfill_market_proxy() -> dict:
    """One-time backfill: fill remaining NULL market prices from today's data.

    Resolution order per line item: audit cache by item_id, then a title→card
    match against the cards DB (variant + condition adjusted, same formulas as
    the price audit). Rows that resolve are labelled ``proxy_current``.
    """
    from app.services.card_matching import (
        _build_inventory_lookup,
        _build_ptcgo_lookup,
        _build_set_name_list,
        match_listing_to_card,
    )
    from app.services.condition_resolution import _resolve_condition
    from app.services.price_audit import (
        _get_variant_market_price,
        _load_pricing_settings,
        compute_target_price,
        condition_adjusted_price,
    )

    audit_prices = _audit_price_map()
    pricing_settings = _load_pricing_settings()
    now = datetime.now(UTC).isoformat()

    from app.db.database import get_connection

    cards_conn = get_connection()
    stamped_audit = 0
    stamped_card = 0
    unresolved = 0
    try:
        set_names = _build_set_name_list(cards_conn)
        ptcgo_lookup = _build_ptcgo_lookup(cards_conn)
        inv_lookup = _build_inventory_lookup()

        with get_inventory_db() as conn:
            for row in _unsnapshotted_rows(conn):
                hit = audit_prices.get(row["ebay_item_id"])
                if hit:
                    _stamp(conn, row["id"], hit[0], hit[1], SOURCE_PROXY, now)
                    stamped_audit += 1
                    continue

                item = {
                    "item_id": row["ebay_item_id"],
                    "title": row["title"] or "",
                    "sku": row["sku"] or "",
                    "aspects": {},
                }
                try:
                    card_id, _method, finish = match_listing_to_card(
                        item, cards_conn, set_names, ptcgo_lookup, inv_lookup
                    )
                except Exception as e:
                    logger.debug("Backfill match failed for %s: %s", row["ebay_item_id"], e)
                    card_id = None
                if not card_id:
                    unresolved += 1
                    continue
                card = cards_conn.execute(
                    "SELECT tcgplayer_price_market, tcgplayer_prices_json FROM cards WHERE id = ?",
                    (card_id,),
                ).fetchone()
                market, _pid = (
                    _get_variant_market_price(card["tcgplayer_price_market"], card["tcgplayer_prices_json"], finish)
                    if card
                    else (None, None)
                )
                if not market:
                    unresolved += 1
                    continue
                condition = _resolve_condition(item, inv_lookup)
                adjusted = condition_adjusted_price(market, condition)
                target = compute_target_price(adjusted, pricing_settings)
                _stamp(conn, row["id"], adjusted, target, SOURCE_PROXY, now)
                stamped_card += 1
    finally:
        cards_conn.close()

    return {
        "stamped": stamped_audit + stamped_card,
        "from_audit": stamped_audit,
        "from_card_match": stamped_card,
        "unresolved": unresolved,
    }
