"""Canonical language table — the single source of truth for card languages.

Language reaches the app three ways: the scan partition chosen at upload time
(only ``en``/``ja``/``ch`` have Pokemon card rows), the language attached to a
matched DB row, and a per-card override set in Review. Whatever the source, a
code lands here to become an eBay aspect value or a title tag.

The 3-letter title abbreviations are not arbitrary: ``title_parsing.extract_language``
parses ``[GER]``/``[SPA]``/``[FRE]``/``[ITA]``/``[POR]``/``[KOR]`` back out of a
title, so these tags round-trip through the reverse parser and the aspect audit.
The frontend mirrors this table in ``lib/constants.ts``; a test asserts the two
agree, because a mismatch means the title previewed differs from the one published.
"""

from __future__ import annotations

from functools import lru_cache

# code -> (eBay "Language" aspect value, title tag). English's tag is empty: an
# untagged title is English by convention and the tag would only burn characters.
LANGUAGES: dict[str, tuple[str, str]] = {
    "en": ("English", ""),
    "ja": ("Japanese", "JPN"),
    "ch": ("Chinese", "CHN"),
    "ko": ("Korean", "KOR"),
    "de": ("German", "GER"),
    "fr": ("French", "FRE"),
    "it": ("Italian", "ITA"),
    "es": ("Spanish", "SPA"),
    "pt": ("Portuguese", "POR"),
    "ru": ("Russian", "RUS"),
    # MTG-only: Scryfall splits Chinese into simplified/traditional printings.
    "zhs": ("Chinese (Simplified)", "CHS"),
    "zht": ("Chinese (Traditional)", "CHT"),
}

# Offered in the Review language picker. Ordered scan-supported first, then the
# rest alphabetically by label — the rare ones are picked deliberately, so the
# three you actually scan should not be buried among them.
SELECTABLE_LANGUAGES: tuple[str, ...] = (
    "en",
    "ja",
    "ch",
    "fr",
    "de",
    "it",
    "ko",
    "pt",
    "ru",
    "es",
)

# The only languages with a TCGplayer SKU catalog (see tcgplayer_export).
# Anything else prices off the English printing.
PRICED_LANGUAGES: frozenset[str] = frozenset({"en", "ja"})


def ebay_language_name(lang: str) -> str:
    """eBay 'Language' aspect value for a code. Unknown codes fall back to English."""
    entry = LANGUAGES.get(lang)
    return entry[0] if entry else "English"


def language_tag(lang: str) -> str:
    """Title tag for a code ("" for English). Unknown codes upper-case the code."""
    entry = LANGUAGES.get(lang)
    if entry:
        return entry[1]
    return (lang or "").upper()


def has_price_data(lang: str) -> bool:
    """Whether this language has its own TCGplayer price/SKU catalog."""
    return lang in PRICED_LANGUAGES


# Review lets a card be marked any language we sell in, but each game's catalog
# only publishes rows for some of them (Pokemon: en/ja/ch; MTG: Scryfall's list,
# which splits Chinese into simplified/traditional). Searching or identifying
# against a language with no rows silently returns nothing, so unstocked codes
# resolve to the nearest stocked one below.
_CATALOG_ALIASES: dict[str, tuple[str, ...]] = {
    "ch": ("zhs", "zht"),
    "zhs": ("ch",),
    "zht": ("ch",),
}


@lru_cache(maxsize=128)
def _catalog_has_language(game: str, language: str) -> bool:
    """Whether cards.db holds any *game* row in *language*. Cached: the answer
    only changes when a new catalog is imported, which restarts the process.

    An unreachable card DB answers "yes" so the caller passes the language
    through untouched rather than silently rewriting it to English.
    """
    import sqlite3

    from app.db.database import get_db

    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT 1 FROM cards WHERE game = ? AND language = ? LIMIT 1",
                (game, language),
            ).fetchone()
    except sqlite3.Error:
        return True
    return row is not None


def catalog_language(language: str | None, game: str = "pokemon") -> str:
    """Map a card's language onto one *game*'s catalog actually prints.

    A French Pokemon card has no French DB row — its printing is catalogued in
    English, which is also where its price comes from — so it falls back to
    English rather than searching a partition that holds nothing. A card marked
    Chinese resolves to MTG's simplified-Chinese rows, and vice versa.
    """
    lang = language or "en"
    if _catalog_has_language(game, lang):
        return lang
    for alias in _CATALOG_ALIASES.get(lang, ()):
        if _catalog_has_language(game, alias):
            return alias
    return "en"
