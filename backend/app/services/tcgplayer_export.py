"""
TCGPlayer inventory export: CSV format compatible with TCGPlayer's Seller Portal.

Generates CSV files matching TCGPlayer's pricing import/export format
for the Pokemon and Pokemon Japanese product lines.

TCGPlayer identifies rows by a unique SKU-level "TCGplayer Id" — one per
card + condition + printing combination (e.g. "Near Mint Holofoil").
SKU data is loaded from bundled TCGPlayer catalog CSVs at startup (one
per language: English and Japanese).
"""

from __future__ import annotations

import csv
import io
import logging

from app.config import sku_catalog_path
from app.models.card import EbayExportSettings, EbayListingItem
from app.services.price_enrichment import compute_listing_price
from app.services.tcgcsv_api import _set_uses_mirror_foil_as_pokeball, _variant_prefix_for

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# CSV headers – must match TCGPlayer's exact export format
# ---------------------------------------------------------------------------

CSV_HEADERS = [
    "TCGplayer Id",
    "Product Line",
    "Set Name",
    "Product Name",
    "Title",
    "Number",
    "Rarity",
    "Condition",
    "TCG Market Price",
    "TCG Direct Low",
    "TCG Low Price With Shipping",
    "TCG Low Price",
    "Total Quantity",
    "Add to Quantity",
    "TCG Marketplace Price",
    "Photo URL",
]

# ---------------------------------------------------------------------------
# Condition mapping: (app condition abbrev, app finish) → TCGPlayer condition
# ---------------------------------------------------------------------------

TCGPLAYER_CONDITION_BASE = {
    "NM": "Near Mint",
    "LP": "Lightly Played",
    "MP": "Moderately Played",
    "HP": "Heavily Played",
    "DMG": "Damaged",
}

# Map app finish names to TCGPlayer condition suffixes.
_FINISH_TO_CONDITION_SUFFIX: dict[str, str] = {
    "Normal": "",
    "Holo": " Holofoil",
    "Reverse Holo": " Reverse Holofoil",
    "Cosmos Holo": " Holofoil",
    "Cracked Ice Holo": " Holofoil",
    "1st Edition Holo": " Holofoil",
    "1st Edition Normal": "",
}


def _map_condition(condition: str, finish: str) -> str:
    """Map app condition abbreviation + finish to TCGPlayer condition string.

    Examples:
        ("NM", "Normal")       → "Near Mint"
        ("NM", "Holo")         → "Near Mint Holofoil"
        ("LP", "Reverse Holo") → "Lightly Played Reverse Holofoil"
    """
    base = TCGPLAYER_CONDITION_BASE.get(condition, "Near Mint")
    suffix = _FINISH_TO_CONDITION_SUFFIX.get(finish)
    if suffix is not None:
        return base + suffix
    # Fallback for unknown finishes
    if "reverse" in finish.lower():
        return f"{base} Reverse Holofoil"
    if "holo" in finish.lower():
        return f"{base} Holofoil"
    return base


# ---------------------------------------------------------------------------
# SKU lookup — loaded once from the bundled TCGPlayer catalog CSV
# ---------------------------------------------------------------------------


def _normalize_number(raw: str) -> str:
    """Normalize a card number for matching.

    Strips leading zeros and "/total" suffix:
        "054/132" → "54"
        "TG01/TG30" → "TG01"
        "25" → "25"
    """
    number = raw.split("/")[0].strip()
    if number.isdigit():
        number = str(int(number))
    return number


def _extract_total(raw_number: str) -> int | None:
    """Extract set total from a catalog number like '189/165' → 165."""
    parts = raw_number.split("/")
    if len(parts) == 2 and parts[1].strip().isdigit():
        return int(parts[1].strip())
    return None


def _totals_compatible(card_total: int | None, catalog_total: int | None) -> bool:
    """Check if set totals are compatible. None means unknown — always compatible."""
    if card_total is None or catalog_total is None:
        return True
    return card_total == catalog_total


class _SKUDatabase:
    """TCGPlayer SKU catalog with fast lookup by card number + condition.

    Four indexes for matching:
      - exact: ``"{set_name}|{number}|{condition}"`` for direct set name match
      - by_num: ``"{number}|{condition}"`` → list of rows, for fuzzy set name matching
      - by_number: ``"{number}"`` → all rows for that number, for enumerating every
        finish/printing of a card (used by ``sku_finish_subtypes``)
      - by_set_number: ``set_name`` → ``"{number}"`` → rows, so a per-card finish
        lookup scans only its own set. Without it every lookup walked the ~117
        catalog rows that share a number across all 200+ sets, which made a
        session-wide price enrich re-scan the catalog thousands of times.
    """

    def __init__(self):
        self.exact: dict[str, dict[str, str]] = {}
        self.by_num: dict[str, list[dict[str, str]]] = {}
        self.by_number: dict[str, list[dict[str, str]]] = {}
        self.by_set_number: dict[str, dict[str, list[dict[str, str]]]] = {}
        self.by_id: dict[str, dict[str, str]] = {}
        self._seq = 0

    def add(self, row: dict[str, str], norm_number: str):
        set_name = row.get("Set Name", "")
        condition = row.get("Condition", "")
        # Original CSV position: merged multi-set lookups re-sort by it so the
        # "first row wins" fallback picks the same row as a full-catalog walk.
        row["_seq"] = self._seq
        self._seq += 1
        exact_key = f"{set_name}|{norm_number}|{condition}"
        self.exact[exact_key] = row
        num_key = f"{norm_number}|{condition}"
        self.by_num.setdefault(num_key, []).append(row)
        self.by_number.setdefault(norm_number, []).append(row)
        self.by_set_number.setdefault(set_name, {}).setdefault(norm_number, []).append(row)
        sku_id = row.get("TCGplayer Id", "")
        if sku_id:
            self.by_id[sku_id] = row


_SKU_CSV_FILENAMES: dict[str, str] = {
    "en": "tcgplayer_skus.csv",
    "ja": "tcgplayer_skus_ja.csv",
}


def _load_sku_db(language: str = "en") -> _SKUDatabase:
    """Load the bundled TCGPlayer catalog CSV into a SKU database."""
    db = _SKUDatabase()
    filename = _SKU_CSV_FILENAMES.get(language, _SKU_CSV_FILENAMES["en"])
    csv_path = sku_catalog_path(filename)
    if not csv_path.exists():
        logger.warning("TCGPlayer SKU catalog not found at %s", csv_path)
        return db

    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw_number = row.get("Number", "")
            condition = row.get("Condition", "")
            if not raw_number or not condition:
                continue
            norm = _normalize_number(raw_number)
            row_dict = dict(row)
            row_dict["_catalog_total"] = _extract_total(raw_number)
            db.add(row_dict, norm)
    logger.info("Loaded %d TCGPlayer SKU entries (%s)", len(db.exact), language)
    return db


# Lazy-loaded singletons, one per language
_sku_dbs: dict[str, _SKUDatabase] = {}


def _get_sku_db(language: str = "en") -> _SKUDatabase:
    if language not in _sku_dbs:
        _sku_dbs[language] = _load_sku_db(language)
    return _sku_dbs[language]


def invalidate_sku_cache() -> None:
    """Drop the cached SKU databases so the next lookup reloads the CSVs.

    Called after tcgplayer_sku_merge rewrites a catalog file.
    """
    _sku_dbs.clear()
    # These are views over the catalog — they must not outlive it.
    _set_rows_cache.clear()
    _mirror_pokeball_cache.clear()


# ---------------------------------------------------------------------------
# SKU matching
# ---------------------------------------------------------------------------


def _set_name_matches(our_name: str, tcg_name: str) -> bool:
    """Check if our set name matches a TCGPlayer set name.

    Handles TCGPlayer prefix codes ("SV01: Scarlet & Violet Base Set")
    and the "Base Set" suffix convention.  Uses exact matching after
    stripping prefixes — no substring matching, which caused cross-set
    collisions (e.g. "Scarlet & Violet" matching "SV: Scarlet & Violet 151").
    """
    if our_name == tcg_name:
        return True
    our_lower = our_name.lower()
    tcg_stripped = tcg_name.lower()
    if ": " in tcg_stripped:
        tcg_stripped = tcg_stripped.split(": ", 1)[1]
    if our_lower == tcg_stripped:
        return True
    if tcg_stripped.endswith(" base set") and our_lower == tcg_stripped[: -len(" base set")]:
        return True
    if our_lower.endswith(" base set") and our_lower[: -len(" base set")] == tcg_stripped:
        return True
    # Tail match: our name is the trailing portion after a space
    # e.g. "151" matches "Scarlet & Violet 151"
    return bool(tcg_stripped.endswith(f" {our_lower}") or our_lower.endswith(f" {tcg_stripped}"))


def _find_sku(
    item: EbayListingItem,
    sku_db: _SKUDatabase,
) -> dict[str, str] | None:
    """Find the matching TCGPlayer SKU row for an item."""
    card = item.card
    condition = _map_condition(item.condition, item.finish)
    norm_number = _normalize_number(card.number)
    card_total = card.set_printed_total

    # Collect all set name variants from our card
    set_names_to_try = {card.set_name, card.display_set_name}

    # 1. Try exact set name match (fast)
    for set_name in set_names_to_try:
        key = f"{set_name}|{norm_number}|{condition}"
        if key in sku_db.exact:
            return sku_db.exact[key]

    # 2. Fuzzy set name match via the number+condition index (fast lookup, small scan)
    num_key = f"{norm_number}|{condition}"
    candidates = sku_db.by_num.get(num_key, [])
    for row in candidates:
        if not _totals_compatible(card_total, row.get("_catalog_total")):
            continue
        tcg_set = row.get("Set Name", "")
        for set_name in set_names_to_try:
            if _set_name_matches(set_name, tcg_set):
                return row

    # 3. Condition-variant fallback: try alternate finish suffixes for the same
    #    base condition (e.g. "Near Mint" → "Near Mint Holofoil") when the set
    #    only stocks one finish variant.
    base_condition = TCGPLAYER_CONDITION_BASE.get(item.condition, "Near Mint")
    condition_variants = [
        f"{base_condition} Holofoil",
        f"{base_condition} Reverse Holofoil",
        base_condition,
    ]
    for variant in condition_variants:
        if variant == condition:
            continue
        for set_name in set_names_to_try:
            key = f"{set_name}|{norm_number}|{variant}"
            if key in sku_db.exact:
                return sku_db.exact[key]
        var_key = f"{norm_number}|{variant}"
        for row in sku_db.by_num.get(var_key, []):
            if not _totals_compatible(card_total, row.get("_catalog_total")):
                continue
            tcg_set = row.get("Set Name", "")
            for set_name in set_names_to_try:
                if _set_name_matches(set_name, tcg_set):
                    return row

    return None


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


def export_csv(
    items: list[EbayListingItem],
    settings: EbayExportSettings,
    language: str = "en",
) -> str:
    """Generate a CSV for TCGPlayer Seller Portal import.

    Matches items against the bundled TCGPlayer SKU catalog to get correct
    SKU IDs and TCGPlayer-native product details.  Only matched rows are
    included.  Duplicate items (same SKU) are combined by summing quantities.

    For Japanese cards (language="ja"), uses the Japanese SKU catalog and
    the "Pokemon Japanese" product line.

    ``language`` is the batch default; a card carrying a per-card override (set
    in Review) is routed by its own language instead. Only English and Japanese
    have SKU catalogs, so every other language falls back to the English one —
    a German card has no TCGplayer listing of its own to match against.
    """
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=CSV_HEADERS)
    writer.writeheader()

    # Accumulate rows, deduplicating by TCGplayer Id (SKU) or composite key
    seen: dict[str, dict[str, str]] = {}
    unmatched: dict[str, dict[str, str]] = {}

    for item in items:
        card = item.card
        condition = _map_condition(item.condition, item.finish)

        # Route by the card's own language when it carries an override, so one
        # stray Japanese card in an English batch still matches the JA catalog.
        item_lang = item.language or language
        is_japanese = item_lang == "ja"
        product_line = "Pokemon Japanese" if is_japanese else "Pokemon"
        sku_db = _get_sku_db("ja" if is_japanese else "en")

        price = item.price
        if price is None:
            price = compute_listing_price(card, settings, item.condition, item.finish)

        matched_row = _find_sku(item, sku_db)

        if matched_row:
            # Use TCGPlayer's own data for identity fields
            row = {h: matched_row.get(h, "") for h in CSV_HEADERS}
            row["Add to Quantity"] = str(item.quantity)
            if price:
                row["TCG Marketplace Price"] = f"{price:.2f}"

            sku_id = row["TCGplayer Id"]
            if sku_id in seen:
                seen[sku_id]["Add to Quantity"] = str(
                    int(seen[sku_id]["Add to Quantity"]) + int(row["Add to Quantity"])
                )
            else:
                seen[sku_id] = row
        else:
            # Fallback: emit with our own product details, no TCGplayer Id.
            # For Japanese cards, use English names for TCGPlayer compatibility.
            fallback_name = card.display_name if is_japanese else card.name
            fallback_set = card.display_set_name if is_japanese else card.set_name
            row = {
                "TCGplayer Id": "",
                "Product Line": product_line,
                "Set Name": fallback_set,
                "Product Name": fallback_name,
                "Title": "",
                "Number": card.number,
                "Rarity": card.rarity or "",
                "Condition": condition,
                "TCG Market Price": (f"{card.tcgplayer_price_market:.2f}" if card.tcgplayer_price_market else ""),
                "TCG Direct Low": "",
                "TCG Low Price With Shipping": "",
                "TCG Low Price": (f"{card.tcgplayer_price_low:.2f}" if card.tcgplayer_price_low else ""),
                "Total Quantity": "0",
                "Add to Quantity": str(item.quantity),
                "TCG Marketplace Price": f"{price:.2f}" if price else "",
                "Photo URL": "",
            }
            unmatched_key = f"{row['Set Name']}|{row['Number']}|{row['Condition']}"
            if unmatched_key in unmatched:
                unmatched[unmatched_key]["Add to Quantity"] = str(
                    int(unmatched[unmatched_key]["Add to Quantity"]) + int(row["Add to Quantity"])
                )
            else:
                unmatched[unmatched_key] = row
            logger.warning(
                "No TCGPlayer SKU match for %s #%s (%s) [set: %s]",
                card.name,
                card.number,
                condition,
                card.set_name,
            )

    for row in seen.values():
        writer.writerow(row)

    if unmatched:
        logger.info(
            "Excluded %d unmatched items from TCGPlayer CSV (no SKU ID)",
            len(unmatched),
        )

    return output.getvalue()


# ---------------------------------------------------------------------------
# Inventory correction helpers
# ---------------------------------------------------------------------------


def find_sku_for_finish(
    set_name: str,
    card_number: str,
    condition: str,
    new_finish: str,
    language: str = "en",
) -> str | None:
    """Look up the TCGPlayer SKU ID for a card with a specific finish."""
    sku_db = _get_sku_db(language)
    tcg_condition = _map_condition(condition, new_finish)
    norm_number = _normalize_number(card_number)

    key = f"{set_name}|{norm_number}|{tcg_condition}"
    if key in sku_db.exact:
        return sku_db.exact[key].get("TCGplayer Id")

    num_key = f"{norm_number}|{tcg_condition}"
    for row in sku_db.by_num.get(num_key, []):
        if _set_name_matches(set_name, row.get("Set Name", "")):
            return row.get("TCGplayer Id")

    return None


# Condition grades, longest first so "Near Mint" is peeled before any shorter
# accidental prefix. Used to strip the grade off a TCGPlayer condition string,
# leaving the bare finish word ("", "Holofoil", "Reverse Holofoil").
_CONDITION_GRADES = ("Moderately Played", "Heavily Played", "Lightly Played", "Near Mint", "Damaged")


def _foil_word_from_condition(condition: str) -> str:
    """Strip the condition grade, returning the finish word.

    "Near Mint"                  → ""
    "Lightly Played Holofoil"    → "Holofoil"
    "Near Mint Reverse Holofoil" → "Reverse Holofoil"
    """
    rem = condition.strip()
    for grade in _CONDITION_GRADES:
        if rem.startswith(grade):
            return rem[len(grade) :].strip()
    return rem


def _parse_sku_price(value: str | None) -> float | None:
    """Parse a price cell from the SKU CSV, treating blanks as missing."""
    if not value:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _subtype_to_finish_display(subtype_name: str) -> str:
    """Convert a TCGCSV subtype name to its user-facing finish name.

    "Normal" → "Normal"; "Reverse Holofoil" → "Reverse Holo";
    "Quick Ball Reverse Holofoil" → "Quick Ball Reverse Holo". Mirrors the
    frontend ``variantKeyToFinish`` convention.
    """
    return subtype_name.replace("Holofoil", "Holo")


# Cache of set-wide "(Mirror Foil)" == Poke Ball detection, keyed by
# (language, set_name).
_mirror_pokeball_cache: dict[tuple[str, str], bool] = {}

# Cache of our-set-name → {number: rows} views over the catalog, keyed by
# (language, set_name). Resolving which TCGplayer set names match ours is a scan
# of a few hundred names, not of the ~200k catalog rows.
_set_rows_cache: dict[tuple[str, str], dict[str, list[dict[str, str]]]] = {}


def _sku_rows_for_set(set_name: str, language: str) -> dict[str, list[dict[str, str]]]:
    """All catalog rows belonging to ``set_name``, indexed by normalized number.

    Same membership as filtering the whole catalog through ``_set_name_matches``,
    but the fuzzy name match runs once per distinct TCGplayer set name instead of
    once per catalog row — the difference between a per-card lookup costing ~0.8ms
    and costing nothing measurable.
    """
    key = (language, set_name)
    cached = _set_rows_cache.get(key)
    if cached is not None:
        return cached

    sku_db = _get_sku_db(language)
    matched = [tcg_name for tcg_name in sku_db.by_set_number if _set_name_matches(set_name, tcg_name)]
    if len(matched) == 1:
        rows_by_number = sku_db.by_set_number[matched[0]]
    else:
        rows_by_number = {}
        for tcg_name in matched:
            for number, rows in sku_db.by_set_number[tcg_name].items():
                rows_by_number.setdefault(number, []).extend(rows)
        # Restore catalog order across the merged sets.
        for rows in rows_by_number.values():
            rows.sort(key=lambda r: r.get("_seq", 0))

    _set_rows_cache[key] = rows_by_number
    return rows_by_number


def _set_uses_mirror_foil(set_name: str, language: str) -> bool:
    """Whether this set labels its Poke Ball pattern reverse holo as "(Mirror Foil)".

    Set-wide detection mirrors the TCGCSV path (tcgcsv_api): when a set contains
    both "(Mirror Foil)" and "(Master Ball Pattern)" products, every "(Mirror
    Foil)" in the set is its Poke Ball pattern — including commons that have no
    Master Ball sibling of their own. Per-number detection would miss those.
    """
    key = (language, set_name)
    if key not in _mirror_pokeball_cache:
        names = [row.get("Product Name", "") for rows in _sku_rows_for_set(set_name, language).values() for row in rows]
        _mirror_pokeball_cache[key] = _set_uses_mirror_foil_as_pokeball(names)
    return _mirror_pokeball_cache[key]


def sku_finish_subtypes(set_name: str, card_number: str, language: str = "en") -> dict[str, dict]:
    """Enumerate every finish/printing for a card from the SKU catalog.

    Returns a dict keyed by TCGCSV subtype name (e.g. ``"Quick Ball Reverse
    Holofoil"``) → ``{market, low, mid, high, product_id}``, carrying the
    catalog's Near-Mint price when available. Keying by the TCGCSV subtype-name
    form lets callers union these straight into a card's price ``subtypes`` so
    ``CardPrices.from_tcgcsv`` (and its frontend mirror) map them to the right
    finish field.

    Variant printings (Quick Ball, Energy Symbol Pattern, …) are encoded in the
    SKU ``Product Name`` parenthetical and recovered via ``_variant_prefix_for``
    (which also resolves the "(Mirror Foil)" == Poke Ball convention some JP sets
    use, e.g. SV8a Terastal Fest ex).
    """
    norm = _normalize_number(card_number)
    card_total = _extract_total(card_number)
    mirror_is_pokeball = _set_uses_mirror_foil(set_name, language)
    result: dict[str, dict] = {}
    nm_keys: set[str] = set()
    for row in _sku_rows_for_set(set_name, language).get(norm, []):
        # Distinct cards can share a normalized number within one set (e.g. Trick
        # or Trade's Mewtwo 056/172 vs Haunter 056/198 both → "56"). Use the set
        # total to keep each card's finishes from leaking into the other's.
        if not _totals_compatible(card_total, row.get("_catalog_total")):
            continue
        foil = _foil_word_from_condition(row.get("Condition", ""))
        prefix = _variant_prefix_for(row.get("Product Name", ""), mirror_is_pokeball)
        if prefix:
            if not foil:
                continue  # a prefixed product with no foil word is not a real finish
            subtype_key = f"{prefix} {foil}"
        else:
            subtype_key = foil or "Normal"

        is_nm = row.get("Condition", "").startswith("Near Mint")
        # Keep the Near-Mint row's price; fall back to the first row otherwise.
        if subtype_key in result and (subtype_key in nm_keys or not is_nm):
            continue
        result[subtype_key] = {
            "market": _parse_sku_price(row.get("TCG Market Price")),
            "low": _parse_sku_price(row.get("TCG Low Price")),
            "mid": None,
            "high": None,
            "product_id": None,
        }
        if is_nm:
            nm_keys.add(subtype_key)
    return result


# User-facing ordering: standard finishes first, variants after (matches the
# frontend getAvailableFinishes ordering).
_FINISH_DISPLAY_ORDER = ("Normal", "Holo", "Reverse Holo")


def get_available_finishes_for_card(
    set_name: str,
    card_number: str,
    condition: str = "NM",
    language: str = "en",
) -> list[str]:
    """Return all finish options that exist in the SKU catalog for this card.

    Includes exact pattern variants (e.g. "Quick Ball Reverse Holo", "Energy
    Symbol Reverse Holo"), not just the three base finishes. ``condition`` is
    accepted for backward compatibility but does not affect the finish list —
    every grade shares the same set of printings.
    """
    finishes = [_subtype_to_finish_display(key) for key in sku_finish_subtypes(set_name, card_number, language)]
    standard = [f for f in _FINISH_DISPLAY_ORDER if f in finishes]
    variants = [f for f in finishes if f not in _FINISH_DISPLAY_ORDER]
    return list(dict.fromkeys(standard + variants))


def _marketplace_price_for(catalog_row: dict, listing_price: float | None) -> str:
    """Resolve the required "TCG Marketplace Price" cell for a correction row.

    The Seller Portal rejects any row without a marketplace price, even pure
    removals. Prefer the seller's own last-exported listing price (so partial
    removals don't reprice remaining copies), then the catalog's marketplace /
    market / low price, then a $0.01 floor.
    """
    candidates = [
        listing_price,
        _parse_sku_price(catalog_row.get("TCG Marketplace Price")),
        _parse_sku_price(catalog_row.get("TCG Market Price")),
        _parse_sku_price(catalog_row.get("TCG Low Price")),
    ]
    for price in candidates:
        if price is not None and price > 0:
            return f"{price:.2f}"
    return "0.01"


def generate_correction_csv(
    corrections: list[dict],
    language: str = "en",
    listing_prices: dict[str, float] | None = None,
) -> str:
    """Generate a TCGPlayer correction CSV.

    Each correction: {old_sku_id, new_sku_id (optional), quantity}.
    Produces negative qty for old SKU and positive qty for new SKU.
    When new_sku_id is None, this is a removal (negative qty only).

    ``listing_prices`` (SKU id → seller's listing price) fills the mandatory
    "TCG Marketplace Price" column; see ``_marketplace_price_for`` for the
    fallback chain. SKUs missing from the ``language`` catalog are retried
    against the other catalog (inventory rows don't record language).
    """
    sku_db = _get_sku_db(language)
    fallback_db = _get_sku_db("ja" if language == "en" else "en")
    prices = listing_prices or {}
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=CSV_HEADERS)
    writer.writeheader()

    for correction in corrections:
        old_sku = correction["old_sku_id"]
        new_sku = correction.get("new_sku_id")
        qty = correction["quantity"]

        entries = [(old_sku, -qty)]
        if new_sku:
            entries.append((new_sku, qty))

        for sku_id, add_qty in entries:
            catalog_row = sku_db.by_id.get(sku_id) or fallback_db.by_id.get(sku_id)
            if not catalog_row:
                logger.warning("Correction CSV: SKU %s not in either catalog, row skipped", sku_id)
                continue
            row = {h: catalog_row.get(h, "") for h in CSV_HEADERS}
            row["Add to Quantity"] = str(add_qty)
            row["TCG Marketplace Price"] = _marketplace_price_for(catalog_row, prices.get(sku_id))
            writer.writerow(row)

    return output.getvalue()
