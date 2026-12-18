"""Live Card Kingdom buylist preflight validation."""

from __future__ import annotations

import contextlib
import json
import logging
import re
import threading
import time
from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Any

import requests

from app.config import DATA_DIR
from app.db.database import get_connection
from app.infrastructure.atomic_file import atomic_write_text
from app.models.card import EbayListingItem
from app.services.cardkingdom_export import is_english

logger = logging.getLogger(__name__)

PRICELIST_URL = "https://api.cardkingdom.com/api/v2/pricelist"
SCRYFALL_COLLECTION_URL = "https://api.scryfall.com/cards/collection"
CACHE_TTL_SECONDS = 15 * 60
# Past the TTL a cached list is refreshed in the background and still served, so
# a preflight never waits on the 67 MB download. Past this age it isn't served.
CACHE_MAX_AGE_SECONDS = 24 * 60 * 60
CACHE_PATH = DATA_DIR / "cardkingdom_pricelist.json"

# The pricelist is a 67 MB JSON of ~150k products; only these fields are read
# below, so the on-disk snapshot keeps just them (27 MB, 0.1 s to load).
_KEEP_FIELDS = (
    "id",
    "scryfall_id",
    "name",
    "edition",
    "is_foil",
    "price_buy",
    "qty_buying",
    "url",
    "variation",
)

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

_lock = threading.Lock()
_cache: tuple[float, Catalog] | None = None
_refreshing = threading.Event()


@dataclass
class Snapshot:
    """A pricelist as fetched from Card Kingdom, trimmed to the fields we read."""

    meta: dict
    products: list[dict]
    last_modified: str | None
    fetched_at: float


@dataclass
class Catalog:
    """A snapshot plus the lookup indexes built from it."""

    meta: dict
    by_scryfall: dict[tuple[str, bool], list[dict]]
    by_fields: dict[tuple[str, str, bool], list[dict]]


def _bool(value) -> bool:
    return value is True or str(value).lower() == "true"


def _load_snapshot() -> Snapshot | None:
    with contextlib.suppress(OSError):
        CACHE_PATH.with_suffix(".pkl").unlink(missing_ok=True)
    if not CACHE_PATH.exists():
        return None
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        snapshot = Snapshot(
            meta=dict(data["meta"]),
            products=[dict(product) for product in data["products"]],
            last_modified=str(data["last_modified"]) if data.get("last_modified") else None,
            fetched_at=float(data["fetched_at"]),
        )
    except Exception:
        logger.warning("Ignoring unreadable Card Kingdom pricelist cache", exc_info=True)
        return None
    return snapshot if snapshot.products else None


def _save_snapshot(snapshot: Snapshot) -> None:
    try:
        atomic_write_text(CACHE_PATH, json.dumps(asdict(snapshot), separators=(",", ":")))
    except Exception:
        logger.warning("Could not persist Card Kingdom pricelist cache", exc_info=True)


def _fetch_snapshot(previous: Snapshot | None) -> Snapshot:
    """Re-fetch the pricelist, revalidating the cached copy when we have one.

    Card Kingdom serves `Last-Modified`, so a conditional GET turns the 67 MB
    download into a 304 in ~0.2 s whenever the list hasn't changed since our
    snapshot -- which is most of the time (it moves a few times a day).
    """
    headers = {"User-Agent": "PokemonCardLister/1.0"}
    if previous and previous.last_modified:
        headers["If-Modified-Since"] = previous.last_modified

    response = requests.get(PRICELIST_URL, timeout=60, headers=headers)
    if response.status_code == 304 and previous:
        refreshed = Snapshot(
            meta=previous.meta,
            products=previous.products,
            last_modified=previous.last_modified,
            fetched_at=time.time(),
        )
        _save_snapshot(refreshed)
        return refreshed

    response.raise_for_status()
    payload = response.json()
    snapshot = Snapshot(
        meta=payload.get("meta", {}) or {},
        products=[{key: product.get(key) for key in _KEEP_FIELDS} for product in payload.get("data", [])],
        last_modified=response.headers.get("Last-Modified"),
        fetched_at=time.time(),
    )
    _save_snapshot(snapshot)
    return snapshot


def _build_catalog(snapshot: Snapshot) -> Catalog:
    by_scryfall: dict[tuple[str, bool], list[dict]] = defaultdict(list)
    by_fields: dict[tuple[str, str, bool], list[dict]] = defaultdict(list)
    for product in snapshot.products:
        foil = _bool(product.get("is_foil"))
        sid = product.get("scryfall_id") or ""
        if sid:
            by_scryfall[(sid, foil)].append(product)
        by_fields[(str(product.get("name", "")).casefold(), str(product.get("edition", "")).casefold(), foil)].append(
            product
        )
    return Catalog(meta=snapshot.meta, by_scryfall=by_scryfall, by_fields=by_fields)


def _refresh_in_background(snapshot: Snapshot) -> None:
    """Revalidate a past-TTL snapshot without holding up the caller."""
    if _refreshing.is_set():
        return
    _refreshing.set()

    def run() -> None:
        global _cache
        try:
            refreshed = _fetch_snapshot(snapshot)
            catalog = _build_catalog(refreshed)
            with _lock:
                _cache = (time.time(), catalog)
        except Exception:
            logger.info("Card Kingdom pricelist background refresh failed", exc_info=True)
        finally:
            _refreshing.clear()

    threading.Thread(target=run, name="cardkingdom-pricelist-refresh", daemon=True).start()


def _catalog() -> Catalog:
    """Return the current buylist with its lookup indexes already built.

    Three tiers, cheapest first: the in-process catalog (indexes included, so a
    repeat preflight costs nothing), the on-disk snapshot (survives a backend
    restart), then the network.
    """
    global _cache
    with _lock:
        now = time.time()
        if _cache and now - _cache[0] < CACHE_TTL_SECONDS:
            return _cache[1]

        snapshot = _load_snapshot()
        age = now - snapshot.fetched_at if snapshot else None
        if snapshot is None or age >= CACHE_MAX_AGE_SECONDS:
            snapshot = _fetch_snapshot(snapshot)
        elif age >= CACHE_TTL_SECONDS:
            _refresh_in_background(snapshot)

        catalog = _build_catalog(snapshot)
        _cache = (now, catalog)
        return catalog


def _identifier(card: Any) -> tuple[str, str]:
    return (card.set_id, card.collector_number_raw or card.number)


def _resolve_from_card_db(items: list[EbayListingItem]) -> dict[tuple[str, str], dict[str, str]]:
    """Resolve printing UUIDs locally from the card DB.

    Rows seeded before the `scryfall_id` column existed still carry it inside
    their Scryfall image URL (`.../front/6/6/<uuid>.jpg`), which is the same id
    Card Kingdom keys its products on -- so no network call is needed.
    """
    wanted = {item.card.id: _identifier(item.card) for item in items if item.card.id}
    if not wanted:
        return {}

    resolved: dict[tuple[str, str], dict[str, str]] = {}
    try:
        conn = get_connection()
        try:
            ids = list(wanted)
            for offset in range(0, len(ids), 500):
                batch = ids[offset : offset + 500]
                placeholders = ",".join("?" for _ in batch)
                rows = conn.execute(
                    f"""SELECT id, name, name_en, scryfall_id, image_url_large, image_url_small
                        FROM cards WHERE id IN ({placeholders})""",
                    batch,
                ).fetchall()
                for row in rows:
                    uuid = row["scryfall_id"]
                    if not uuid:
                        match = _UUID_RE.search(row["image_url_large"] or row["image_url_small"] or "")
                        uuid = match.group(0) if match else None
                    if not uuid:
                        continue
                    resolved[wanted[row["id"]]] = {"id": uuid, "name": row["name_en"] or row["name"] or ""}
        finally:
            conn.close()
    except Exception:
        logger.warning("Local Scryfall id resolution failed; falling back to the API", exc_info=True)
        return {}
    return resolved


def _resolve_scryfall_cards(items: list[EbayListingItem]) -> dict[tuple[str, str], dict[str, str]]:
    """Resolve legacy rows that predate the stored Scryfall printing UUID."""
    identifiers = {
        _identifier(item.card)
        for item in items
        if not item.card.scryfall_id or item.card.layout == "double_faced_token"
    }
    if not identifiers:
        return {}

    # Double-faced tokens keep going to Scryfall: the preflight matches them on
    # its canonical face name, which the local row doesn't necessarily spell the
    # same way.
    local = _resolve_from_card_db([item for item in items if item.card.layout != "double_faced_token"])
    resolved = {key: value for key, value in local.items() if key in identifiers}

    pending = [key for key in identifiers if key not in resolved]
    for offset in range(0, len(pending), 75):
        batch = pending[offset : offset + 75]
        response = requests.post(
            SCRYFALL_COLLECTION_URL,
            json={"identifiers": [{"set": set_id, "collector_number": number} for set_id, number in batch]},
            timeout=30,
            headers={"User-Agent": "PokemonCardLister/1.0", "Accept": "application/json"},
        )
        response.raise_for_status()
        for card in response.json().get("data", []):
            resolved[(str(card.get("set", "")), str(card.get("collector_number", "")))] = {
                "id": str(card.get("id", "")),
                "name": str(card.get("name", "")),
            }
        if offset + 75 < len(pending):
            time.sleep(0.1)
    return resolved


def _row(index: int, item: EbayListingItem, *, status: str, accepted: int = 0, product: dict | None = None) -> dict:
    """One preflight result row, shaped the same whether or not a product matched."""
    card = item.card
    return {
        "item_index": index,
        "card_name": card.display_name,
        "edition": card.display_set_name,
        "finish": item.finish,
        "requested_quantity": item.quantity,
        "accepted_quantity": accepted,
        "status": status,
        "match_method": None,
        "buy_price": float(product.get("price_buy") or 0) if product else None,
        "product_url": product.get("url") if product else None,
        "variation": product.get("variation") if product else None,
        "cardkingdom_name": product.get("name") if product else None,
        "cardkingdom_edition": product.get("edition") if product else None,
    }


def validate(items: list[EbayListingItem]) -> dict:
    catalog = _catalog()
    resolved_cards = _resolve_scryfall_cards(items)
    by_scryfall = catalog.by_scryfall
    by_fields = catalog.by_fields

    remaining: dict[int, int] = {}
    results = []
    for index, item in enumerate(items):
        card = item.card
        foil = item.finish.strip().lower() in {"foil", "etched"}
        if not is_english(item):
            # Card Kingdom buys English only, so a foreign printing has no
            # product to look up -- it is reported as a skip, not an error, and
            # the CSV export drops it the same way.
            results.append(_row(index, item, status="non_english"))
            continue
        resolved = resolved_cards.get(_identifier(card), {})
        scryfall_id = card.scryfall_id or resolved.get("id")
        matches = by_scryfall.get((scryfall_id, foil), []) if scryfall_id else []
        match_method = "scryfall_id"
        canonical_name = resolved.get("name")
        if len(matches) > 1 and canonical_name:
            named_matches = [p for p in matches if str(p.get("name", "")).casefold() == canonical_name.casefold()]
            if named_matches:
                matches = named_matches
        if not matches:
            fallback_name = canonical_name if card.layout == "double_faced_token" else card.buylist_name
            matches = (
                by_fields.get((fallback_name.casefold(), card.display_set_name.casefold(), foil), [])
                if fallback_name
                else []
            )
            match_method = "name_edition_foil"

        status = "unmatched"
        accepted = 0
        product = None
        if len(matches) > 1:
            status = "ambiguous"
        elif len(matches) == 1:
            product = matches[0]
            product_id = int(product.get("id", 0))
            available = remaining.setdefault(product_id, int(product.get("qty_buying") or 0))
            accepted = min(item.quantity, available)
            remaining[product_id] = available - accepted
            status = "available" if accepted == item.quantity else ("partial" if accepted else "not_buying")

        row = _row(index, item, status=status, accepted=accepted, product=product)
        row["match_method"] = match_method if product else None
        results.append(row)

    return {
        "catalog_created_at": catalog.meta.get("created_at"),
        "results": results,
        "requested_cards": sum(item.quantity for item in items),
        "accepted_cards": sum(row["accepted_quantity"] for row in results),
        "estimated_total": round(sum((row["buy_price"] or 0) * row["accepted_quantity"] for row in results), 2),
    }
