"""Shared utilities for extracting structured fields from listing titles.

All title-parsing logic lives here so that inventory persistence, cache
analysis, and order sync share one source of truth.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

FILLER_WORDS = frozenset(
    {
        "pokemon",
        "pokémon",
        "card",
        "cards",
        "tcg",
        "holo",
        "reverse",
        "near",
        "mint",
        "nm",
        "lp",
        "mp",
        "hp",
        "dmg",
        "double",
        "rare",
        "ultra",
        "common",
        "uncommon",
        "japanese",
        "english",
        "promo",
        "the",
        "a",
        "an",
        "ex",
        "gx",
        "vmax",
        "vstar",
        "v",
        "normal",
        "basic",
        "or",
        "better",
    }
)

NON_NAME_WORDS = frozenset(
    {
        "pokemon",
        "pokémon",
        "card",
        "cards",
        "tcg",
        "holo",
        "reverse",
        "near",
        "mint",
        "nm",
        "lp",
        "mp",
        "hp",
        "dmg",
        "rare",
        "double",
        "ultra",
        "common",
        "uncommon",
        "japanese",
        "english",
        "promo",
        "the",
        "a",
        "an",
        "r",
        "sv",
        "ex",
        "gx",
        "vmax",
        "vstar",
        "v",
        "basic",
    }
)

CONDITIONS = [
    ("near mint", "nm"),
    ("nm", "nm"),
    ("lightly played", "lp"),
    ("lp", "lp"),
    ("moderately played", "mp"),
    ("mp", "mp"),
    ("heavily played", "hp"),
    ("hp", "hp"),
    ("damaged", "dmg"),
    ("dmg", "dmg"),
]

BALL_STAMPS = [
    "friend ball",
    "master ball",
    "quick ball",
    "great ball",
    "ultra ball",
    "repeat ball",
    "heavy ball",
    "level ball",
    "timer ball",
    "premier ball",
    "luxury ball",
    "dream ball",
    "beast ball",
    "love ball",
    "dusk ball",
    "nest ball",
    "moon ball",
    "lure ball",
    "dive ball",
    "heal ball",
    "net ball",
    "poke ball",
    "pokeball",
    "masterball",
]
BALL_STAMPS.sort(key=len, reverse=True)

REVERSE_STAMPS = [
    "energy symbol",
    "darkness energy",
    "darkeness energy",
    "psychic energy",
    "fighting energy",
    "lightning energy",
    "fire energy",
    "water energy",
    "grass energy",
    "metal energy",
    "fairy energy",
    "team rocket",
]
REVERSE_STAMPS.sort(key=len, reverse=True)


def _build_finish_patterns() -> list[tuple[str, str]]:
    """Generate finish patterns from BALL_STAMPS and REVERSE_STAMPS lists."""
    patterns: list[tuple[str, str]] = []
    all_stamps = [(s, s.title()) for s in BALL_STAMPS + REVERSE_STAMPS]
    for lower, titled in all_stamps:
        patterns.append((f"{lower} reverse holo", f"{titled} Reverse Holo"))
    for lower, titled in all_stamps:
        patterns.append((f"{lower} holo", f"{titled} Holo"))
    patterns.append(("cosmos reverse holo", "Cosmos Reverse Holo"))
    patterns.append(("cosmos holo", "Cosmos Holo"))
    patterns.append(("cracked ice holo", "Cracked Ice Holo"))
    patterns.append(("1st edition holo", "1st Edition Holo"))
    patterns.append(("1st edition normal", "1st Edition Normal"))
    patterns.append(("reverse holo", "Reverse Holo"))
    for lower, titled in all_stamps:
        patterns.append((f"{lower} reverse", f"{titled} Reverse Holo"))
    patterns.append(("cosmos reverse", "Cosmos Reverse Holo"))
    patterns.append(("cosmos", "Cosmos Holo"))
    patterns.append(("cracked ice", "Cracked Ice Holo"))
    seen: set[str] = set()
    deduped: list[tuple[str, str]] = []
    for p, f in patterns:
        if p not in seen:
            seen.add(p)
            deduped.append((p, f))
    return deduped


_FINISH_PATTERNS = _build_finish_patterns()

_STAMP_HOLO_RE = re.compile(r"([\w][\w\s]*?)\s+stamp(?:ed)?\s+holo", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Extraction functions
# ---------------------------------------------------------------------------


def extract_finish(text: str) -> str:
    """Extract a finish keyword from arbitrary text. Returns Title Case."""
    t = text.lower()
    for pattern, finish in _FINISH_PATTERNS:
        if pattern in t:
            if finish == "Cosmos Holo" and "reverse holo" in t:
                return "Cosmos Reverse Holo"
            return finish
    stamp_m = _STAMP_HOLO_RE.search(text)
    if stamp_m:
        stamp_name = stamp_m.group(1).strip()
        return f"{stamp_name} Stamped Holo"
    if "holo" in t.split() or "holofoil" in t or "holographic" in t:
        return "Holo"
    if "reverse" in t.split():
        return "Reverse Holo"
    return ""


def extract_finish_key(title: str) -> str:
    """Extract finish as a lowercase grouping key for cache analysis.

    Uses ``extract_finish`` so that stamp-specific patterns (Poke Ball Holo,
    Energy Symbol Reverse Holo, etc.) produce distinct keys instead of
    collapsing into a generic ``holo``.
    """
    finish = extract_finish(title)
    if not finish:
        return "normal"
    return re.sub(r"\s+", "_", finish.lower())


def extract_card_number(title: str) -> str | None:
    """Extract a card number pattern like '056/094' from a title.

    Normalizes to zero-padded format for consistent grouping.
    """
    m = re.search(r"\b(\d{1,4})\s*/\s*(\d{1,4})\b", title)
    if m:
        num, denom = int(m.group(1)), int(m.group(2))
        w = max(len(m.group(1)), len(m.group(2)), 3)
        return f"{num:0{w}d}/{denom:0{w}d}"
    return None


def extract_pokemon_name(title: str) -> str | None:
    """Extract the Pokemon card name from a listing title.

    Grabs everything before the first structural delimiter: `` - ``,
    a card-number pattern (``012/131``), or a parenthetical like ``(NM)``.
    """
    parts = re.split(
        r"\s+-\s+|\b\d{1,4}\s*/\s*\d{1,4}\b|\(|\b(?:Rare|Uncommon|Common|SV:)\b",
        title,
        maxsplit=1,
    )
    candidate = parts[0].strip() if parts else ""
    if not candidate:
        return None
    cleaned = re.sub(r"[^a-z0-9\s]", "", candidate.lower()).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    words = cleaned.split()
    while words and (words[-1] in NON_NAME_WORDS or words[-1].isdigit()):
        words.pop()
    # A leading "Pokemon" is brand filler, not part of the card name —
    # "Pokemon Nidoking" must bucket with "Nidoking".
    while words and words[0] in ("pokemon", "pokémon"):
        words.pop(0)
    if not words:
        return None
    return " ".join(words)


def extract_stamp(title: str) -> str:
    t = title.lower()
    for stamp in BALL_STAMPS:
        if stamp in t:
            return stamp
    if "reverse" in t:
        for stamp in REVERSE_STAMPS:
            if stamp in t:
                return stamp
    if "stamped" in t:
        return "stamped"
    return ""


def extract_variant(title: str) -> str:
    parts = re.split(r"\s+-\s+|\b\d{1,4}\s*/\s*\d{1,4}\b|\(", title, maxsplit=1)
    candidate = parts[0].strip().lower() if parts else ""
    words = candidate.split()
    if not words:
        return ""
    for variant in ("vstar", "vmax"):
        if variant in words:
            return variant
    for variant in ("ex", "gx"):
        if variant in words:
            return variant
    if "v" in words:
        return "v"
    return ""


def extract_condition(title: str) -> str:
    t = title.lower()
    for paren in re.findall(r"\(([^)]+)\)", t):
        p = paren.strip()
        for label, code in CONDITIONS:
            if p == label:
                return code
    for label, code in CONDITIONS:
        if f" {label} " in f" {t} ":
            return code
    return ""


def extract_language(title: str) -> str:
    t = title.lower()
    if re.search(r"\[(?:jpn|ja|japanese)\]|\bjapanese\b", t):
        return "jpn"
    if re.search(r"\[(?:ch|chn|chinese)\]|\bchinese\b", t):
        return "ch"
    if re.search(r"\[(?:eng|en|english)\]|\benglish\b", t):
        return "en"
    if re.search(r"\[(?:kor|ko|korean)\]|\bkorean\b", t):
        return "ko"
    if re.search(r"\[(?:fre|fr|french)\]|\bfrench\b", t):
        return "fr"
    if re.search(r"\[(?:ger|de|german)\]|\bgerman\b", t):
        return "de"
    if re.search(r"\[(?:ita|it|italian)\]|\bitalian\b", t):
        return "it"
    if re.search(r"\[(?:spa|es|spanish)\]|\bspanish\b", t):
        return "es"
    if re.search(r"\[(?:por|pt|portuguese)\]|\bportuguese\b", t):
        return "pt"
    if re.search(r"\[(?:rus|ru|russian)\]|\brussian\b", t):
        return "ru"
    return ""


def normalize_language(tag: str) -> str:
    """Map an extracted language tag to the app's canonical language code."""
    t = (tag or "").lower()
    if t in ("jpn", "ja", "japanese"):
        return "ja"
    if t in ("ch", "chn", "chinese"):
        return "ch"
    if t in ("ko", "kor", "korean"):
        return "ko"
    if t in ("fr", "fre", "french"):
        return "fr"
    if t in ("de", "ger", "german"):
        return "de"
    if t in ("it", "ita", "italian"):
        return "it"
    if t in ("es", "spa", "spanish"):
        return "es"
    if t in ("pt", "por", "portuguese"):
        return "pt"
    if t in ("ru", "rus", "russian"):
        return "ru"
    return "en"


def extract_year(title: str) -> str:
    m = re.search(r"\b(20[2-3]\d)\b", title)
    return m.group(1) if m else ""


_BARE_CONDITION_RE = re.compile(
    r"\b(Near Mint|NM|Lightly Played|LP|Moderately Played|MP|Heavily Played|HP|Damaged|DMG)\b",
    re.IGNORECASE,
)

_BARE_COND_MAP = {
    "near mint": "NM",
    "nm": "NM",
    "lightly played": "LP",
    "lp": "LP",
    "moderately played": "MP",
    "mp": "MP",
    "heavily played": "HP",
    "hp": "HP",
    "damaged": "DMG",
    "dmg": "DMG",
}


def parse_condition_finish(title: str) -> tuple[str, str]:
    """Extract condition and finish from a listing title.

    Handles both parenthesized format ``(NM) Holo`` and bare format
    ``Holo NM TCG``.
    """
    condition = ""
    finish = ""

    cond_match = re.search(r"\((\w+)\)", title)
    if cond_match:
        cond = cond_match.group(1).upper()
        if cond in ("NM", "LP", "MP", "HP", "DMG"):
            condition = cond
            after = title[cond_match.end() :].strip()
            if after:
                finish = extract_finish(after)
            return condition, finish

    bare = _BARE_CONDITION_RE.search(title)
    if bare:
        condition = _BARE_COND_MAP[bare.group(1).lower()]

    finish = extract_finish(title)
    return condition, finish
