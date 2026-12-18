"""Detect retail-store-exclusive card variants.

TCGPlayer lists some cards as store-channel exclusives (GameStop, EB Games,
Pokémon Center, Costco, …).  These are near-identical reprints of a normal
promo — same name, number, set, finish and artwork — but carry their own
product and a frequently inflated, thin-data price.  When a listing or scan is
ambiguous and does not name the store, the matcher should prefer the normal
(non-exclusive) variant.

The only reliable in-DB marker is the ``{store}-exclusive`` token in the
``tcgplayer_url`` slug, e.g. ``…teal-mask-ogerpon-cosmos-holo-gamestop-exclusive``.
This is deliberately distinct from the legitimate ``ble`` "Blister Exclusives"
cosmos-holo twins, whose slugs end in ``…-cosmos-holo`` and are NOT flagged.
"""

from __future__ import annotations

import re

# Retail store-channel exclusives only. Matches the store token immediately
# followed by "-exclusive" (a prefix match, so "eb-games-exclusive-apac" hits).
_STORE_EXCLUSIVE_RE = re.compile(
    r"(gamestop|eb-games|pokemon-center|costco|best-buy|toys-?r-?us|"
    r"sam-?s-club|target|walmart|fossil-museum)-exclusive",
    re.IGNORECASE,
)

# Map each canonical store token to a pattern that recognises the store written
# in prose in an eBay title ("GameStop", "EB Games", "Pokémon Center", …).
_STORE_TITLE_PATTERNS: dict[str, re.Pattern] = {
    "gamestop": re.compile(r"\bgame\s*stop\b", re.IGNORECASE),
    "eb-games": re.compile(r"\beb\s*games\b", re.IGNORECASE),
    "pokemon-center": re.compile(r"\bpok[eé]mon\s*cen(?:ter|tre)\b", re.IGNORECASE),
    "costco": re.compile(r"\bcostco\b", re.IGNORECASE),
    "best-buy": re.compile(r"\bbest\s*buy\b", re.IGNORECASE),
    "toys-r-us": re.compile(r"\btoys\s*r\s*us\b", re.IGNORECASE),
    "sam-s-club": re.compile(r"\bsam'?s\s*club\b", re.IGNORECASE),
    "target": re.compile(r"\btarget\b", re.IGNORECASE),
    "walmart": re.compile(r"\bwal\s*mart\b", re.IGNORECASE),
    "fossil-museum": re.compile(r"\bfossil\s*museum\b", re.IGNORECASE),
}


def is_store_exclusive_url(url: str | None) -> bool:
    """True if the tcgplayer_url marks a retail-store-channel exclusive."""
    return bool(url and _STORE_EXCLUSIVE_RE.search(url))


def store_name_from_url(url: str | None) -> str | None:
    """Return the canonical store token (e.g. "gamestop") for an exclusive url."""
    if not url:
        return None
    m = _STORE_EXCLUSIVE_RE.search(url)
    return m.group(1).lower() if m else None


def title_mentions_store(title: str | None, store_token: str | None) -> bool:
    """True if the listing title names the given store (the de-demotion escape)."""
    if not title or not store_token:
        return False
    pattern = _STORE_TITLE_PATTERNS.get(store_token.lower())
    return bool(pattern and pattern.search(title))
