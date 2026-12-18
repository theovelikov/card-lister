"""Set-name resolution: aliases, normalization, and title-to-set parsing."""

from __future__ import annotations

import re
from functools import lru_cache

from app.db.database import get_connection as get_card_connection
from app.services.card_matching.lookups import _build_ptcgo_lookup, _build_set_name_list

_SET_PREFIX_RE = re.compile(r"^(?:SV\d{0,2}|SVE|ME\d{2}|SM\d{1,2}[a-z]?|S\d{1,2}[a-z]?):\s*", re.IGNORECASE)
_SET_SUFFIX_RE = re.compile(r"\s+STAMP$", re.IGNORECASE)

# Uppercase tokens that look like a PTCGO set code but are conditions / grades /
# rarities / variants — never treat these as a set.
_NON_SET_CODES = frozenset(
    {
        "NM",
        "LP",
        "MP",
        "HP",
        "DMG",
        "VG",
        "GD",
        "EX",
        "GX",
        "VMAX",
        "VSTAR",
        "SIR",
        "AR",
        "SR",
        "UR",
        "HR",
        "RR",
        "ACE",
        "FA",
        "PSA",
        "CGC",
        "BGS",
        "TAG",
    }
)

# Title text -> canonical set name overrides for cases the DB substring match
# misses (accents, spacing).
_SET_FROM_TITLE_ALIASES: tuple[tuple[str, str], ...] = (
    ("pokémon go", "Pokémon GO"),
    ("pokemon go", "Pokémon GO"),
)


@lru_cache(maxsize=1)
def _set_resolution_tables() -> tuple[tuple[tuple[str, str], ...], dict[str, str]]:
    """Cached ((canonical, lowercased) set names longest-first, PTCGO code->set).

    The cards DB is static at runtime, so build once and reuse across all
    title-resolution calls.
    """
    with get_card_connection() as conn:
        names = _build_set_name_list(conn)  # already sorted longest-first
        ptcgo = _build_ptcgo_lookup(conn)
    sets_l = tuple((s, s.lower()) for s in names)
    code_map = {code: vals[0] for code, vals in ptcgo.items() if vals}
    return sets_l, code_map


def resolve_set_from_title(title: str | None) -> str | None:
    """Best-effort canonical set name parsed from an eBay listing title.

    Recovers the set for sold/ended listings that have dropped out of the active
    inventory cache (the dominant source of "Unknown" in the Revenue-by-segment
    chart). Order: alias -> known set-name substring (longest first) -> PTCGO set
    code. Returns None when nothing matches confidently (e.g. sealed lots).
    """
    if not title:
        return None
    tl = title.lower()
    for needle, canon in _SET_FROM_TITLE_ALIASES:
        if needle in tl:
            return canon
    sets_l, code_map = _set_resolution_tables()
    for canon, low in sets_l:
        if len(low) >= 3 and low in tl:
            return canon
    for m in re.finditer(r"\b([A-Z]{2,4})\b", title):
        code = m.group(1)
        if code not in _NON_SET_CODES and code in code_map:
            return code_map[code]
    return None


_SET_NAME_ALIASES: dict[str, str] = {
    "Pokemon GO": "Pokémon GO",
    "Pokemon GO Stamp": "Pokémon GO",
    "Pokemon Go Stamp": "Pokémon GO",
    "Trick or Trade 2023": "Trick or Trade BOOster Bundle 2023",
    "Trick Or Trade 2023": "Trick or Trade BOOster Bundle 2023",
    "Trick or Trade BOOster 2023": "Trick or Trade BOOster Bundle 2023",
    "Trick or Trade BOOster 2024": "Trick or Trade BOOster Bundle 2024",
    "Trick or Trade 2024": "Trick or Trade BOOster Bundle 2024",
    "Scarlet & Violet Base Set": "Scarlet & Violet",
    "SM Base Set": "Sun & Moon",
    "25th Anniversary": "25th Anniversary Collection",
    "Sword & Shield Promo": "SWSH Black Star Promos",
    "McDonald's Collection 2023": "McDonald's Promos 2023",
    "McDonald's Collection 2024": "McDonald's Promos 2024",
}

_HS_PREFIX_RE = re.compile(r"^HS([A-Z])", re.IGNORECASE)
_MCDONALDS_RE = re.compile(r"^McDonald's(?:\s+(?:Collection|Promos?))?\s+(\d{4})$")


def _normalize_set_name(raw: str) -> str:
    if raw in _SET_NAME_ALIASES:
        return _SET_NAME_ALIASES[raw]
    name = _SET_PREFIX_RE.sub("", raw)
    name = _SET_SUFFIX_RE.sub("", name)
    name = name.strip()
    if name in _SET_NAME_ALIASES:
        return _SET_NAME_ALIASES[name]
    m = _HS_PREFIX_RE.match(name)
    if m:
        name = "HS—" + name[2:]
    m = _MCDONALDS_RE.match(name)
    if m:
        year = m.group(1)
        if int(year) >= 2023:
            name = f"McDonald's Promos {year}"
        else:
            name = f"McDonald's Collection {year}"
    return name


def _resolve_set_candidates(set_part: str, ptcgo_lookup: dict[str, list[str]] | None) -> list[str]:
    candidates = [set_part, _normalize_set_name(set_part)]
    if ptcgo_lookup:
        for resolved in ptcgo_lookup.get(set_part.upper(), []):
            if resolved not in candidates:
                candidates.append(resolved)
    return candidates
