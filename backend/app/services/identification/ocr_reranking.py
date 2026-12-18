"""OCR-based reranking strategies for card identification."""

from __future__ import annotations

import logging
import re

from PIL import Image

from app.db.database import get_connection
from app.models.card import Card, IdentificationResponse, IdentificationResult, SetVerification
from app.services.ocr import extract_card_text

from .bktree import _hamming
from .hash_index import DEFAULT_EXCLUDED_SET_IDS
from .hashing import MAX_SEARCH_DISTANCE, StrategyResult, hex_to_int
from .ocr_number_matching import (
    IDENTICAL_ART_MAX_GAP,
    SET_RERANK_MAX_DISTANCE_GAP,
    SET_RERANK_MAX_DISTANCE_GAP_DEFINITIVE,
    SET_RERANK_MAX_DISTANCE_GAP_STRONG,
    SET_RERANK_MAX_PROMOTED_DISTANCE,
    _ocr_number_fuzzy_match,
    _ocr_number_strong_match,
    get_set_verification_for_card,
    normalize_card_number,
    ocr_number_padded_match,
    strip_rarity_glyph_digit,
)

logger = logging.getLogger(__name__)


def _names_match_strict(ocr: str, db_name: str) -> bool:
    """Match a full title, not an arbitrary short substring of one."""
    ocr_norm = " ".join(ocr.lower().replace("_", " ").split())
    db_norm = " ".join(db_name.lower().split())
    if ocr_norm == db_norm:
        return True
    ocr_nospace = ocr_norm.replace(" ", "")
    db_nospace = db_norm.replace(" ", "")
    if ocr_nospace == db_nospace:
        return True
    # Containment remains useful for a full title plus an OCR suffix/prefix,
    # but three- and four-letter fragments are not meaningful title evidence.
    shorter = min(len(ocr_nospace), len(db_nospace))
    return shorter >= 5 and (ocr_nospace in db_nospace or db_nospace in ocr_nospace)


def _ocr_name_arbitrates(name_terms: list[str], db_name: str) -> bool:
    """True when one OCR'd name term reads as *db_name*, give or take a character.

    Only used to break a tie between candidates the printed number/total has
    already narrowed down — never to search the catalog, where a one-character
    tolerance would match far too much. Holo glare routinely costs a name
    exactly one letter ("Kerneas" for "Xerneas"), which every substring search
    misses; the length anchor plus the five-character floor keeps the tolerance
    from equating two genuinely different card names.
    """
    db = re.sub(r"[^a-z0-9]", "", (db_name or "").lower())
    if len(db) < 5:
        return False
    for term in name_terms:
        t = re.sub(r"[^a-z0-9]", "", (term or "").lower())
        if len(t) < 5:
            continue
        if t in db or db in t:
            return True
        if len(t) == len(db) and sum(a != b for a, b in zip(t, db, strict=True)) == 1:
            return True
    return False


# Generic supertype/stage words that can appear in the name region (e.g. the
# "BASIC" stage pill on a Pokémon) but carry no card identity. A name made up
# only of these must not drive a DB name-search — see ocr_verify_and_rerank.
_GENERIC_WORDS = frozenset(
    {
        "energy",
        "special",
        "basic",
        "stage",
        "trainer",
        "train",  # truncated OCR of the "Trainer" banner — matched "Training Court"
        "pokemon",
        "item",
        "stadium",
        "supporter",
    }
)


def verify_and_rerank_by_set(
    card_image: Image.Image,
    scored: list[StrategyResult],
    text_info: dict | None = None,
    card_numbers: dict[str, str] | None = None,
    card_printed_totals: dict[str, str | None] | None = None,
) -> tuple[list[StrategyResult], dict[str, SetVerification | None], bool]:
    """
    Use OCR to read the set number from the scanned card, then compare
    against each candidate's known number/total. Reranks if the top match
    doesn't match but a *close* alternative does.

    Reranking is intentionally conservative: it only promotes an alternative
    whose combined distance is within SET_RERANK_MAX_DISTANCE_GAP of the top
    match.  This keeps it functioning as a tiebreaker for same-artwork
    reprints (e.g. same card in MEG vs ASC) without letting garbage OCR from
    holographic foil cards override genuinely better phash matches.

    Returns (possibly_reranked_scored, verifications_dict, was_reranked).
    """
    if text_info is None:
        try:
            text_info = extract_card_text(card_image)
        except (ValueError, RuntimeError, OSError) as e:
            logger.debug("OCR text extraction failed in set verification: %s", e)
            text_info = {"name": None, "set_number": None, "hp": None}

    raw_set_number = text_info.get("set_number")
    if not raw_set_number:
        empty: dict[str, SetVerification | None] = {s.card_id: None for s in scored}
        return scored, empty, False

    ocr_number: str | None = None
    ocr_total: str | None = None
    if "/" in raw_set_number:
        parts = raw_set_number.split("/")
        ocr_number = parts[0].strip()
        ocr_total = parts[1].strip() if len(parts) > 1 else None
    else:
        ocr_number = raw_set_number.strip()

    # Modern cards print the rarity symbol right after the denominator and
    # Tesseract reads it as a trailing digit ("072/086 " -> total "0860"),
    # which makes the total contradict every candidate and strips the set
    # evidence back to the number alone. Drop it before anything compares.
    if (trimmed := strip_rarity_glyph_digit(ocr_number, ocr_total)) is not None:
        logger.debug("Trimmed rarity glyph from OCR total %s -> %s", ocr_total, trimmed)
        ocr_total = trimmed

    # Reject structurally-impossible reads: a set total can never be shorter
    # than the card number (e.g. OCR "7104/1"). Such garbage must not drive
    # reranking — but still verify each candidate so the mismatch banner renders.
    implausible_read = bool(
        ocr_total and len(normalize_card_number(ocr_total)) < len(normalize_card_number(ocr_number or ""))
    )

    verifications: dict[str, SetVerification | None] = {}
    card_ids = [s.card_id for s in scored]
    if card_numbers is not None and card_printed_totals is not None:
        # number/set_printed_total are already resident in the HashIndex —
        # same column values, same table snapshot the index was built from.
        number_total_map = {
            cid: (card_numbers[cid], card_printed_totals.get(cid)) for cid in card_ids if cid in card_numbers
        }
    else:
        placeholders = ",".join("?" for _ in card_ids)
        conn = get_connection()
        try:
            rows = conn.execute(
                f"SELECT id, number, set_printed_total FROM cards WHERE id IN ({placeholders})",
                card_ids,
            ).fetchall()
        finally:
            conn.close()
        number_total_map = {r["id"]: (r["number"], r["set_printed_total"]) for r in rows}
    for sr in scored:
        pair = number_total_map.get(sr.card_id)
        if pair is not None:
            db_number, db_total = pair
            if db_total is None and "/" in db_number:
                parts = db_number.split("/")
                db_number = parts[0].strip()
                db_total = parts[1].strip() if len(parts) > 1 else None
            card_stub = Card(
                id=sr.card_id,
                name="",
                number=db_number,
                set_id="",
                set_name="",
                set_printed_total=db_total,
            )
            verifications[sr.card_id] = get_set_verification_for_card(ocr_number, ocr_total, card_stub)
        else:
            verifications[sr.card_id] = None

    # A structurally-odd read that nonetheless matches a candidate on BOTH
    # number and total is not garbage — Gem Pack numbering ("02 10/14" → card
    # 0210, total 14) legitimately has more number digits than total digits.
    if implausible_read and any(
        v and v.number_matches is True and v.total_matches is True for v in verifications.values()
    ):
        implausible_read = False

    if implausible_read:
        return scored, verifications, False

    top_verification = verifications.get(scored[0].card_id)
    if top_verification is None:
        return scored, verifications, False

    # When the top match is fully verified (both number AND total tested and
    # matching), no rerank needed.  But if verification is partial (e.g.
    # number matches but total is untestable because the card has no
    # set_printed_total), an alternative with stronger evidence should win.
    top_fully_verified = (
        top_verification.verified and top_verification.number_matches is True and top_verification.total_matches is True
    )
    if top_fully_verified:
        # When the top only fuzzy-matches (not exact), a lower-distance
        # alternative with an exact set match should take priority.
        # Catches cases where OCR name-reranking promoted a card that
        # only coincidentally fuzzy-matches the set number (e.g. Trainer
        # cards with nearby collector numbers like 169≈167, 170≈171).
        top_number_exact = _ocr_number_strong_match(ocr_number, top_verification.expected_number or "")
        top_total_exact = (
            not ocr_total
            or not top_verification.expected_total
            or _ocr_number_strong_match(ocr_total, str(top_verification.expected_total))
        )
        if not (top_number_exact and top_total_exact):
            # An exact number+total alternative may sit slightly *behind* the
            # fuzzy-matching top when the two are variant twins of the same
            # artwork (e.g. Gem Pack ball-watermark variants differ only by a
            # subtle overlay) — allow the identical-art tie gap, not just
            # strictly-closer candidates.
            for i, sr in enumerate(scored[1:], start=1):
                if sr.combined_distance - scored[0].combined_distance > IDENTICAL_ART_MAX_GAP:
                    break
                v = verifications.get(sr.card_id)
                if v is None or v.number_matches is not True:
                    continue
                if v.total_matches is not True:
                    continue
                alt_number_exact = _ocr_number_strong_match(ocr_number, v.expected_number or "")
                alt_total_exact = (
                    not ocr_total or not v.expected_total or _ocr_number_strong_match(ocr_total, str(v.expected_total))
                )
                if alt_number_exact and alt_total_exact:
                    if sr.combined_distance > SET_RERANK_MAX_PROMOTED_DISTANCE:
                        continue
                    reranked = list(scored)
                    reranked[0], reranked[i] = reranked[i], reranked[0]
                    return reranked, verifications, True
        return scored, verifications, False

    # Only rerank when the alternative is within a tight distance of the top
    # match — i.e. a genuine same-artwork reprint tiebreaker.
    #
    # Require the alternative's card *number* to match the OCR'd number,
    # not just the set total.  Total-only matches are too weak because many
    # sets share the same printed total (e.g. 162 for both BREAKthrough and
    # Temporal Forces), which can cause set reranking to reverse a correct
    # OCR name-match promotion.
    #
    # When both number AND total match, use a larger gap threshold — this
    # is strong set evidence, especially for trainer/supporter reprints
    # with identical artwork across sets where phash alone can't distinguish.
    top_distance = scored[0].combined_distance
    top_total_untestable = (
        top_verification.number_matches is True and top_verification.total_matches is None and ocr_total
    )
    max_gap = SET_RERANK_MAX_DISTANCE_GAP_DEFINITIVE if top_total_untestable else SET_RERANK_MAX_DISTANCE_GAP_STRONG
    best_alt_idx = None
    best_alt_exact = False
    for i, sr in enumerate(scored[1:], start=1):
        gap = sr.combined_distance - top_distance
        if gap > max_gap:
            break
        v = verifications.get(sr.card_id)
        if v is None or v.number_matches is not True:
            continue
        strong_alt = ocr_total and v.total_matches is True and v.expected_total
        # Never promote a candidate that is itself a non-credible phash match.
        # Set-rerank is a tiebreaker for same-artwork reprints (low distance);
        # promoting garbage-distance candidates just amplifies OCR noise.
        #
        # Exception: when the *top* is itself a credible phash match (within the
        # floor) but only a wrong reprint, an alternative that matches both number
        # AND total exactly is a genuine reprint tiebreak and may sit slightly past
        # the floor — e.g. Whimsicott sv8pt5-8 (combined-distance 16.2, exact 8/131)
        # losing to sv5-15 at 14.34. If the top is *also* past the floor, phash has
        # failed for everyone and no promotion is credible.
        top_is_credible = top_distance <= SET_RERANK_MAX_PROMOTED_DISTANCE
        promote_ceiling = SET_RERANK_MAX_PROMOTED_DISTANCE + (4.0 if (strong_alt and top_is_credible) else 0.0)
        if sr.combined_distance > promote_ceiling:
            continue
        # The set total is a stronger discriminator than the number for same-artwork
        # reprints: the number collides under fuzzy matching, while the total is the
        # set's size and is unique to it. Never trade a top whose total *matches* for
        # an alternative whose total is positively *contradicted* — that swap is what
        # relabels a 2026 reprint as the older print whose artwork it reuses (Drakloak
        # ASC 159/217 read as "29/2148": 2148≈217 fits Ascended Heroes, while 29≈129
        # fuzzy-matches Twilight Masquerade on the number alone).
        if v.total_matches is False and top_verification.total_matches is True:
            continue
        # When OCR provides a total and the candidate has a known total that
        # doesn't match, skip — a number-only fuzzy match is too unreliable
        # when the total contradicts it (e.g. OCR "171/130" should not match
        # card #111/124 just because 171≈111 via OCR confusion).
        # Only apply when OCR total looks clean (similar length to expected),
        # since garbled OCR like "0917" for "91" shouldn't block valid matches.
        if ocr_total and v.total_matches is False and v.expected_total:
            norm_ocr_t = normalize_card_number(ocr_total)
            norm_exp_t = normalize_card_number(str(v.expected_total))
            if len(norm_ocr_t) == len(norm_exp_t):
                continue
        # When the top match is partially verified (number matches but total
        # untestable), only promote an alternative with strictly stronger
        # evidence: both number AND total must match.
        if top_verification.verified:
            if not strong_alt:
                continue
            if not top_total_untestable and gap > SET_RERANK_MAX_DISTANCE_GAP_STRONG:
                continue
        # For gaps beyond the default threshold, require strong evidence:
        # both card number AND set total must match OCR.
        elif gap > SET_RERANK_MAX_DISTANCE_GAP:
            if not strong_alt:
                continue

        alt_exact = _ocr_number_strong_match(ocr_number, v.expected_number or "") and (
            not ocr_total or not v.expected_total or _ocr_number_strong_match(ocr_total, str(v.expected_total))
        )
        if best_alt_idx is None or (alt_exact and not best_alt_exact):
            best_alt_idx = i
            best_alt_exact = alt_exact
        if best_alt_exact:
            break

    if best_alt_idx is not None:
        reranked = list(scored)
        reranked[0], reranked[best_alt_idx] = reranked[best_alt_idx], reranked[0]
        return reranked, verifications, True

    return scored, verifications, False


def search_by_name(
    conn,
    ocr_name: str,
    set_ids: list[str] | None,
    language: str = "en",
    supertype: str | None = None,
    excluded_set_ids: frozenset[str] | None = None,
    game: str = "pokemon",
) -> list:
    """Search DB for cards matching OCR name, trying full string then individual words.

    Falls back to prefix matching (drop last 2 chars) for OCR typos like
    'Jiracni' → 'Jirac' which matches 'Jirachi'.
    """
    if excluded_set_ids is None:
        excluded_set_ids = DEFAULT_EXCLUDED_SET_IDS

    cleaned_words = []
    raw_words = ocr_name.split()
    for w in raw_words:
        clean = re.sub(r"[^a-zA-ZéÉ]", "", w)
        if len(clean) >= 5 and clean.lower() != ocr_name.lower():
            cleaned_words.append(clean)
            parts = re.findall(r"[A-Z][a-z]+", clean)
            for p in parts:
                if len(p) >= 5 and p != clean:
                    cleaned_words.append(p)
    for i in range(len(raw_words) - 1):
        pair = re.sub(r"[^a-zA-ZéÉ ]", "", raw_words[i] + " " + raw_words[i + 1]).strip()
        if len(pair) >= 8 and pair.lower() != ocr_name.lower():
            cleaned_words.append(pair)
    cleaned_words.sort(key=len, reverse=True)
    search_terms = [ocr_name, *cleaned_words]

    excl_ph = ",".join("?" for _ in excluded_set_ids) if excluded_set_ids else ""
    excl_params = list(excluded_set_ids) if excluded_set_ids else []

    def _query(like_term: str, *, exact: bool = False) -> list:
        qp = ["name = ? COLLATE NOCASE" if exact else "name LIKE ?", "language = ?", "game = ?"]
        p: list = [like_term if exact else f"%{like_term}%", language, game]
        if supertype:
            qp.append("supertype = ?")
            p.append(supertype)
        if set_ids:
            placeholders = ",".join("?" for _ in set_ids)
            qp.append(f"set_id IN ({placeholders})")
            p.extend(set_ids)
        if excl_ph:
            qp.append(f"set_id NOT IN ({excl_ph})")
            p.extend(excl_params)
        qp.append("phash IS NOT NULL")
        return conn.execute(
            f"SELECT id, phash FROM cards WHERE {' AND '.join(qp)} LIMIT 200",
            p,
        ).fetchall()

    for i, term in enumerate(search_terms):
        # Real short names (N, AZ, Mew, Muk) remain searchable, but only as a
        # complete title; a three-letter OCR fragment must not become `%sin%`.
        compact = re.sub(r"[^a-zA-ZéÉ]", "", term)
        rows = _query(term, exact=i == 0 and len(compact) <= 4)
        if rows:
            return rows

    for term in cleaned_words:
        if len(term) >= 6:
            prefix = term[: len(term) - 2]
            rows = _query(prefix)
            if rows:
                return rows

    # Shorter prefix for transposition errors (e.g. "serpreio" → "serp" matches "Serperior")
    for term in cleaned_words:
        if len(term) >= 7:
            prefix = term[:4]
            if not prefix.isalpha():
                continue
            rows = _query(prefix)
            if rows:
                return rows

    # OCR often confuses I/l — try swapping and re-searching
    for term in cleaned_words:
        if "l" in term.lower():
            swapped = term.replace("l", "I").replace("L", "I")
            if swapped != term:
                rows = _query(swapped)
                if rows:
                    return rows

    return []


def ocr_verify_and_rerank(
    card_image: Image.Image,
    scored: list[StrategyResult],
    card_hashes: dict[str, dict],
    set_ids: list[str] | None = None,
    text_info: dict | None = None,
    max_search_distance: int = MAX_SEARCH_DISTANCE,
    language: str = "en",
    top_confidence: float = 100.0,
    supertype: str | None = None,
    card_names_raw: dict[str, str] | None = None,
) -> tuple[list[StrategyResult], bool] | None:
    """
    Use OCR to extract card name, then check if any phash candidate matches
    that name. If not, search the DB for cards with that name and add them.
    Returns (reranked_list, set_number_matched) or None if OCR didn't help.
    """
    try:
        if text_info is None:
            text_info = extract_card_text(card_image)
        ocr_name = (text_info.get("name") or "").strip()
        if not ocr_name or len(ocr_name) < 3:
            return None

        ocr_name_lower = ocr_name.lower()

        # A name made up only of generic stage/supertype words (e.g. the "BASIC"
        # stage pill on a Pokémon misread as the title) carries no identity.
        # Letting it through anchors a DB name-search on "%Basic%"/"%Energy%"
        # that can override a correct phash match (Numel -> Basic Darkness Energy).
        name_tokens = re.findall(r"[a-zé]{2,}", ocr_name_lower)
        if not name_tokens or all(t in _GENERIC_WORDS for t in name_tokens):
            return None

        def _names_match(ocr: str, db_name: str) -> bool:
            if _names_match_strict(ocr, db_name):
                return True
            ocr_norm = " ".join(ocr.lower().replace("_", " ").split())
            db_norm = " ".join(db_name.lower().split())
            for word in ocr_norm.split():
                w = re.sub(r"[^a-z]", "", word)
                if len(w) >= 5 and w not in _GENERIC_WORDS and (w in db_norm or db_norm in w):
                    return True
            return False

        scored_ids = [s.card_id for s in scored]
        # Defer opening a connection until a query actually needs one — the
        # candidate names usually come from the in-memory index, and the
        # common early-return paths below never reach search_by_name.
        conn = None
        try:
            if card_names_raw is not None:
                name_by_id = {cid: card_names_raw[cid] for cid in scored_ids if cid in card_names_raw}
            else:
                conn = get_connection()
                ph = ",".join("?" for _ in scored_ids)
                name_rows = conn.execute(
                    f"SELECT id, name FROM cards WHERE id IN ({ph})",
                    scored_ids,
                ).fetchall()
                name_by_id = {r["id"]: r["name"] for r in name_rows}

            # Use strict matching (full-name containment) for the ambiguity
            # check.  Word-level matching is too broad — e.g. "energy" matches
            # every energy card even when the OCR reads "Gift Energy".
            strict_count = sum(
                1
                for sr in scored
                if name_by_id.get(sr.card_id) and _names_match_strict(ocr_name_lower, name_by_id[sr.card_id])
            )
            if strict_count > len(scored) // 2 and strict_count > 1:
                logger.debug(
                    "OCR name '%s' strictly matches %d/%d candidates — too ambiguous, skipping rerank",
                    ocr_name,
                    strict_count,
                    len(scored),
                )
                return None

            for i, sr in enumerate(scored):
                db_name = name_by_id.get(sr.card_id)
                if not db_name or not _names_match(ocr_name_lower, db_name):
                    continue
                if i == 0:
                    return None
                strict_name = _names_match_strict(ocr_name_lower, db_name)
                # Evolution labels are stripped before this stage. A surviving
                # strict title read can recover Trainer cards whose artwork hashes
                # poorly; fuzzy matches still require credible visual support.
                if not strict_name and sr.combined_distance > SET_RERANK_MAX_PROMOTED_DISTANCE:
                    continue
                reranked = list(scored)
                reranked[0], reranked[i] = reranked[i], reranked[0]
                return (reranked, False)

            if conn is None:
                conn = get_connection()
            rows = search_by_name(conn, ocr_name, set_ids, language=language, supertype=supertype)
            if not rows:
                return None

            best_qh = scored[0].query_hashes if scored else None
            if not best_qh:
                return None

            name_matches = []
            for row in rows:
                try:
                    stored_hash = hex_to_int(row["phash"])
                    dist = _hamming(stored_hash, best_qh["phash"])
                    name_matches.append(StrategyResult(row["id"], float(dist), dist, best_qh))
                except (ValueError, TypeError):
                    continue

            if not name_matches:
                return None

            name_matches.sort(key=lambda x: x.combined_distance)
            best_name_match = name_matches[0]

            ocr_set_raw = (text_info.get("set_number") or "").strip() if text_info else ""
            ocr_num = ocr_set_raw.split("/")[0].strip() if "/" in ocr_set_raw else ocr_set_raw
            set_number_matched = False
            if ocr_num:
                nm_ids = [nm.card_id for nm in name_matches]
                lookup_ids = nm_ids + ([scored[0].card_id] if scored else [])
                nm_ph = ",".join("?" for _ in lookup_ids)
                nm_rows = conn.execute(
                    f"SELECT id, name, number, set_printed_total FROM cards WHERE id IN ({nm_ph})",
                    lookup_ids,
                ).fetchall()
                nm_num_map = {r["id"]: r for r in nm_rows}
                ocr_total = ocr_set_raw.split("/")[1].strip() if "/" in ocr_set_raw else None

                # When the OCR'd set total matches the incumbent top's printed
                # total, the total read is trustworthy — a challenger whose own
                # total contradicts it is being promoted on a suspect number read.
                inc_row = nm_num_map.get(scored[0].card_id) if scored else None
                incumbent_total_corroborated = bool(
                    ocr_total
                    and inc_row
                    and inc_row["set_printed_total"]
                    and _ocr_number_fuzzy_match(ocr_total, str(inc_row["set_printed_total"]))
                )

                for nm in name_matches:
                    r = nm_num_map.get(nm.card_id)
                    if not r:
                        continue
                    # Only consider DB matches whose name is consistent with
                    # the OCR name — prevents generic terms like "Energy"
                    # from pulling in unrelated cards (e.g. "Double Rainbow
                    # Energy") that happen to share a collector number.
                    if not _names_match(ocr_name_lower, r["name"]):
                        continue
                    if _ocr_number_fuzzy_match(ocr_num, r["number"]) or ocr_number_padded_match(
                        ocr_num, r["number"], r["set_printed_total"], ocr_total
                    ):
                        total_available = ocr_total and r["set_printed_total"]
                        total_ok = total_available and _ocr_number_fuzzy_match(ocr_total, str(r["set_printed_total"]))
                        if total_ok:
                            best_name_match = nm
                            set_number_matched = True
                            break
                        if total_available and incumbent_total_corroborated:
                            # This candidate's total contradicts an OCR total that
                            # corroborates the incumbent top (e.g. "109/078" read on
                            # a 078-total card must not promote a #109 card from a
                            # 091-total set). Number-only evidence is not enough.
                            continue
                        if normalize_card_number(ocr_num) == normalize_card_number(r["number"]):
                            best_name_match = nm
                            # Exact number + strict name is strong evidence even
                            # when the OCR total is wrong (common on holo cards).
                            if not total_available or _names_match_strict(ocr_name_lower, r["name"]):
                                set_number_matched = True
                            break

                if not set_number_matched and incumbent_total_corroborated:
                    br = nm_num_map.get(best_name_match.card_id)
                    if (
                        br
                        and br["set_printed_total"]
                        and not _ocr_number_fuzzy_match(ocr_total, str(br["set_printed_total"]))
                    ):
                        # Name-only promotion of a total-contradicted candidate over
                        # a total-corroborated top: the OCR name is the suspect read
                        # (e.g. "Evolves from Charmander" grabbed as the title).
                        return None

            low_confidence = top_confidence < 30.0
            moderate_confidence = top_confidence < 60.0
            if set_number_matched:
                effective_max_dist = 64
            elif low_confidence:
                effective_max_dist = max_search_distance + 6
            elif moderate_confidence:
                effective_max_dist = max_search_distance + 4
            else:
                effective_max_dist = max_search_distance
            # When name + exact number match at low confidence, phash distance
            # is unreliable — allow a larger threshold.
            if low_confidence and not set_number_matched:
                r = nm_num_map.get(best_name_match.card_id) if ocr_num else None
                if r and normalize_card_number(ocr_num) == normalize_card_number(r["number"]):
                    if _names_match_strict(ocr_name_lower, r["name"]):
                        effective_max_dist = max(effective_max_dist, max_search_distance + 12)
            if best_name_match.combined_distance >= effective_max_dist:
                return None

            if set_number_matched:
                pass
            elif scored and best_name_match.combined_distance > scored[0].combined_distance + (
                SET_RERANK_MAX_DISTANCE_GAP_DEFINITIVE if low_confidence else SET_RERANK_MAX_DISTANCE_GAP_STRONG
            ):
                return None

            all_ids = [row["id"] for row in rows] + scored_ids
            ph_all = ",".join("?" for _ in all_ids)
            all_name_rows = conn.execute(
                f"SELECT id, name FROM cards WHERE id IN ({ph_all})",
                all_ids,
            ).fetchall()
            names_by_id = {r["id"]: r["name"] for r in all_name_rows}
            db_names = {names_by_id[row["id"]].lower().strip() for row in rows if row["id"] in names_by_id}
            for sr in scored:
                n = names_by_id.get(sr.card_id)
                if n and n.lower().strip() in db_names and sr.combined_distance < best_name_match.combined_distance:
                    best_name_match = sr

            reranked = [best_name_match] + [s for s in scored if s.card_id != best_name_match.card_id]
            return (reranked[: len(scored)], set_number_matched)

        finally:
            if conn is not None:
                conn.close()

    except (ValueError, RuntimeError, OSError, TypeError) as e:
        logger.debug("OCR verify/rerank failed: %s", e, exc_info=True)
        return None


def ocr_only_identification(
    card_image: Image.Image,
    set_ids: list[str] | None = None,
    language: str = "en",
    text_info: dict | None = None,
    supertype: str | None = None,
    excluded_set_ids: frozenset[str] | None = None,
    game: str = "pokemon",
    visual_candidate_ids: set[str] | None = None,
) -> IdentificationResponse:
    """Last resort: identify purely by OCR text matching.

    ``visual_candidate_ids`` — card ids the phash stage surfaced; used to
    break ties when a number-only match is ambiguous across sets.
    """
    try:
        if text_info is None:
            text_info = extract_card_text(card_image)

        ocr_name = (text_info.get("name") or "").strip()
        ocr_set = (text_info.get("set_number") or "").strip()
        name_terms = []
        if ocr_name:
            import re as _re

            raw_words = ocr_name.split()
            cleaned_words = [_re.sub(r"[^a-zA-ZéÉ]", "", w) for w in raw_words]

            _noise = frozenset(
                {
                    "basic",
                    "stage",
                    "mega",
                    "break",
                    "level",
                    "vstar",
                    "vmax",
                    "item",
                    "trainer",
                    "supporter",
                    "stadium",
                    "evolve",
                    "evolves",
                    "from",
                    "into",
                    "energy",
                    "special",
                    # The name crop on older Pokemon cards can catch the
                    # "Basic Pokemon" stage label while missing the actual
                    # card name. Treating this as a name search makes the
                    # unordered `%Pokemon%` query pick an arbitrary Trainer
                    # such as Pokemon Breeder and override the visual match.
                    "pokemon",
                    "pokémon",
                }
            )
            words = []
            for cleaned in cleaned_words:
                if len(cleaned) >= 5 and cleaned.lower() not in _noise:
                    words.append(cleaned)
                    camel_parts = _re.findall(r"[A-Z][a-z]{3,}", cleaned)
                    words.extend(p for p in camel_parts if len(p) >= 5 and p != cleaned)

            # Preserve regional/form qualifiers by trying adjacent meaningful
            # words before the individual base name ("Hisuian Arcanine").
            for i in range(len(cleaned_words) - 1):
                a, b = cleaned_words[i], cleaned_words[i + 1]
                if len(a) >= 5 and len(b) >= 5 and a.lower() not in _noise and b.lower() not in _noise:
                    words.append(f"{a} {b}")

            # Concatenate adjacent fragments when at least one is short. OCR
            # often inserts a space just after the first two or three letters
            # of a name (e.g. "Pi ncure" for Pincurchin). The joined fragment
            # can then reach the prefix fallback below. Requiring a short side
            # avoids inventing compounds from ordinary multi-word card names.
            for i in range(len(cleaned_words) - 1):
                a, b = cleaned_words[i], cleaned_words[i + 1]
                if (
                    len(a) >= 2
                    and len(b) >= 2
                    and (len(a) <= 4 or len(b) <= 4)
                    and a.lower() not in _noise
                    and b.lower() not in _noise
                ):
                    combined = a + b
                    if len(combined) >= 5:
                        words.append(combined)

            seen = set()
            unique = []
            for w in words:
                if w.lower() not in seen:
                    seen.add(w.lower())
                    unique.append(w)
            unique.sort(key=len, reverse=True)
            name_terms = unique

        if not name_terms and not ocr_set:
            raise ValueError("No text extracted")

        ocr_number: str | None = None
        ocr_total: str | None = None
        if ocr_set and "/" in ocr_set:
            parts = ocr_set.split("/")
            ocr_number = parts[0].strip()
            ocr_total = parts[1].strip() if len(parts) > 1 else None
        elif ocr_set:
            ocr_number = ocr_set.strip()

        def _pick_best_row(rows: list, confidence: float, method: str = "ocr_only") -> IdentificationResponse | None:
            if not rows:
                return None
            candidates = rows
            if ocr_total:
                norm_total = re.sub(r"[^0-9]", "", ocr_total).lstrip("0") or "0"
                total_filtered = [r for r in rows if str(dict(r).get("set_printed_total", "")) == norm_total]
                if total_filtered:
                    candidates = total_filtered
                # A strong name query can survive a bad set-number crop. On
                # reverse holos Tesseract may read 077/202 as 0/0220 while the
                # name still cleanly reads "Pincurchina"; rejecting the name
                # result here drops us into a blind visual guess. Number-only
                # lookup has no name anchor and must retain the strict gate.
                elif method == "ocr_only_number" and not re.search(r"[A-Za-z]", ocr_number or ""):
                    return None
            best_row = candidates[0]
            number_picked = False
            if ocr_number and len(candidates) > 1:
                norm_ocr = normalize_card_number(ocr_number)
                exact_match = None
                total_match = None
                fuzzy_match = None
                dropped_digit = (
                    ocr_total
                    and norm_ocr != normalize_card_number(ocr_total)
                    and normalize_card_number(ocr_total).endswith(norm_ocr)
                )
                for row in candidates:
                    num = dict(row).get("number", "")
                    norm_num = normalize_card_number(num)
                    if norm_num == norm_ocr:
                        exact_match = row
                    elif dropped_digit and norm_num == normalize_card_number(ocr_total):
                        total_match = row
                    elif fuzzy_match is None and _ocr_number_fuzzy_match(ocr_number, num):
                        fuzzy_match = row
                picked = total_match or exact_match
                if picked is None and fuzzy_match is not None:
                    fuzzy_id = dict(fuzzy_match).get("id")
                    # Fuzzy digits alone must not overrule the visual stage.
                    # Retain the rescue when phash found nothing, or when both
                    # signals independently point at the same fuzzy row.
                    if not visual_candidate_ids or fuzzy_id in visual_candidate_ids:
                        picked = fuzzy_match
                if picked is not None:
                    best_row = picked
                    number_picked = True
                    confidence = min(confidence + 5.0, 70.0)
            # A name-only OCR match such as "Beldum" can return dozens of
            # printings in arbitrary database order. Prefer a matching row the
            # visual stage already surfaced instead of replacing it with the
            # first same-name reprint. Number/total evidence above remains
            # authoritative when OCR successfully read it.
            if not number_picked and visual_candidate_ids:
                visual_row = next((r for r in candidates if dict(r).get("id") in visual_candidate_ids), None)
                if visual_row is not None:
                    best_row = visual_row
            card = Card.from_row(dict(best_row))
            return IdentificationResponse(
                top_match=IdentificationResult(
                    card=card,
                    confidence=confidence,
                    phash_distance=999,
                    method=method,
                ),
                needs_review=True,
            )

        _excl = excluded_set_ids if excluded_set_ids is not None else DEFAULT_EXCLUDED_SET_IDS
        _excl_ph = ",".join("?" for _ in _excl) if _excl else ""
        _excl_params = list(_excl) if _excl else []

        conn = get_connection()
        try:

            def _query(like_term: str) -> list:
                qp = ["language = ?", "name LIKE ?", "game = ?"]
                p: list[str] = [language, like_term, game]
                if supertype:
                    qp.append("supertype = ?")
                    p.append(supertype)
                if set_ids:
                    ph = ",".join("?" for _ in set_ids)
                    qp.append(f"set_id IN ({ph})")
                    p.extend(set_ids)
                if _excl_ph:
                    qp.append(f"set_id NOT IN ({_excl_ph})")
                    p.extend(_excl_params)
                return conn.execute(
                    f"SELECT * FROM cards WHERE {' AND '.join(qp)} LIMIT 50",
                    p,
                ).fetchall()

            for term in name_terms:
                rows = _query(f"%{term}%")
                result = _pick_best_row(rows, 60.0)
                if result:
                    return result

            # I/l OCR confusion — try before prefix matching to avoid
            # false positives from truncated fragments
            for term in name_terms:
                if "l" in term.lower():
                    swapped = term.replace("l", "I").replace("L", "I")
                    if swapped != term:
                        rows = _query(f"%{swapped}%")
                        result = _pick_best_row(rows, 55.0)
                        if result:
                            return result

            for term in name_terms:
                if len(term) >= 6:
                    prefix = term[: len(term) - 2]
                    rows = _query(f"%{prefix}%")
                    result = _pick_best_row(rows, 50.0)
                    if result:
                        return result

            # When name OCR fails completely, try matching by set number alone.
            # Require exact total match to avoid false positives — without a
            # name to anchor, fuzzy total matching produces too many candidates.
            if ocr_number and ocr_total:
                norm_total = re.sub(r"[^0-9]", "", ocr_total).lstrip("0") or "0"
                qp = ["language = ?", "CAST(set_printed_total AS TEXT) = ?", "game = ?"]
                p: list[str] = [language, norm_total, game]
                if supertype:
                    qp.append("supertype = ?")
                    p.append(supertype)
                if set_ids:
                    ph = ",".join("?" for _ in set_ids)
                    qp.append(f"set_id IN ({ph})")
                    p.extend(set_ids)
                if _excl_ph:
                    qp.append(f"set_id NOT IN ({_excl_ph})")
                    p.extend(_excl_params)
                candidates = conn.execute(
                    f"SELECT * FROM cards WHERE {' AND '.join(qp)} LIMIT 5000",
                    p,
                ).fetchall()
                matching = [
                    row
                    for row in candidates
                    if _ocr_number_fuzzy_match(ocr_number, dict(row).get("number", ""))
                    or ocr_number_padded_match(ocr_number, dict(row).get("number", ""), norm_total)
                ]
                # A promo's alphanumeric number is not evidence for a scan that
                # produced no letters. Fuzzy matching compares character by
                # character, so "112" scores a single substitution against "S12"
                # — the tail of "HGSS12" — and a Celebrations 012/025 scan
                # resolved to an HGSS Black Star promo (both sets carry a
                # catalog printed_total of 25, so the denominator could not
                # separate them). Plain-numeric candidates win whenever the pool
                # has any; a pool made only of lettered numbers (Trainer Gallery
                # "TG01/TG30") keeps its old behaviour, since dropping it would
                # leave nothing at all.
                if not re.search(r"[A-Za-z]", ocr_number):
                    numeric_rows = [
                        row for row in matching if not re.search(r"[A-Za-z]", str(dict(row).get("number", "")))
                    ]
                    if numeric_rows:
                        matching = numeric_rows
                # A candidate the phash stage already surfaced wins outright:
                # number + total + visual proximity is three agreeing signals,
                # stronger than an exact digit read with no visual support
                # (OCR misreads padded leading zeros — "004/159" as "104/159").
                visual_rows = [row for row in matching if dict(row).get("id") in (visual_candidate_ids or ())]
                if visual_rows:
                    result = _pick_best_row(visual_rows, 45.0, method="ocr_only_number")
                    if result:
                        return result
                # Several sets can share a printed total (e.g. Crown Zenith and
                # Journey Together are both /159), leaving multiple cards that
                # match the OCR'd number equally well. With no corroboration a
                # blind pick across sets is a guess — keep it, but at low
                # confidence.
                norm_ocr_num = normalize_card_number(ocr_number)
                exact_rows = [
                    row for row in matching if normalize_card_number(dict(row).get("number", "")) == norm_ocr_num
                ]
                pool = exact_rows or matching
                pool_set_ids = {dict(row).get("set_id") for row in pool}
                if not exact_rows and len(pool_set_ids) > 1:
                    # Digits that only fuzzy-match, spread over several sets,
                    # with neither a visual candidate nor an exact read to
                    # anchor them — the blind pick below is a coin flip between
                    # sets. The name crop is the one signal left: a single
                    # one-character miss ("Kerneas" for "Xerneas") is invisible
                    # to the substring searches above but still names the card
                    # once the printed total has narrowed the field.
                    named = [row for row in pool if _ocr_name_arbitrates(name_terms, dict(row).get("name", ""))]
                    if len(named) == 1:
                        result = _pick_best_row(named, 50.0, method="ocr_only_number")
                        if result:
                            return result
                confidence = 25.0 if len(pool_set_ids) > 1 else 40.0
                result = _pick_best_row(pool, confidence, method="ocr_only_number")
                if result:
                    return result
        finally:
            conn.close()

    except (ValueError, RuntimeError, OSError, TypeError) as e:
        logger.debug("OCR-only identification failed: %s", e, exc_info=True)

    return IdentificationResponse(
        top_match=IdentificationResult(
            card=Card(id="unknown", name="Unknown", number="", set_id="", set_name=""),
            confidence=0.0,
            phash_distance=999,
            method="none",
        ),
        needs_review=True,
    )


def _set_scope_prints_totals(conn, qp: list[str], p: list[str]) -> bool:
    """True when every catalog number in scope is a printed ``number/total`` pair.

    Only then is a bare OCR read necessarily a partial capture. Sets that store
    bare numerators (most English sets, and promos printing no total) keep the
    bare-number path they rely on.
    """
    where = " AND ".join(qp)
    (paired,) = conn.execute(f"SELECT COUNT(*) FROM cards WHERE {where} AND number LIKE '%/%'", p).fetchone()
    if not paired:
        return False
    (bare,) = conn.execute(f"SELECT COUNT(*) FROM cards WHERE {where} AND number NOT LIKE '%/%'", p).fetchone()
    return not bare


def set_number_lookup(
    raw_set_number: str,
    language: str,
    set_ids: list[str] | None = None,
    game: str = "pokemon",
) -> IdentificationResponse | None:
    """Look up a card directly from an unambiguous printed number/total.

    This is primarily the CJK fallback, but also rescues very low-confidence
    English foil scans when artwork hashing and name OCR both fail.
    """
    if not raw_set_number:
        return None

    conn = get_connection()
    try:
        qp = ["language = ?", "game = ?"]
        p: list[str] = [language, game]
        if set_ids:
            ph = ",".join("?" for _ in set_ids)
            qp.append(f"set_id IN ({ph})")
            p.extend(set_ids)

        # A bare read against a set that always prints "number/total" means OCR
        # caught only part of the printed pair, and the fragment routinely names
        # a real but different card: the Chinese Gem Pack scans read "202" out
        # of a printed 0503/14, which then resolved to 0202/14 — a different
        # Pokemon — and outranked the artwork at 65%. Measured over the 84
        # Chinese fixtures, every bare read was wrong (0/4) while 80 pair reads
        # carried the correct numerator, so there is nothing to lose by
        # declining them.
        if "/" not in raw_set_number and _set_scope_prints_totals(conn, qp, p):
            return None

        # Pokemon card rows normally store only the numerator (``77``), while
        # OCR returns the printed pair (``077/202``). Match those fields
        # separately and only trust a catalog-wide unique result.
        if "/" in raw_set_number:
            raw_number, raw_total = (part.strip() for part in raw_set_number.split("/", 1))
            total = normalize_card_number(raw_total)
            if total.isdigit():
                pair_rows = conn.execute(
                    f"SELECT * FROM cards WHERE {' AND '.join(qp)} AND CAST(set_printed_total AS TEXT) = ? LIMIT 1000",
                    [*p, total],
                ).fetchall()
                pair_matches = [
                    row
                    for row in pair_rows
                    if normalize_card_number(dict(row).get("number", "")) == normalize_card_number(raw_number)
                ]
                if len(pair_matches) == 1:
                    card = Card.from_row(dict(pair_matches[0]))
                    return IdentificationResponse(
                        top_match=IdentificationResult(
                            card=card,
                            confidence=65.0,
                            phash_distance=999,
                            method="set_number_lookup",
                        ),
                        needs_review=True,
                    )

        # Try exact match on the full number string first
        qp_exact = [*qp, "number = ?"]
        p_exact = [*p, raw_set_number]
        rows = conn.execute(
            f"SELECT * FROM cards WHERE {' AND '.join(qp_exact)} LIMIT 5",
            p_exact,
        ).fetchall()

        if not rows:
            # Try fuzzy: OCR might read "0601/07" as "601/07" etc
            norm = (
                normalize_card_number(raw_set_number.split("/")[0])
                if "/" in raw_set_number
                else normalize_card_number(raw_set_number)
            )
            qp_like = [*qp, "number LIKE ?"]
            p_like = [*p, f"%{norm}%"]
            rows = conn.execute(
                f"SELECT * FROM cards WHERE {' AND '.join(qp_like)} LIMIT 50",
                p_like,
            ).fetchall()
            if "/" in raw_set_number:
                ocr_total = raw_set_number.split("/")[1].strip()
                rows = [
                    r
                    for r in rows
                    if "/" in dict(r).get("number", "")
                    and normalize_card_number(dict(r)["number"].split("/")[1]) == normalize_card_number(ocr_total)
                ]

        if not rows:
            return None

        # Pick the best row — prefer exact number match
        best_row = rows[0]
        if len(rows) > 1:
            for r in rows:
                if dict(r).get("number", "").strip() == raw_set_number.strip():
                    best_row = r
                    break

        # Without a set to anchor it, a bare numerator like "6" matches a row in
        # nearly every set, so whichever one the catalog scan hands back first is
        # arbitrary — and at 65% it would outrank the real visual match. Only a
        # number that is unique catalog-wide identifies a card on its own.
        if not set_ids:
            number = dict(best_row).get("number", "")
            (rival_count,) = conn.execute(
                f"SELECT COUNT(*) FROM cards WHERE {' AND '.join([*qp, 'number = ?'])}",
                [*p, number],
            ).fetchone()
            if rival_count > 1:
                return None

        card = Card.from_row(dict(best_row))
        return IdentificationResponse(
            top_match=IdentificationResult(
                card=card,
                confidence=65.0,
                phash_distance=999,
                method="set_number_lookup",
            ),
            needs_review=True,
        )
    except Exception as e:
        logger.debug("Set number lookup failed: %s", e)
        return None
    finally:
        conn.close()
