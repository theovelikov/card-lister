"""Magic: The Gathering identification path (phash candidates, OCR-arbitrated).

Modern MTG cards (M15 frame onward) carry a machine-readable collector info line
— set code, collector number, language — which is the only thing that separates
printings, because reprints reuse the artwork pixel for pixel. So the artwork
phash proposes and the info line disposes:

  1. phash search over the mtg (game, language) BK-trees proposes candidates;
  2. the info line is OCR'd, and its set code resolved to real set ids;
  3. candidates are reranked by how directly the OCR evidence names them — set
     code first, then the number/total pair, then a bare collector number;
  4. a direct (set, number) DB lookup is taken only when the artwork does not
     contradict it, because a misread digit lands on a real card of the same set;
  5. the bottom-left corner is checked for The List's planeswalker stamp, which
     is the only thing on the face separating a List reprint from the printing it
     copies — same art, same frame, same collector line, different product;
  6. a printing OCR could not confirm is flagged for review with its sibling
     printings attached, rather than reported as settled.

Neither signal is trusted alone: OCR of ~10px digits misreads often enough to
name the wrong card, and the phash cannot tell two printings of one artwork
apart. The Pokemon-specific guards (supertype/HP logic, energy reranking,
reprint-twin surfacing) are intentionally skipped for MTG.
"""

from __future__ import annotations

import logging
import threading
from functools import lru_cache

from PIL import Image

from app.db.database import get_connection
from app.models.card import Card, IdentificationResponse, IdentificationResult, SetVerification
from app.services.preprocessing import extract_card_from_scan

from .bktree import _hamming
from .hashing import MAX_SEARCH_DISTANCE, distance_to_confidence
from .mtg_list_stamp import has_list_stamp
from .mtg_ocr import _STAR_CHARS, _normalize_number, extract_info_line
from .pipeline import merge_strategy_results

logger = logging.getLogger(__name__)

# phash distance thresholds gating how strongly OCR + image agree.
_PHASH_CONFIRM_STRONG = 12
_PHASH_CONFIRM_WEAK = 22
# How much worse than the best candidate an OCR-picked card may look before the
# artwork is taken to contradict the OCR outright. Absolute thresholds are not
# enough on their own: a misread number lands on a real card of the same set, so
# it has to lose to the candidate the image actually resembles.
_PHASH_CONTRADICTION_MARGIN = 6
# A printing from the OCR'd set is preferred over an equally-good match from
# another set (The List, Jumpstart, later reprints all share the artwork).
_SET_MATCH_MARGIN = 6
# Cards from sets released before this year recur across many editions with the
# same artwork; a phash-only match there is unverifiable by image alone.
_PRE_MODERN_YEAR = 1998
# Candidates kept for OCR arbitration — deep enough that the correct printing is
# still in the pool when a wrong set's copy of the same artwork scores first.
_RERANK_POOL = 25
# A partial OCR read may recover the machine-readable set code but miss the much
# smaller collector number.  Only let that evidence move a visually close
# candidate; this prevents a stray three-letter OCR token from rescuing a bad
# image match.
_PARTIAL_INFO_MAX_PHASH_GAP = 8
# ...and never past the edge of the search radius. A candidate at or beyond
# MAX_SEARCH_DISTANCE scores 0% — it is in the pool only because the tree
# returned it, and no OCR evidence makes a card the scan does not resemble at
# all into the answer. A Time Spiral Remastered land whose set code misread as
# 'pca' promoted a combined-distance-25 Planechase card over the correct one at
# 16, and shipped it as the match at 0.0% confidence.
_PARTIAL_INFO_MAX_COMBINED = MAX_SEARCH_DISTANCE
# The stamp says which side of a List/original pair the scan is on, not which
# artwork it is, so it may only reorder candidates the image already supports.
_STAMP_MAX_PHASH_GAP = 8
# Below this the artwork is a credible match and the scan is upright; above it,
# the other three cardinal orientations are worth trying. Split cards defeat the
# ingest-time orientation pass outright — all of their text is sideways either
# way up, so its upright-vs-flipped word-confidence vote is a coin toss — and a
# 180°-off scan matches nothing but noise.
_ROTATION_RETRY_DISTANCE = 12
# How much a rotation has to improve the match before it is believed, rather
# than being one more equally-bad reading of an unmatchable scan.
_ROTATION_MIN_GAIN = 2

# The card extractor is built for one portrait card, and each half of a split
# card is itself card-shaped — so on those scans it happily returns half the
# card and every hash taken after it describes the wrong picture. Past this
# distance the crop is not to be trusted on its own, and the un-extracted scan
# gets its own say; it has to beat the crop by this margin to take over.
_EXTRACTION_DOUBT_DISTANCE = _ROTATION_RETRY_DISTANCE
_EXTRACTION_MIN_GAIN = 4

# Scryfall's id for The List, whose cards are numbered '<PRINTED SET>-<NUMBER>'.
_LIST_SET_ID = "plst"

# Glyph pairs Tesseract confuses at info-line resolution, used to repair a set
# code before it is looked up. Symmetric: 'EO1' -> 'E01', 'MIS' -> 'M15'.
_SET_CODE_CONFUSIONS: dict[str, str] = {
    "0": "ODQ",
    "1": "ILTJ",
    "2": "Z",
    "3": "SE",
    "4": "A",
    "5": "S",
    "6": "GE",
    "7": "TY",
    "8": "B",
    "9": "GQ",
    "A": "4",
    "B": "8",
    "D": "0O",
    "E": "F63",
    "F": "E",
    "G": "69C",
    "I": "1L",
    "J": "1",
    "L": "1I",
    "M": "N",
    "N": "M",
    "O": "0DQ",
    "Q": "0O9",
    "S": "53",
    "T": "17",
    "U": "V",
    "V": "U",
    "Y": "7",
    "Z": "2",
}

# Preference order for how many glyphs of an OCR token to treat as the set code.
_SET_CODE_LENGTH_RANK = {3: 0, 4: 1, 2: 2, 5: 3, 6: 4}
# Longest OCR token still allowed to overrule the set line's vote winner. A real
# code is three glyphs, and the noise that outvotes one is smeared rules text or
# an artist credit running to nine or ten — long enough that some trigram inside
# it is bound to name a set.
_SET_CODE_OVERRIDE_MAX_LEN = 6

_set_id_vocab: frozenset[str] | None = None
_set_printed_totals: dict[str, int] | None = None
_set_ids_by_total: dict[int, frozenset[str]] | None = None
_set_vocab_lock = threading.Lock()


def _mtg_set_ids() -> frozenset[str]:
    """All MTG set ids in the card DB, cached for the process lifetime."""
    global _set_id_vocab
    if _set_id_vocab is None:
        with _set_vocab_lock:
            if _set_id_vocab is None:
                conn = get_connection()
                try:
                    rows = conn.execute("SELECT DISTINCT lower(set_id) FROM cards WHERE game='mtg'").fetchall()
                finally:
                    conn.close()
                _set_id_vocab = frozenset(r[0] for r in rows if r[0])
    return _set_id_vocab


def _load_set_printed_totals() -> dict[str, int]:
    """Best available printed set total per MTG set id.

    Three sources, in descending order of trust:

    1. ``set_printed_total``, populated from Scryfall's ``printed_size`` — the
       denominator the cards actually print. Scryfall only records it for the
       169 sets where it differs from the card count, which is most of the
       modern sets whose cards carry an info line at all.
    2. The highest number of the set's *base* frame, for the sets Scryfall
       leaves blank. Time Spiral Remastered prints ``/289`` but holds 411 cards:
       1-289 in the 2015 frame and a 290-411 timeshifted sheet in the 1997 one.
       Taking the max over the whole set said 411, so no scan of a TSR card
       could ever corroborate its own printed total.
    3. The highest number in the set, as before.
    """
    conn = get_connection()
    try:
        stored = conn.execute(
            "SELECT lower(set_id), MAX(set_printed_total) FROM cards "
            "WHERE game='mtg' AND set_printed_total IS NOT NULL GROUP BY lower(set_id)"
        ).fetchall()
        by_frame = conn.execute(
            "SELECT lower(set_id), MIN(CAST(number AS INTEGER)), MAX(CAST(number AS INTEGER)) "
            "FROM cards WHERE game='mtg' AND language='en' AND CAST(number AS INTEGER) > 0 "
            "GROUP BY lower(set_id), frame"
        ).fetchall()
    finally:
        conn.close()

    # Per set: the frame holding the lowest-numbered card is the base sheet; any
    # other frame in the set is a bonus sheet numbered past the printed total.
    base: dict[str, tuple[int, int]] = {}
    overall: dict[str, int] = {}
    for set_id, low, high in by_frame:
        if not set_id or not high:
            continue
        overall[set_id] = max(overall.get(set_id, 0), high)
        if set_id not in base or low < base[set_id][0]:
            base[set_id] = (low, high)

    totals = {sid: high for sid, (_low, high) in base.items()}
    for sid, high in overall.items():
        totals.setdefault(sid, high)
    totals.update({r[0]: r[1] for r in stored if r[0] and r[1]})
    return totals


def _printed_totals() -> dict[str, int]:
    """The printed total per set id, loaded once for the process lifetime."""
    global _set_printed_totals
    if _set_printed_totals is None:
        with _set_vocab_lock:
            if _set_printed_totals is None:
                _set_printed_totals = _load_set_printed_totals()
    return _set_printed_totals


def _set_printed_total(set_id: str) -> int | None:
    """The set total a card of this set prints.

    Cards from before the M15 frame carry no set code — their only machine
    readable identity is the ``number/total`` printed in the copyright line, so
    the total is what tells Duel Decks: Elves vs Goblins from Eternal Masters.
    """
    return _printed_totals().get(set_id.lower())


def _set_ids_printing_total(total: int | None) -> set[str]:
    """Every set whose cards print ``total`` as their denominator.

    The inverse of :func:`_set_printed_total`, and the only way to scope a
    search for a pre-M15 card: those frames print no set code, so the copyright
    line's total is all there is to name the edition. It narrows hard — five
    sets print ``/274`` out of nine hundred — which is what makes searching all
    of them affordable.
    """
    global _set_ids_by_total
    if _set_ids_by_total is None:
        # Built before the lock is taken, not inside it: _printed_totals() takes
        # the same non-reentrant lock, and two threads inverting one dict is
        # cheaper than the deadlock the tidier-looking nesting would cause.
        index: dict[int, set[str]] = {}
        for set_id, printed in _printed_totals().items():
            index.setdefault(printed, set()).add(set_id)
        with _set_vocab_lock:
            _set_ids_by_total = {t: frozenset(s) for t, s in index.items()}
    return set(_set_ids_by_total.get(total, ())) if total else set()


def _confusion_repairs(token: str) -> list[tuple[str, int]]:
    """``token`` plus every one- and two-glyph OCR-confusion repair, with cost."""
    out: list[tuple[str, int]] = [(token, 0)]
    one_off: list[str] = []
    for i, ch in enumerate(token):
        for alt in _SET_CODE_CONFUSIONS.get(ch, ""):
            one_off.append(token[:i] + alt + token[i + 1 :])
    out.extend((t, 1) for t in one_off)
    for candidate in one_off:
        for i, ch in enumerate(candidate):
            for alt in _SET_CODE_CONFUSIONS.get(ch, ""):
                out.append((candidate[:i] + alt + candidate[i + 1 :], 2))
    return out


def _ocr_total(info: dict | None) -> int | None:
    """The set total the OCR read out of the info line, if a set prints it.

    The denominator is the weakest thing on a pre-M15 copyright line: Sixth
    Edition's '/350' comes back as 390, 720 or 920 depending on the variant, and
    every one of those is a number no Magic set has ever printed. A total is only
    ever used to name an edition — to scope a search, to restore a clipped set
    code, to corroborate a printing — so one that names no edition is not a
    weaker signal than nothing, it is nothing, and reporting it as 'scanned
    204/720' tells a reviewer the wrong thing about what was read.
    """
    total = (info or {}).get("total")
    if not total or not str(total).isdigit():
        return None
    return int(total) if _set_ids_printing_total(int(total)) else None


def _restore_clipped_set_code(token: str, printed_total: int | None) -> str | None:
    """The three-glyph set code a two-glyph OCR token is the tail of, if unique.

    Card extraction clips the info line's left edge, and what it takes it takes
    from both lines at once: 'VOW • EN' reaches OCR as 'OW EN' directly above
    '224/277' read as '24/277'. A leading glyph is gone rather than mangled, so
    no substitution repair reaches it, and simply prepending a free letter is a
    guess across the whole alphabet — 'OW' alone could be any of six sets.

    The printed total is what settles it: of the sets whose code ends in 'ow',
    only Crimson Vow prints '/277'. With no total, or with the total naming more
    than one such set, this returns None rather than guessing.
    """
    if printed_total is None or len(token) != 2 or not token.isalpha():
        return None
    hits = {
        sid
        for sid in _mtg_set_ids()
        if len(sid) == 3 and sid.endswith(token) and _set_printed_total(sid) == printed_total
    }
    return next(iter(hits)) if len(hits) == 1 else None


def _resolve_set_ids(set_code: str | None, printed_total: int | None = None) -> set[str]:
    """Resolve a printed set code to the DB set ids it could name.

    The printed code and the Scryfall set id diverge in four ways, all handled
    here: promos print the parent code (``DFT`` for ``pdft``/``tdft``); OCR
    mangles glyphs (``EO1`` for ``E01``); the general OCR pass glues the
    previous line's rarity letter onto the front (``CCXLN``); and card
    extraction clips the leading glyph off entirely (``OW`` for ``VOW``), which
    only *printed_total* can restore. Returns an empty set when nothing
    resolves, which leaves the search unfiltered.
    """
    return _resolve_set_ids_scored(set_code, printed_total)[1]


def _resolve_set_ids_scored(set_code: str | None, printed_total: int | None = None) -> tuple[tuple, set[str]]:
    """:func:`_resolve_set_ids` plus how good the winning resolution was.

    The key sorts ascending, best first. It is what lets one OCR read of the
    set line be preferred over another: 'LCI' resolving exactly beats a
    ten-glyph artist credit that only reaches a set through a repaired glyph in
    a window buried in its middle, however many binarisations agreed on it.
    """
    unresolved = ((9, 9, True, True), set())
    if not set_code:
        return unresolved
    vocab = _mtg_set_ids()
    token = set_code.upper()
    # Printed set codes are at least three glyphs; a two-glyph window out of a
    # longer token matches noise ('205UOE' -> the 'p05' promo set). A token that
    # is *only* two glyphs is a different thing: this scanner's card extraction
    # clips the info line's left edge, so 'TSR • EN' reaches OCR as 'SR • EN' on
    # a good fraction of a box. Those must still resolve — but exactly, because
    # at two glyphs a single repaired letter can reach almost any set ('GA' ->
    # 'ca' -> 'pca' pulled Planechase Anthology in on a Time Spiral scan).
    shortest = 2 if len(token) <= 2 else 3
    windows = {token[i:j] for i in range(len(token)) for j in range(i + shortest, min(len(token), i + 6) + 1)}

    best_key: tuple | None = None
    best_hits: set[str] = set()
    for window in windows:
        for repaired, cost in _confusion_repairs(window):
            if len(window) < 3 and cost:
                continue
            base = repaired.lower()
            hits = {sid for sid in (base, f"p{base}", f"t{base}") if sid in vocab}
            if not hits:
                continue
            # A set that exists only as a promo/token partition, reached by a
            # doubly-repaired token, is two guesses stacked on each other.
            if cost > 1 and base not in vocab:
                continue
            # Ranked by: printed codes are three glyphs far more often than any
            # other length; then fewest repaired glyphs; then a window sitting at
            # the end of the token (leading noise is the previous line's rarity
            # letter bleeding in); then a code naming a real set on its own
            # rather than only a p-/t- token set.
            key = (
                _SET_CODE_LENGTH_RANK.get(len(window), 9),
                cost,
                not token.endswith(window),
                base not in vocab,
            )
            if best_key is None or key < best_key:
                best_key, best_hits = key, hits

    if best_key is None:
        # Nothing in the token names a set even after repairs — the one reading
        # left is that its first glyph never reached OCR at all.
        base = _restore_clipped_set_code(token.lower(), printed_total)
        if base:
            hits = {sid for sid in (base, f"p{base}", f"t{base}") if sid in vocab}
            return ((_SET_CODE_LENGTH_RANK[3], 1, False, False), hits)
    return (best_key or unresolved[0], best_hits)


def _adopt_resolvable_set_code(info: dict | None) -> set[str]:
    """Resolve the OCR'd set line, preferring a read that names a real set.

    The set/lang line is decided by how many binarisations agree, which counts
    agreement but not meaning: a card's artist credit ('EN ♣ CHUCK LUKACS') can
    parse as a set/lang pair on more binarisations than the true 'LCI • EN'
    printed below it. Only the set vocabulary can tell those apart, and it lives
    here, so the winning read is re-picked from the OCR's ranked candidates and
    its language adopted with it, since a code read out of the artist line
    brings a bogus language along.

    The vote still owns the default. A challenger may only displace it if the
    challenger is short enough to *be* a set code: with this vocabulary almost
    any trigram resolves to something, so a ten-glyph blob of smeared rules text
    always contains a winning one. Letting those override cost a set-verified
    Smallpox its identity — 'EEEEESIEG' resolved to Legends at one repair and
    beat the genuine, merely truncated 'SR'.
    """
    if not info:
        return set()
    candidates = info.get("set_code_candidates") or [
        {"set_code": info.get("set_code"), "lang_code": info.get("lang_code")}
    ]
    total = _ocr_total(info)

    best_rank: tuple | None = None
    best: dict | None = None
    best_hits: set[str] = set()
    # Vote order breaks ties, so an equally clean read never loses its majority.
    for vote_rank, candidate in enumerate(candidates):
        code = candidate.get("set_code") or ""
        if vote_rank and len(code) > _SET_CODE_OVERRIDE_MAX_LEN:
            continue
        key, hits = _resolve_set_ids_scored(code, total)
        if not hits:
            continue
        rank = (key, vote_rank)
        if best_rank is None or rank < best_rank:
            best_rank, best, best_hits = rank, candidate, hits

    if best is None:
        return set()
    # Whether the winning read was a full three-glyph code needing no repair.
    # Anything less means the line's left edge was damaged, and the clip that
    # eats a set-code glyph eats the collector number's leading digit with it
    # (see _restore_clipped_set_code) — so this is what tells a line that can be
    # trusted whole from one whose halves each have to be argued for.
    length_rank, repairs = best_rank[0][0], best_rank[0][1]
    info["set_code_clean"] = length_rank == _SET_CODE_LENGTH_RANK[3] and repairs == 0
    info["set_code"] = best.get("set_code")
    info["lang_code"] = best.get("lang_code")
    sep = best.get("sep") or ""
    if sep:
        info["foil"] = any(c in _STAR_CHARS for c in sep)
    return best_hits


def _year(date_str: str | None) -> int | None:
    if not date_str:
        return None
    import re

    m = re.search(r"\b(\d{4})\b", date_str)
    return int(m.group(1)) if m else None


def _digits(s: str) -> str:
    """Leading/only digit run of a collector number ('268p' -> '268')."""
    import re

    m = re.search(r"\d+", s or "")
    return str(int(m.group(0))) if m else ""


def _reported_total(info: dict | None) -> str | None:
    """The denominator to show a reviewer: the one that named a set, or nothing."""
    total = _ocr_total(info)
    return str(total) if total is not None else None


def _is_copyright_solo(info: dict | None) -> bool:
    """Whether a copyright-line read came back without a usable denominator.

    Either because the card printed none — cards numbered past their set's
    printed total print the number by itself — or because the one it printed did
    not survive OCR (see :func:`_ocr_total`). Both leave the weakest read the
    line can yield: nothing beside the number says which edition it belongs to
    except the copyright year, so that year has to do the work the denominator
    does everywhere else.
    """
    return bool(info) and str(info.get("number_source") or "").startswith("copyright") and _ocr_total(info) is None


def _copyright_year_matches(card: Card, info: dict | None) -> bool:
    """Whether the card was printed in the year its copyright line was read as."""
    year = (info or {}).get("copyright_year")
    return bool(year) and _year(card.set_release_date) == int(year)


def _printed_set_ids(card: Card) -> set[str]:
    """The set ids this card's face can name.

    A List card reprints another set's card unchanged, so its face carries that
    set's code — 'XLN • EN' — while Scryfall files it under ``plst`` and records
    the origin in its collector number, ``XLN-217``.
    """
    ids = {card.set_id.lower()}
    if card.set_id.lower() == _LIST_SET_ID:
        prefix = (card.collector_number_raw or "").split("-")[0].strip().lower()
        if prefix:
            ids.add(prefix)
    return ids


def _printed_total(card: Card) -> int | None:
    """The set total the face prints — for a List card, the reprinted set's.

    The List's own collector numbers are ``SET-N`` strings, so it has no numeric
    total of its own; what a stamped card prints in its copyright line is the
    total of the set it reprints.
    """
    printed = _printed_set_ids(card) - {_LIST_SET_ID}
    return _set_printed_total(next(iter(printed), card.set_id))


def _printed_number(card: Card) -> str:
    """The collector number as printed on the face, not as Scryfall files it."""
    raw = card.collector_number_raw or card.number or ""
    if card.set_id.lower() == _LIST_SET_ID and "-" in raw:
        return raw.rsplit("-", 1)[1]
    return raw


@lru_cache(maxsize=8192)
def _list_twin_id(set_id: str, number: str, language: str) -> str | None:
    """The id of this printing's counterpart across The List, if it exists.

    Runs both ways: the List copy of an ordinary printing, and the ordinary
    printing a List card copies. Returns None when the DB has no such row, which
    is the normal case — The List only ever carried a few thousand cards.
    """
    if set_id == _LIST_SET_ID:
        prefix, _, suffix = number.partition("-")
        if not suffix:
            return None
        where, params = "lower(set_id)=? AND upper(collector_number_raw)=?", (prefix.lower(), suffix.upper())
    else:
        where, params = (
            "lower(set_id)=? AND upper(collector_number_raw)=?",
            (_LIST_SET_ID, f"{set_id}-{number}".upper()),
        )
    conn = get_connection()
    try:
        row = conn.execute(
            f"SELECT id FROM cards WHERE game='mtg' AND language=? AND {where} ORDER BY id LIMIT 1",
            (language, *params),
        ).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def _load_card(card_id: str) -> Card | None:
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
    finally:
        conn.close()
    return Card.from_row(dict(row)) if row else None


def _stamped_printing_id(card: Card, stamped: bool) -> str | None:
    """Id of the printing of this artwork that the stamp evidence supports.

    The card itself when it already sits on the right side of the List/original
    pair, its counterpart when it does not, and None when that counterpart is
    not in the DB — in which case the stamp cannot be honoured and the caller
    keeps what the image and OCR chose.
    """
    if (card.set_id.lower() == _LIST_SET_ID) == stamped:
        return card.id
    return _list_twin_id(card.set_id.lower(), card.collector_number_raw or card.number or "", card.language or "en")


def _stamped_printing(card: Card, stamped: bool) -> Card | None:
    """The card :func:`_stamped_printing_id` names, loaded."""
    card_id = _stamped_printing_id(card, stamped)
    if card_id is None:
        return None
    return card if card_id == card.id else _load_card(card_id)


def _ocr_numbers(info: dict) -> list[str]:
    """OCR'd collector numbers to try, best first, dropping unusable reads.

    A number the general OCR pass produced with letters glued to it ('wit7' for
    117) is dropped outright: its digit core names a real, different card in the
    same set, which is how a misread became a confident wrong match.
    """
    if info.get("number_suspect"):
        return []
    candidates = info.get("number_candidates") or []
    if not candidates and info.get("collector_number"):
        candidates = [info["collector_number"]]
    return [n for n in candidates if n]


def _lookup_by_info(info: dict, fallback_lang: str, set_ids: set[str] | None = None) -> Card | None:
    """Direct DB lookup of an MTG card by (set, collector number, language).

    Tolerant of the three ways the printed info line diverges from Scryfall:
      * promos print the parent set code (``DFT``) while Scryfall keys them
        ``pdft``/``tdft``, and OCR mangles the code — both are handled by
        :func:`_resolve_set_ids`;
      * promo/token collector numbers carry a letter suffix (``268p``, ``198s``)
        that the info line omits — so matching falls back to the digit core;
      * the number itself may have several plausible reads, tried in order.
    """
    # A bare copyright number is a reranking signal only. It names no set, so a
    # direct lookup would pair it with whatever set code the artwork noise on
    # these frames resolved to, and answer with a card nothing has looked at.
    numbers = [] if _is_copyright_solo(info) else _ocr_numbers(info)
    set_candidates = set_ids if set_ids is not None else _resolve_set_ids(info.get("set_code"))
    if not set_candidates or not numbers:
        return None
    lang = info.get("lang_code") or fallback_lang

    # The set printed on the card, as opposed to its p-/t- promo and token sets.
    base_set = min(set_candidates, key=len)

    placeholders = ",".join("?" for _ in set_candidates)
    conn = get_connection()
    try:
        rows = conn.execute(
            f"SELECT * FROM cards WHERE game='mtg' AND lower(set_id) IN ({placeholders})",
            tuple(sorted(set_candidates)),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return None

    scored = []
    for rank, number in enumerate(numbers):
        ocr_norm = _normalize_number(number)
        ocr_digits = _digits(number)
        for r in rows:
            raw = r["collector_number_raw"] or r["number"] or ""
            if _normalize_number(raw) == ocr_norm:
                match = 2
            elif ocr_digits and _digits(raw) == ocr_digits:
                match = 1
            else:
                continue
            # Rank: earlier OCR read; exact number over digit-core; a printing
            # with a reference image; requested language; the printed set over
            # its promo/token sets; front face before back face.
            #
            # The image comes before the language because most non-English
            # printings have no scan on Scryfall, and a printing with no image
            # can never be checked against the card in front of us — a misread
            # language code otherwise picks an unverifiable, unpriced row over
            # the English one the scan actually matches. A genuinely foreign
            # card still identifies; the reviewer sets its language, which is a
            # dropdown, rather than living with the wrong card.
            scored.append(
                (
                    rank,
                    -match,
                    r["phash"] is None,
                    r["language"] != lang,
                    r["set_id"].lower() != base_set,
                    r["id"].endswith("-b"),
                    r,
                )
            )
        # An earlier read outranks a later one whatever it matched, so once a
        # read has produced candidates the rest cannot change the outcome.
        if scored:
            break
    if not scored:
        return None
    scored.sort(key=lambda t: t[:6])
    return Card.from_row(dict(scored[0][6]))


def _phash_scored(engine, image: Image.Image, language: str, set_ids: set[str] | None):
    """Run standard + full-art phash strategies over the mtg trees; merged list."""
    strategies = []
    for name, crop_fn in (
        ("standard", engine._crop_artwork_standard),
        ("fullart", engine._crop_artwork_fullart),
    ):
        results, _ = engine._try_strategy(image, crop_fn, set_ids=set_ids, language=language, game="mtg")
        if results:
            strategies.append((name, results))
    if not strategies:
        return []
    scored, _best = merge_strategy_results(
        strategies,
        engine._card_set_ids,
        engine._card_variants,
        engine.CROSS_STRATEGY_WEIGHT,
        15,
    )
    return scored


def _merge_set_scoped(scored, set_scoped):
    """Fold a set-restricted search back into the global candidate list.

    The restricted hit only displaces the global best when the scan resembles it
    about as closely — a wrongly-read set code otherwise drags in a card the
    image does not support.
    """
    if not set_scoped:
        return scored
    best = set_scoped[0]
    if scored and best.main_distance > scored[0].main_distance + _SET_MATCH_MARGIN:
        return scored
    known = {s.card_id for s in scored}
    extra = [s for s in set_scoped if s.card_id not in known]
    return sorted([*scored, *extra], key=lambda s: s.combined_distance)


def _merge_total_scoped(engine, scored, info: dict | None, search_source: Image.Image, language: str):
    """Fold in the sets that print the OCR'd total, when none is represented yet.

    Read together the number and the total name one printing, but only the
    reranker can weigh that against the artwork — and it can only rerank what
    the search returned. So this puts the candidate in front of it; whether the
    scan actually looks like that printing stays :func:`_merge_set_scoped`'s
    call, on the same margin a read set code gets.
    """
    total = _ocr_total(info)
    if not total or not _ocr_numbers(info or {}):
        return scored
    total_set_ids = _set_ids_printing_total(total)
    if not total_set_ids or any(engine._card_set_ids.get(s.card_id) in total_set_ids for s in scored):
        return scored
    return _merge_set_scoped(scored, _phash_scored(engine, search_source, language, total_set_ids))


# PIL transpose names describe the pixel operation; the keys are the clockwise
# correction reported back to callers, matching the Pokemon path's convention.
_ROTATIONS = {
    90: Image.Transpose.ROTATE_270,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}


def _best_combined(scored) -> float:
    return scored[0].combined_distance if scored else float("inf")


def _phash_distance_to(engine, card_id: str, scored) -> int | None:
    """Best observed phash distance to card_id among the scored candidates."""
    for s in scored:
        if s.card_id == card_id:
            return s.main_distance
    return None


def _card_number_match(card: Card, numbers: list[str]) -> int:
    """How well a card's collector number matches the OCR'd reads.

    2 = the printed number itself, 1 = only its digit core, 0 = no match.  A List
    card is compared on the number its face shows (``IMA-86`` is printed 86),
    because OCR reads the face; which of the two printings the scan is stays a
    question for the stamp, not for the collector line they share.
    """
    raw = _printed_number(card)
    if not raw or not numbers:
        return 0
    if _normalize_number(raw) in numbers:
        return 2
    core = _digits(raw)
    return 1 if core and core in numbers else 0


def _pair_names_printing(card: Card, info: dict | None) -> bool:
    """Whether one ``number/total`` pair that was read is this printing's own.

    Read together the two halves name an edition, and they have to be checked
    together. The copyright line degrades a denominator far more readily than a
    numerator — Sixth Edition's '204/350' comes back as 204 over 390, 720 and
    920 — so the most-agreed number and the most-agreed total need not have been
    seen in the same read at all. Pairing them anyway asks for a set printing
    /390; asking instead whether any single read saw this card's own pair keeps
    the corroboration honest and costs nothing when the line reads cleanly.
    """
    if not info:
        return False
    printed_number = _normalize_number(_printed_number(card))
    printed_total = _printed_total(card)
    if not printed_number or printed_total is None:
        return False
    return any(
        number == printed_number and total and total.isdigit() and int(total) == printed_total
        for number, total in info.get("pair_candidates") or []
    )


def _fuzzy_number_match(card: Card, numbers: list[str]) -> bool:
    """Whether an OCR read is one known degradation away from the card's number.

    The collector line fails in two recurring ways: card extraction clips the
    line's left edge, dropping the leading digit ('154/289' reaches OCR as
    '54/289' — the same clip that turns 'TSR' into 'SR'), and a textured or
    moiréd print substitutes a single digit ('154' read as '184'). Both repairs
    are cheap to state and easy to abuse, so callers must gate this on the
    printed set code AND the printed total both corroborating the candidate.
    """
    core = _digits(_printed_number(card))
    if len(core) < 2:
        return False
    for n in numbers:
        read = _digits(n)
        if len(read) < 2:
            continue
        if len(core) - len(read) == 1 and core.endswith(read):
            return True
        if len(core) == len(read) and sum(a != b for a, b in zip(core, read, strict=True)) == 1:
            return True
    return False


def _rerank_by_partial_info(scored, cards_by_id: dict[str, Card], info: dict | None, set_ids: set[str] | None = None):
    """Promote a close phash candidate matching partial collector-line OCR.

    Direct lookup handles the ideal case where both set code and collector
    number were read.  In practice the set/language line is substantially
    larger than the number line, so OCR often returns only ``DDN • EN``.  The
    old fallback ignored that set code entirely and could pick another printing
    of identical artwork — The List, Jumpstart and later reprints all reuse it.
    """
    if not scored or not info:
        return scored

    set_candidates = set_ids if set_ids is not None else _resolve_set_ids(info.get("set_code"), _ocr_total(info))
    numbers = _ocr_numbers(info)
    if not set_candidates and not numbers:
        return scored

    ocr_total = _ocr_total(info)
    best_distance = scored[0].main_distance
    best_combined = scored[0].combined_distance
    best_index = 0
    best_key: tuple | None = None

    for i, candidate in enumerate(scored[:_RERANK_POOL]):
        card = cards_by_id.get(candidate.card_id)
        if card is None:
            continue
        # Both distances have to stay close to the incumbent.
        if (
            candidate.main_distance > best_distance + _PARTIAL_INFO_MAX_PHASH_GAP
            or candidate.combined_distance > best_combined + _PARTIAL_INFO_MAX_PHASH_GAP
        ):
            continue
        set_matches = bool(set_candidates and set_candidates & _printed_set_ids(card))
        number_match = _card_number_match(card, numbers)
        # A number with no total behind it is only evidence for a printing the
        # copyright year also names: a Dominaria Remastered Mountain reads
        # '2023 ... 409' and its 1996 Mirage twin, whose artwork is the same
        # file, is 346 — but a misread 346 on some other retro frame would
        # otherwise promote whatever reprint happens to carry that number.
        if number_match and _is_copyright_solo(info) and not _copyright_year_matches(card, info):
            number_match = 0
        total_matches = ocr_total is not None and _printed_total(card) == ocr_total
        # Ranked by how directly the evidence names this printing: the set code
        # is printed on the card, the set total identifies it among same-art
        # reprints, and a bare collector number is weakest because it repeats
        # across unrelated sets. A card's own number always beats one recovered
        # from a prefixed number, which is how The List copies are told apart.
        # Between two candidates from the OCR'd set, a number one known OCR
        # degradation away breaks the tie — with the total corroborating, so a
        # stray read cannot pick a printing the line does not actually name.
        if set_matches:
            if number_match == 2:
                evidence = 6
            elif total_matches and _fuzzy_number_match(card, numbers):
                evidence = 5
            else:
                evidence = 4
        elif _pair_names_printing(card, info):
            evidence = 3
        else:
            evidence = number_match
        if evidence == 0:
            continue
        # The combined distance — the number the response reports as confidence
        # — must stay inside the search radius, with one exception: a candidate
        # the set code, printed total, AND collector number all corroborate may
        # sit at the radius edge, because a moiréd or color-cast scan can push
        # the true card's artwork to the rim while three independent OCR
        # signals still name its printing. Set-code-only evidence stays banned
        # out there — a misread code once shipped a 0.0%-confidence Planechase
        # card that nothing else supported.
        if candidate.combined_distance >= _PARTIAL_INFO_MAX_COMBINED and not (
            evidence >= 5 and candidate.combined_distance < _PARTIAL_INFO_MAX_COMBINED + _PARTIAL_INFO_MAX_PHASH_GAP
        ):
            continue
        # Same evidence, several printings: take the earliest, which is the one
        # a scan without a set code is most likely to be.
        key = (-evidence, card.set_release_date or "9999", i)
        if best_key is None or key < best_key:
            best_key, best_index = key, i

    if best_index == 0:
        return scored
    return [scored[best_index], *scored[:best_index], *scored[best_index + 1 :]]


def _rerank_by_list_stamp(scored, cards_by_id: dict[str, Card], stamped: bool):
    """Promote the closest candidate the stamp evidence can be honoured for.

    Reprints of one artwork are scattered across editions the phash cannot rank
    meaningfully, and the top of that pile is often a printing that has no List
    counterpart at all — an Eternal Masters card cannot be the stamped scan in
    front of us if The List never carried it. So the first candidate whose
    List/original pair the DB actually has wins the tie; the response then swaps
    in whichever side of that pair the stamp names.
    """
    if not scored:
        return scored
    limit = scored[0].main_distance + _STAMP_MAX_PHASH_GAP
    for i, candidate in enumerate(scored[:_RERANK_POOL]):
        card = cards_by_id.get(candidate.card_id)
        if card is None or candidate.main_distance > limit:
            continue
        if _stamped_printing_id(card, stamped) is not None:
            return scored if i == 0 else [scored[i], *scored[:i], *scored[i + 1 :]]
    return scored


def _printing_corroborated(card: Card, info: dict | None, set_ids: set[str] | None) -> bool:
    """True when OCR positively identifies this card's printing, not just its art.

    Reprints share artwork exactly, so the phash cannot choose between them; only
    the printed set code, or the number/total pair, can.
    """
    if not info:
        return False
    if set_ids and set_ids & _printed_set_ids(card):
        return True
    return _number_names_printing(card, info)


def _number_names_printing(card: Card, info: dict | None) -> bool:
    """Whether the collector number that was read names this exact printing.

    Stricter than a set code corroborating it, and kept apart from it for that
    reason: a set code is three glyphs, and smeared artwork resolves to some
    real set on most scans that have no code to read at all. A number carries
    the thing that tells two printings of one artwork apart — the total beside
    it, or, when the line printed none, the copyright year.
    """
    if not info or _card_number_match(card, _ocr_numbers(info)) != 2:
        return False
    if _is_copyright_solo(info):
        return _copyright_year_matches(card, info)
    return _pair_names_printing(card, info)


def _line_names_printing_outright(card: Card, info: dict | None, set_ids: set[str] | None) -> bool:
    """Whether the collector line identifies this printing on its own evidence.

    Two independent reads have to agree: the printed set code must name a set
    this card's face can carry, and one single read of the number/total pair must
    be this printing's own. The set code and the pair degrade independently — the
    code is three large glyphs above the line, the pair small digits within it —
    so agreement between them is not something moire produces.

    The set code must also have survived *whole*. A clipped line loses its
    leading glyphs from both halves at once, and what is left still agrees with
    itself: a moire'd Aether Revolt #138 read as 'ER 38/184' names Aether Revolt
    #38, a real card, whose number and total are exactly the pair that was read.
    Only an unrepaired three-glyph code proves the clip never happened.
    """
    if not info or info.get("number_suspect") or not info.get("set_code_clean"):
        return False
    if not set_ids or not (set_ids & _printed_set_ids(card)):
        return False
    return _pair_names_printing(card, info)


def _same_artwork(a: Card, b: Card | None) -> bool:
    """Whether two printings are the same card's art, i.e. phash cannot rank them."""
    if b is None:
        return False
    if a.illustration_id and b.illustration_id:
        return a.illustration_id == b.illustration_id
    if a.oracle_id and b.oracle_id:
        return a.oracle_id == b.oracle_id
    return (a.name_en or a.name or "").lower() == (b.name_en or b.name or "").lower()


def _artwork_distance(card: Card, scored, cards_by_id: dict[str, Card] | None) -> int | None:
    """Closest the scan comes to this card's *artwork* anywhere in the pool.

    A reprint's stored hash is a second photograph of the same painting, and the
    two rarely agree once a foil scan is noisy: a moire'd Ballista Watcher landed
    16 from its Double Feature printing and 26 from the Innistrad: Crimson Vow row
    the collector line names. Judging the OCR pick by its own row alone therefore
    refutes it for a difference between reference scans, not for what the card is.
    """
    distances = [
        s.main_distance
        for s in scored
        if s.card_id == card.id or _same_artwork(card, (cards_by_id or {}).get(s.card_id))
    ]
    return min(distances) if distances else None


def _image_contradicts(
    engine,
    card: Card,
    scored,
    cards_by_id: dict[str, Card] | None = None,
    info: dict | None = None,
    set_ids: set[str] | None = None,
) -> bool:
    """True when the artwork clearly matches some other candidate better.

    A misread collector number resolves to a real card in the right set, so an
    absolute distance threshold cannot reject it — the OCR pick has to lose to
    the candidate the scan actually looks like. That yardstick is the pool's
    best *image* distance, not ``scored[0]``: reranking may have promoted a
    candidate on OCR evidence rather than looks, and measuring against the
    promoted card would soften refutation exactly when OCR is least reliable.
    What loses to it is the OCR pick's artwork wherever the pool shows it, not
    that one printing's reference scan (see ``_artwork_distance``).

    The comparison is purely relative, which is what makes it safe against a
    misread digit and unsafe on a foil. Moire flattens every distance in the
    pool, so the winner of a field where nothing matches is noise, and noise
    used to refute a cleanly printed line: a foil Time Spiral Remastered scan
    reading 'TSR 071/289' came back as Blightsteel Colossus because an unrelated
    set's card sat at 10 while the card the line names sat at 22. So a line that
    names its printing outright is only refuted from inside the set it names —
    where a misread digit is the likely explanation — and never by a card of
    some other set that merely won a field of noise.
    """
    if not scored:
        return False
    image_best = min(scored, key=lambda s: s.main_distance)
    if _line_names_printing_outright(card, info, set_ids):
        # An unloaded rival is not a cleared one: cards_by_id only holds the
        # reranking window, and image_best is picked on raw image distance, so it
        # can sit outside that window. Falling through to the relative test there
        # keeps the old behaviour rather than clearing the line on no evidence.
        rival = (cards_by_id or {}).get(image_best.card_id)
        if rival is not None and not (set_ids & _printed_set_ids(rival)):
            return False
    own = _artwork_distance(card, scored, cards_by_id)
    if own is None:
        stored = engine._card_hashes.get(card.id) or {}
        query_phash = next((s.query_hashes.get("phash") for s in scored if s.query_hashes), None)
        if stored.get("phash") is None or query_phash is None:
            # No reference image for the OCR pick, so it can never be corroborated.
            # Most non-English MTG printings are unhashed, and a wrongly-read set
            # or language line lands on one of them — a smeared Time Spiral
            # Remastered rules line read as 'VIS ... ES' picked the Spanish
            # printing of a different card, which nothing could then refute.
            # Absence of evidence is still not contradiction *for this artwork*:
            # only a strong match on a demonstrably different card overrules it.
            best_card = (cards_by_id or {}).get(image_best.card_id)
            return image_best.main_distance <= _PHASH_CONFIRM_STRONG and not _same_artwork(card, best_card)
        try:
            own = _hamming(stored["phash"], query_phash)
        except (ValueError, TypeError):
            return False
    return own > image_best.main_distance + _PHASH_CONTRADICTION_MARGIN


def _illustration_siblings(card: Card, exclude_ids: set[str], limit: int = 4) -> list[Card]:
    """Other MTG printings sharing this card's artwork (same illustration_id)."""
    if not card.illustration_id:
        return []
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM cards WHERE game='mtg' AND illustration_id=? AND id != ? ORDER BY set_release_date LIMIT 20",
            (card.illustration_id, card.id),
        ).fetchall()
    finally:
        conn.close()
    out: list[Card] = []
    for r in rows:
        if r["id"] in exclude_ids:
            continue
        out.append(Card.from_row(dict(r)))
        if len(out) >= limit:
            break
    return out


def _apply_foil(card: Card, info: dict | None) -> None:
    """Carry a detected foil finish on the card's variant field (MTG convention)."""
    if info and info.get("foil") is True:
        card.variant = "Foil"


def identify_mtg(
    engine,
    image: Image.Image,
    *,
    use_ocr_fallback: bool = True,
    max_results: int = 5,
    set_ids: list[str] | None = None,
    language: str = "en",
) -> IdentificationResponse:
    set_ids_set: set[str] | None = set(set_ids) if set_ids else None

    # 1. Warp/extract the card so the info line and artwork crops are clean.
    card_image = extract_card_from_scan(image)
    changed = card_image.size != image.size
    ocr_source = card_image if changed else image
    search_source = card_image if changed else image

    # 2. phash candidates over the mtg trees (used for confirmation + fallback).
    scored = _phash_scored(engine, search_source, language, set_ids_set)
    if not scored and changed:
        scored = _phash_scored(engine, image, language, set_ids_set)

    # A crop that matches nothing much is as likely to be a bad crop as a bad
    # scan, and the whole scan is still there to check that against. Status //
    # Statue came back as half a card — one Ravnican half hashed at 32 against
    # noise, while the scan it was cut from sat at 2 from the real printing.
    if changed and _best_combined(scored) > _EXTRACTION_DOUBT_DISTANCE:
        raw_scored = _phash_scored(engine, image, language, set_ids_set)
        if _best_combined(raw_scored) < _best_combined(scored) - _EXTRACTION_MIN_GAIN:
            logger.info(
                "MTG whole scan beat the extracted card (%.1f vs %.1f); dropping the crop",
                _best_combined(raw_scored),
                _best_combined(scored),
            )
            scored = raw_scored
            card_image, changed = image, False
            ocr_source = search_source = image

    # 2b. Retry the other cardinal orientations when the artwork match is poor.
    # The Pokemon path does this and orientation.py's contract assumes it ("a
    # missed flip is safe, the identifier's retry still handles matching") — but
    # MTG is delegated to before that code runs, so a sideways split card scored
    # 29 against noise while the same scan matched at 2.4 one rotation away.
    rotation_applied = 0
    if _best_combined(scored) > _ROTATION_RETRY_DISTANCE:
        # A rotation is only believed when it lands a match this scan could be
        # read from — the same bar that decided the upright scan needed retrying.
        # Foil moire leaves every orientation in the noise, and taking the least
        # bad of them turned a legible Tezzeret's Touch sideways (15.7 beat 17.9)
        # and threw away the collector line with it.
        best_gain = min(_best_combined(scored) - _ROTATION_MIN_GAIN, _ROTATION_RETRY_DISTANCE)
        winner: tuple[int, Image.Image, Image.Image, list, bool] | None = None
        for degrees, transpose in _ROTATIONS.items():
            r_image = image.transpose(transpose)
            r_card = card_image.transpose(transpose) if changed else r_image
            # The whole scan is always one of the candidates, because a crop
            # that needs a rotation to match may just as well be the wrong crop
            # — turning half a split card only ever gives four bad halves.
            for source, from_crop in ((r_card, True), (r_image, False)) if changed else ((r_image, False),):
                r_scored = _phash_scored(engine, source, language, set_ids_set)
                if _best_combined(r_scored) < best_gain:
                    best_gain = _best_combined(r_scored)
                    winner = (degrees, r_image, source, r_scored, from_crop)
        if winner is not None:
            rotation_applied, image, card_image, scored, changed = winner
            logger.info("MTG %d° rotation improved match to %.1f", rotation_applied, best_gain)
            ocr_source = card_image if changed else image
            search_source = ocr_source

    # 3. OCR the collector info line. The set code survives the small print far
    # more often than the collector number does, so it drives the search.
    info = extract_info_line(ocr_source) if use_ocr_fallback else None
    if info is None and use_ocr_fallback and changed:
        info = extract_info_line(image)

    # Adopts a lower-voted read when the winner names no real set, so this must
    # run before anything else reads info's set code or language.
    ocr_set_ids = _adopt_resolvable_set_code(info)
    if ocr_set_ids and not any(engine._card_set_ids.get(s.card_id) in ocr_set_ids for s in scored):
        # The printed set's copy of this artwork never surfaced — another set's
        # copy crowded it out of the merged list. Search that set directly so it
        # can be judged on its own distance rather than lost to truncation.
        scored = _merge_set_scoped(scored, _phash_scored(engine, search_source, language, ocr_set_ids))

    # The same rescue keyed on the printed total, for the frames that print no
    # set code. Every later reprint of a pre-M15 card shares its artwork and
    # renders it from the same digital file, so the reprints sit at distance 2
    # of each other while the old frame's scan sits further out — far enough
    # that the true printing never entered the list to be reranked at all. A
    # 2012 Rogue's Passage reading '245/274' came back as Foundations #264.
    #
    # Not conditional on the set code failing to resolve: on those frames the
    # only thing above the copyright line is artwork, and smeared artwork read
    # as letters resolves to *some* set almost every time — the second copy of
    # that same Rogue's Passage adopted 'OOEEOWNL' as Sixth Edition, whose
    # cards print /350. A set code cannot suppress the evidence that
    # contradicts it. Costs nothing on a clean modern read, where the set the
    # code names is already in the list and prints the total that was read.
    scored = _merge_total_scoped(engine, scored, info, search_source, language)

    # Partial collector-line OCR reranks a deep window of candidates, so load
    # that same window even when the response only displays five results.
    cards_by_id = (
        engine._index.load_cards([s.card_id for s in scored[: max(max_results, _RERANK_POOL)]]) if scored else {}
    )
    scored = _rerank_by_partial_info(scored, cards_by_id, info, ocr_set_ids)

    # 4. The List's planeswalker stamp. It says nothing about which card this is,
    # only which of two identical printings of it — so it is read after the
    # artwork and the collector line have settled on an artwork.
    stamped = has_list_stamp(card_image, image if changed else None)
    scored = _rerank_by_list_stamp(scored, cards_by_id, stamped)

    # 5. Direct lookup, kept only when the artwork does not contradict it.
    direct = _lookup_by_info(info, language, ocr_set_ids) if info else None
    if direct is not None and not _image_contradicts(engine, direct, scored, cards_by_id, info, ocr_set_ids):
        direct = _stamped_printing(direct, stamped) or direct
        response = _build_direct_response(engine, direct, info, scored, cards_by_id, max_results)
    else:
        # 6. phash fallback (OCR miss, partial read, or an OCR hit the scan refutes).
        response = _build_phash_response(
            engine, info, scored, cards_by_id, language, max_results, refuted=direct, stamped=stamped
        )

    # Callers rotate the stored preview and the front-derived estimates to match.
    response.orientation_correction = rotation_applied
    return response


def _make_alternatives(engine, scored, cards_by_id, exclude_ids, method, max_results):
    alts: list[IdentificationResult] = []
    for sr in scored:
        if sr.card_id in exclude_ids:
            continue
        c = cards_by_id.get(sr.card_id)
        if not c:
            continue
        alts.append(
            IdentificationResult(
                card=c,
                confidence=distance_to_confidence(sr.combined_distance),
                phash_distance=sr.main_distance,
                method=method,
            )
        )
        if len(alts) >= max_results - 1:
            break
    return alts


def _build_direct_response(engine, card: Card, info: dict, scored, cards_by_id, max_results) -> IdentificationResponse:
    # Confirm the OCR hit against the card's stored artwork phash.
    stored = engine._card_hashes.get(card.id)
    query_phash = None
    for s in scored:
        if s.query_hashes:
            query_phash = s.query_hashes.get("phash")
            break

    dist = None
    if stored and stored.get("phash") is not None and query_phash is not None:
        try:
            dist = _hamming(stored["phash"], query_phash)
        except (ValueError, TypeError):
            dist = None
    elif stored and stored.get("phash") is None:
        dist = _phash_distance_to(engine, card.id, scored)

    if dist is None:
        # No stored image to confirm against — trust OCR at medium confidence.
        confidence = 72.0
        needs_review = False
        method = "mtg_ocr"
    elif dist <= _PHASH_CONFIRM_STRONG:
        confidence = 97.0
        needs_review = False
        method = "mtg_ocr+phash"
    elif dist <= _PHASH_CONFIRM_WEAK:
        confidence = 85.0
        needs_review = False
        method = "mtg_ocr+phash"
    else:
        # OCR and image disagree — surface for review with the phash top as alt.
        confidence = 55.0
        needs_review = True
        method = "mtg_ocr?"

    _apply_foil(card, info)

    number_matches = None
    if info.get("collector_number") and _printed_number(card):
        number_matches = _normalize_number(_printed_number(card)) == info["collector_number"]
    set_v = SetVerification(
        ocr_number=info.get("collector_number"),
        ocr_total=_reported_total(info),
        expected_number=_printed_number(card) or card.number,
        expected_total=None,
        number_matches=number_matches,
        total_matches=None,
        verified=not needs_review,
    )

    exclude = {card.id}
    alternatives = _make_alternatives(engine, scored, cards_by_id, exclude, method, max_results)

    return IdentificationResponse(
        top_match=IdentificationResult(
            card=card,
            confidence=confidence,
            phash_distance=dist if dist is not None else 999,
            method=method,
            set_verification=set_v,
        ),
        alternatives=alternatives,
        needs_review=needs_review,
    )


def _build_phash_response(
    engine, info, scored, cards_by_id, language, max_results, refuted: Card | None = None, stamped: bool = False
) -> IdentificationResponse:
    if not scored:
        return IdentificationResponse(
            top_match=IdentificationResult(
                card=Card(id="unknown", name="Unknown", number="", set_id="", set_name="", game="mtg"),
                confidence=0.0,
                phash_distance=999,
                method="none",
            ),
            needs_review=True,
        )

    ocr_num = info.get("collector_number") if info else None

    top = scored[0]
    top_card = cards_by_id.get(top.card_id)
    if top_card is None:
        top_card = engine._index.load_cards([top.card_id]).get(top.card_id)
    if top_card is None:
        return IdentificationResponse(
            top_match=IdentificationResult(
                card=Card(id="unknown", name="Unknown", number="", set_id="", set_name="", game="mtg"),
                confidence=0.0,
                phash_distance=999,
                method="none",
            ),
            needs_review=True,
        )

    confidence = distance_to_confidence(top.combined_distance)
    method = "mtg_phash"
    top_match_method = method
    # Same artwork, same collector line: only the stamp says whether this is the
    # List reprint or the printing it copies.
    top_card = _stamped_printing(top_card, stamped) or top_card
    _apply_foil(top_card, info)

    exclude = {top_card.id}
    # When the stamp swapped the printing, the card the artwork ranked first is
    # what a reviewer would swap back to, so it stays on the alternatives list.
    ranked = scored if top_card.id != top.card_id else scored[1:]
    alternatives = _make_alternatives(engine, ranked, cards_by_id, exclude, method, max_results)

    needs_review = confidence < 55.0
    set_v = None

    if refuted is not None:
        # OCR named a card the scan does not look like — almost always a misread
        # digit landing on a real card of the same set. Keep it visible as a
        # one-click alternative and make a human confirm the swap.
        needs_review = True
        set_v = SetVerification(
            ocr_number=ocr_num,
            ocr_total=_reported_total(info),
            expected_number=_printed_number(top_card) or top_card.number,
            expected_total=_printed_total(top_card),
            number_matches=False,
            verified=False,
        )
        if refuted.id not in exclude and len(alternatives) < max_results - 1:
            alternatives.append(
                IdentificationResult(
                    card=refuted,
                    confidence=max(confidence - 10.0, 1.0),
                    phash_distance=_phash_distance_to(engine, refuted.id, scored) or 999,
                    method="mtg_ocr_refuted",
                )
            )

    # A printing OCR could not confirm is a guess between identical artworks —
    # and the editions price very differently. Flag it and surface the siblings
    # so the reviewer picks, rather than reporting a confident wrong printing.
    corroborated = _printing_corroborated(
        top_card, info, _resolve_set_ids(info.get("set_code"), _ocr_total(info)) if info else set()
    )
    if _number_names_printing(top_card, info):
        # The artwork chose this candidate and the collector number named it.
        # The confidence stays the artwork's — a reviewer still sees how well
        # the scan matched — but the method has to say the line was read,
        # because 'artwork alone' is what marks a match as re-runnable noise
        # elsewhere. A set code alone does not earn this: that is the read that
        # resolves out of smeared artwork on a frame printing no code at all.
        top_match_method = "mtg_ocr+phash"
    year = _year(top_card.set_release_date)
    unverifiable = (year is not None and year < _PRE_MODERN_YEAR) or not corroborated
    if unverifiable:
        siblings = _illustration_siblings(top_card, exclude | {a.card.id for a in alternatives})
        if siblings:
            needs_review = True
            # Both totals go on the flag: what separates these siblings is the
            # edition, and the reviewer reads that off the denominators. Leaving
            # them out reported 'scanned 245/?, expected #250/?' on a scan whose
            # copyright line had been read cleanly as 245/274.
            set_v = SetVerification(
                ocr_number=ocr_num,
                ocr_total=_reported_total(info),
                expected_number=_printed_number(top_card) or top_card.number,
                expected_total=_printed_total(top_card),
                number_matches=None,
                verified=False,
            )
            for sib in siblings:
                if len(alternatives) >= max_results - 1:
                    break
                alternatives.append(
                    IdentificationResult(
                        card=sib,
                        confidence=max(confidence - 5.0, 1.0),
                        phash_distance=top.main_distance,
                        method="mtg_edition_sibling",
                    )
                )

    return IdentificationResponse(
        top_match=IdentificationResult(
            card=top_card,
            confidence=confidence,
            phash_distance=top.main_distance,
            method=top_match_method,
            set_verification=set_v,
        ),
        alternatives=alternatives,
        needs_review=needs_review,
    )
