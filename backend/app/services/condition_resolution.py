"""Resolve a listing's real card condition (NM/LP/MP/HP/DMG).

Shared by the price, aspect, and listing-health audits, which previously
imported these helpers from price_audit (coupling every audit to it).
Sources, in trust order: cached eBay descriptor, local inventory DB, SKU
encoding, title text.
"""

import re

_KNOWN_CONDITIONS = {"NM", "LP", "MP", "HP", "DMG"}

# Prefixes on our generated card SKUs, encoding "{card_id}-{condition}-{ts}".
# Pokemon SKUs are "PKMN-…"; Magic: The Gathering SKUs are "MTG-…". Any SKU not
# carrying one of these is treated as a manual storage label, not a card SKU.
MANAGED_SKU_PREFIXES = ("PKMN-", "MTG-")


def is_managed_sku(sku: str | None) -> bool:
    """True when the SKU is one of our generated card SKUs (not a storage label)."""
    return bool(sku) and sku.startswith(MANAGED_SKU_PREFIXES)


def sku_body(sku: str) -> str:
    """The '{card_id}-{condition}-{timestamp}' body after the managed prefix."""
    for prefix in MANAGED_SKU_PREFIXES:
        if sku.startswith(prefix):
            return sku[len(prefix) :]
    return sku


_TITLE_CONDITION_PATTERNS = [
    (re.compile(r"\b(?:Near Mint|NM)\b", re.IGNORECASE), "NM"),
    (re.compile(r"\b(?:Lightly Played|LP)\b", re.IGNORECASE), "LP"),
    (re.compile(r"\b(?:Moderately Played|MP)\b", re.IGNORECASE), "MP"),
    (re.compile(r"\b(?:Heavily Played|HP)\b", re.IGNORECASE), "HP"),
    (re.compile(r"\b(?:Damaged|DMG)\b", re.IGNORECASE), "DMG"),
]


def _resolve_condition(item: dict, inv_lookup: dict[str, dict]) -> str:
    """Determine card condition from eBay descriptor, inventory DB, SKU, or title. Defaults to NM."""
    cached = item.get("resolved_condition", "")
    if cached in _KNOWN_CONDITIONS:
        return cached

    item_id = item.get("item_id", "")
    inv = inv_lookup.get(item_id)
    if inv and inv.get("condition") in _KNOWN_CONDITIONS:
        return inv["condition"]

    sku = item.get("sku", "")
    if is_managed_sku(sku):
        parts = sku_body(sku).rsplit("-", 2)
        if len(parts) >= 3 and parts[1] in _KNOWN_CONDITIONS:
            return parts[1]

    title = item.get("title", "")
    for pattern, cond in _TITLE_CONDITION_PATTERNS:
        if pattern.search(title):
            return cond

    return "NM"


def resolve_condition_trusted(item: dict, inv_lookup: dict[str, dict]) -> tuple[str, bool]:
    """Condition plus whether it came from a real source.

    Same source order as ``_resolve_condition`` (cached descriptor → inventory DB →
    SKU → title) but returns ``("", False)`` when nothing is known instead of the bare
    ``"NM"`` default. Callers that rewrite a title must omit the condition rather than
    assert a possibly-wrong "NM" — leaving the original untouched is safer than
    contradicting it.
    """
    cached = item.get("resolved_condition", "")
    if cached in _KNOWN_CONDITIONS:
        return cached, True

    item_id = item.get("item_id", "")
    inv = inv_lookup.get(item_id)
    if inv and inv.get("condition") in _KNOWN_CONDITIONS:
        return inv["condition"], True

    sku = item.get("sku", "")
    if is_managed_sku(sku):
        parts = sku_body(sku).rsplit("-", 2)
        if len(parts) >= 3 and parts[1] in _KNOWN_CONDITIONS:
            return parts[1], True

    title = item.get("title", "")
    for pattern, cond in _TITLE_CONDITION_PATTERNS:
        if pattern.search(title):
            return cond, True

    return "", False


# eBay's CCG ungraded condition descriptor (name 40001) has no "Damaged" tier — DMG
# and HP both encode as Poor (400017), so the descriptor alone cannot distinguish them.
_DESCRIPTOR_AMBIGUOUS = {"HP", "DMG"}


def _inventory_condition(item: dict, inv_lookup: dict[str, dict]) -> str:
    """Seller-assigned condition from the local inventory DB (authoritative), or ''."""
    inv = inv_lookup.get(item.get("item_id", "")) if inv_lookup else None
    c = (inv.get("condition") or "").upper() if inv else ""
    return c if c in _KNOWN_CONDITIONS else ""


def actual_condition(item: dict, inv_lookup: dict[str, dict]) -> str:
    """Real condition (NM/LP/MP/HP/DMG): inventory DB first, eBay descriptor fallback."""
    inv = _inventory_condition(item, inv_lookup)
    if inv:
        return inv
    resolved = (item.get("resolved_condition") or "").upper()
    return resolved if resolved in _KNOWN_CONDITIONS else ""


def title_condition_verdict(title_cond: str, item: dict, inv_lookup: dict[str, dict]) -> bool | None:
    """Compare a title's condition against the card's actual condition.

    Returns True (match), False (real mismatch), or None (can't tell). title_cond is the
    uppercase code parsed from the title (NM/LP/MP/HP/DMG). Because the eBay descriptor
    collapses HP and DMG into one tier, a descriptor-only disagreement between those two
    is treated as unknowable (None) rather than a mismatch.
    """
    if not title_cond:
        return None
    actual = actual_condition(item, inv_lookup)
    if not actual:
        return None
    if title_cond == actual:
        return True
    # Descriptor-only (no inventory record): HP↔DMG is unknowable, don't flag.
    if not _inventory_condition(item, inv_lookup) and {title_cond, actual} <= _DESCRIPTOR_AMBIGUOUS:
        return None
    return False
