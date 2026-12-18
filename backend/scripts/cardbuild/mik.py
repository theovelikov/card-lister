"""Cryst's Card Database (tcg.mik.moe) roster helpers for the Simplified-Chinese sets.

The only zh catalog keyed by the number *printed on the card* rather than by
gallery position, which is what lets it adjudicate set membership at all —
positional pairing is what corrupted every Chinese set in this repo (see
scripts/fetch_gem_packs.py for the incident list).

Status-driven retry mirrors cardbuild/limitless.py — intentionally NOT
app/services/retry.py, whose sync helper is exception-driven with linear
backoff. Rosters are memoized for the life of the process: a build touches each
set several times and the API is a courtesy.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from scripts.cardbuild.image_hash import SESSION

MIK_API = "https://tcg.mik.moe/api/v3/card/product-detail"
MIK_IMAGE_BASE = "https://tcg.mik.moe/static/img"

# Our set ids are mik's set ids everywhere except the mainline 151 set.
_SET_ID_ALIASES = {"CS151C": "151C"}


def mik_set_id(set_id: str) -> str:
    """Translate one of our set ids into the id tcg.mik.moe files it under."""
    return _SET_ID_ALIASES.get(set_id, set_id)


@dataclass(frozen=True)
class MikCard:
    """One roster entry.

    ``card_index`` is the numerator printed on the card — "0702" in the Gem
    Packs, "152" in 151C — and is used verbatim in image URLs, so it is kept as
    the source string rather than parsed to an int.
    """

    card_index: str
    name_zh: str
    rarity: str | None
    card_type: str | None
    subtypes: tuple[str, ...]
    yoren_code: str | None
    name_en: str | None


def image_url(set_id: str, card_index: str) -> str:
    """The 300x419 Simplified-Chinese scan for one roster entry."""
    return f"{MIK_IMAGE_BASE}/{mik_set_id(set_id)}/{card_index}.png"


_ROSTERS: dict[str, list[MikCard]] = {}


def fetch_roster(set_id: str, max_retries: int = 3, *, timeout: int = 30) -> list[MikCard]:
    """The full card list for one set, in printed order.

    Memoized per process; treat the result as read-only. A short or rejected
    payload raises rather than returning what arrived: callers use the roster to
    decide which rows are real, so a partial answer would retire real cards.
    """
    cached = _ROSTERS.get(set_id)
    if cached is not None:
        return cached

    payload = {"setId": mik_set_id(set_id)}
    for attempt in range(max_retries):
        resp = SESSION.post(MIK_API, json=payload, timeout=timeout)
        if resp.status_code in (429, 503):
            wait = 2 ** (attempt + 1)
            print(f"  Rate limited ({resp.status_code}), waiting {wait}s...")
            time.sleep(wait)
            continue
        break
    resp.raise_for_status()

    body = resp.json()
    if body.get("code") != 200:
        raise RuntimeError(f"mik.moe rejected {set_id}: code={body.get('code')} msg={body.get('msg')!r}")

    data = body["data"]
    cards = data["cards"]
    if len(cards) != data["cardsNum"]:
        raise RuntimeError(f"mik.moe returned {len(cards)} of {data['cardsNum']} cards for {set_id}")

    roster = [
        MikCard(
            card_index=card["cardIndex"],
            name_zh=card["cardName"],
            rarity=card.get("rarity") or None,
            card_type=card.get("cardType") or None,
            subtypes=tuple(card.get("is") or ()),
            yoren_code=card.get("yorenCode") or None,
            name_en=card.get("nameEn") or None,
        )
        for card in cards
    ]
    _ROSTERS[set_id] = roster
    return roster


def series_sizes(roster: Iterable[MikCard]) -> dict[str, int]:
    """Cards per sub-series, keyed by the first two digits of ``card_index``.

    Gem Pack cards print "{index}/{size of that sub-series}", so the denominator
    is a property of the roster rather than of the set.
    """
    return dict(Counter(card.card_index[:2] for card in roster))


def printed_number(card_index: str, sizes: Mapping[str, int]) -> str:
    """The collector number printed on the card: "0702" -> "0702/07".

    Checked against every Gem Pack row already in cards.db — 795 numbers
    reproduced with zero mismatches. The lone exception is ch-CBB5C-101, a
    duplicated gallery image that never had a printed number and is retired.
    """
    return f"{card_index}/{sizes[card_index[:2]]:02d}"
