"""PSA 10/9/8 comp values for a slabbed card, from eBay active listings.

A listing title is reduced to a card-identity query (name + card number + set
words, grading noise stripped). Per grade, the Browse search for
``"<identity> PSA <g>"`` is filtered to titles naming exactly that PSA grade and
the same card number, and valued like the price audit values slabs: the
20th-percentile asking price times ``GRADED_ACTIVE_SOLD_FACTOR``, once at least
``MIN_GRADED_ACTIVE`` comps survive. Values are cached per identity+grade for
24h so re-scans spend no eBay calls on cards already priced.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

import httpx

from app.models.grader import Comps
from app.services.cache_store import JsonCacheFile
from app.services.ebay_constants import EBAY_CATEGORY_CCG_SINGLES
from app.services.ebay_pricing import _build_search_url, _low_percentile
from app.services.grader.ebay_source import EbayFetchError, search_items
from app.services.price_audit.graded import GRADED_ACTIVE_SOLD_FACTOR, MIN_GRADED_ACTIVE

logger = logging.getLogger(__name__)

_CACHE = JsonCacheFile("grader_comp_cache.json")
CACHE_TTL_S = 24 * 3600
COMP_FETCH_LIMIT = 50
_MAX_IDENTITY_WORDS = 8

_COMPANIES = r"PSA|BGS|CGC|SGC|TAG|ACE|HGA|GMA|Beckett"
# A grading company, optionally with its grade: "PSA 9", "psa-10", "BGS 9.5", "CGC".
_GRADER_RE = re.compile(rf"\b({_COMPANIES})(?![A-Za-z])(?:[\s-]*(\d{{1,2}}(?:\.\d)?)(?![\d.]))?", re.IGNORECASE)
# Right after a grade: a second grade ("PSA 9 10", "PSA 9/10", "9 & 10") or a PSA qualifier ("9 OC").
_AFTER_GRADE_RE = re.compile(
    r"\s*(?:(?:[&/,+]|and|or)?\s*\d{1,2}(?![\d/])|\(?(?:OC|MC|ST|PD|OF|MK)\)?(?![A-Za-z]))", re.IGNORECASE
)
_LOT_RE = re.compile(r"\b(?:lots?|bundle|set of|pick|choose|x\s?\d+|\d+\s?x|\d+\s?(?:cards|slabs))\b", re.IGNORECASE)
_FRACTION_RE = re.compile(r"(?<![\w.])([A-Z]{0,5})0*(\d{1,4})\s?/\s?[A-Z]{0,5}\d{1,4}\b", re.IGNORECASE)
_HASH_RE = re.compile(r"#\s?([A-Z]{0,5})0*(\d{1,4})\b", re.IGNORECASE)
_PREFIXED_RE = re.compile(r"\b([A-Z]{1,5})0*(\d{1,4})\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"^(?:19|20)\d\d$")
# Words that say nothing about which card it is (grading, filler, "Pokemon", English default).
_NOISE_TEXT = (
    "psa bgs cgc sgc gem gemmint mint mt nm nm-mt nmmt near pristine graded grade slab slabbed pop population cert "
    "certified authentic card cards tcg ccg pokemon pokémon english en the of and with a in new free shipping "
    "look read description investment"
)
_NOISE_WORDS = frozenset(_NOISE_TEXT.split())


@dataclass(frozen=True)
class Identity:
    """A card-identity search query, plus its card-number key (``"223"``, ``"SV49"``) if found."""

    query: str
    number: str | None


def _number_key(prefix: str, digits: str) -> str:
    return f"{prefix.upper()}{int(digits)}"


def _card_number(title: str) -> str | None:
    for pattern in (_FRACTION_RE, _HASH_RE, _PREFIXED_RE):
        m = pattern.search(title)
        if m:
            return _number_key(m.group(1), m.group(2))
    return None


def _strip_grading(title: str) -> str:
    return _GRADER_RE.sub(" ", title)


def identity_query(title: str) -> Identity:
    """Reduce a slab listing title to the card's identity: name + number + set words."""
    text = _strip_grading(title)
    number = _card_number(text)
    words: list[str] = []
    for raw in re.sub(r"[^\w/#'\-]+", " ", text).split():
        word = raw.strip("#'-_").replace("'", "")
        low = word.lower()
        if not word or low in _NOISE_WORDS or _YEAR_RE.match(word) or low in (w.lower() for w in words):
            continue
        if "-" in word and low not in _NOISE_WORDS:
            parts = [p for p in word.split("-") if p and p.lower() not in _NOISE_WORDS]
            word = " ".join(parts)
            if not word:
                continue
        words.append(word)
    kept = words[:_MAX_IDENTITY_WORDS]
    if number and not any(has_card_number(w, number) for w in kept):
        kept.append(next((w for w in words if has_card_number(w, number)), number))
    return Identity(" ".join(kept), number)


def is_lot(title: str) -> bool:
    return bool(_LOT_RE.search(title))


def is_exact_psa_grade(title: str, grade: str) -> bool:
    """Title names exactly one PSA grade, ``grade``, and no other grader, grade, qualifier or lot.

    "PSA 10" never matches a "PSA 1" query and "PSA 9" rejects "PSA 9.5",
    "PSA 9 10", "PSA 9 OC", "BGS 9 ... PSA quality" and "lot of 3 PSA 9"."""
    if is_lot(title):
        return False
    mentions = list(_GRADER_RE.finditer(title))
    if not mentions or any(m.group(1).upper() != "PSA" for m in mentions):
        return False
    graded = [m for m in mentions if m.group(2) is not None]
    if not graded:
        return False
    return all(m.group(2) == grade and not _AFTER_GRADE_RE.match(title, m.end()) for m in graded)


def has_card_number(title: str, number: str) -> bool:
    """Title carries card number ``number`` (a ``_number_key``), leading zeros and ``#`` allowed."""
    m = re.fullmatch(r"([A-Z]*)(\d+)", number)
    if m is None:
        return False
    prefix, digits = m.groups()
    pattern = rf"(?<![A-Za-z0-9.]){prefix}0*{digits}(?![\d.])"
    return re.search(pattern, _strip_grading(title), re.IGNORECASE) is not None


@dataclass(frozen=True)
class GradeComp:
    value: float | None
    count: int


def comp_value(prices: list[float]) -> float | None:
    """20th-percentile active price x the sold haircut; None below ``MIN_GRADED_ACTIVE`` comps."""
    if len(prices) < MIN_GRADED_ACTIVE:
        return None
    low = _low_percentile(prices, 0.20)
    return round(low * GRADED_ACTIVE_SOLD_FACTOR, 2) if low is not None else None


def grade_query(identity: Identity, grade: int) -> str:
    return f"{identity.query} PSA {grade}"


async def _fetch_grade_comp(client: httpx.AsyncClient, identity: Identity, grade: int) -> GradeComp:
    data = await search_items(
        client,
        {
            "q": grade_query(identity, grade),
            "category_ids": EBAY_CATEGORY_CCG_SINGLES,
            "limit": str(COMP_FETCH_LIMIT),
            "filter": "buyingOptions:{FIXED_PRICE},conditionIds:{2750},priceCurrency:USD",
        },
    )
    prices: list[float] = []
    for item in data.get("itemSummaries") or []:
        title = item.get("title") or ""
        if not is_exact_psa_grade(title, str(grade)):
            continue
        if identity.number and not has_card_number(title, identity.number):
            continue
        try:
            prices.append(float(item["price"]["value"]))
        except (KeyError, TypeError, ValueError):
            continue
    return GradeComp(comp_value(prices), len(prices))


async def grade_comp(client: httpx.AsyncClient, identity: Identity, grade: int) -> GradeComp:
    """One grade's comp, from the 24h cache or one Browse search. A failed search values None (uncached)."""
    key = f"{identity.query.lower()}|{identity.number or ''}|{grade}"
    entry = _CACHE.load({}).get(key)
    if entry and time.time() - entry.get("fetched_at", 0) < CACHE_TTL_S:
        return GradeComp(entry.get("value"), int(entry.get("count", 0)))
    try:
        comp = await _fetch_grade_comp(client, identity, grade)
    except EbayFetchError as exc:
        logger.warning("Grader comp search failed for %r PSA %s: %s", identity.query, grade, exc)
        return GradeComp(None, 0)
    cache = _CACHE.load({})
    cache[key] = {"value": comp.value, "count": comp.count, "fetched_at": time.time()}
    _CACHE.save(cache)
    return comp


async def compute_comps(client: httpx.AsyncClient, title: str) -> Comps:
    """PSA 10/9/8 comp values for the card in ``title``.

    The PSA 10 comp is fetched first; without one the listing can't be valued
    (EV needs v10), so the 9 and 8 searches are skipped to save eBay calls."""
    identity = identity_query(title)
    comps = {g: GradeComp(None, 0) for g in (10, 9, 8)}
    comps[10] = await grade_comp(client, identity, 10)
    if comps[10].value is not None:
        comps[9] = await grade_comp(client, identity, 9)
        comps[8] = await grade_comp(client, identity, 8)
    return Comps(
        v10=comps[10].value,
        v9=comps[9].value,
        v8=comps[8].value,
        v10_count=comps[10].count,
        v9_count=comps[9].count,
        v8_count=comps[8].count,
        v10_search_url=_build_search_url(grade_query(identity, 10)),
        v9_search_url=_build_search_url(grade_query(identity, 9)),
    )
