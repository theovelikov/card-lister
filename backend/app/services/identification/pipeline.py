"""Pipeline stages for card identification.

Extracted from CardIdentifier._build_response to keep the orchestrator thin.
"""

from __future__ import annotations

import logging

from PIL import Image

from app.services.ocr import extract_set_number_only
from app.services.preprocessing import extract_card_from_scan

from .energy_color import _card_energy_type, rerank_energy_by_color
from .energy_symbol import rerank_energy_by_symbol
from .hashing import StrategyResult, _hamming, compute_confidence
from .ocr_number_matching import (
    IDENTICAL_ART_MAX_GAP,
    IDENTICAL_ART_MAX_REF_DISTANCE,
    SET_RERANK_MAX_DISTANCE_GAP_STRONG,
    _ocr_number_strong_match,
    normalize_card_number,
    ocr_total_prefix_match,
)
from .ocr_reranking import ocr_verify_and_rerank, verify_and_rerank_by_set

logger = logging.getLogger(__name__)

_REPRINT_SET_IDS = frozenset(
    {
        "mcap",
        "ppsc",
        "ppp",
        "ttbb",
        "ttbb23",
        "ttbb24",
        "MC",
        "SI",
    }
)
_REPRINT_PENALTY = 1.0
_STAMPED_PENALTY = 1.0


def merge_strategy_results(
    strategies: list[tuple[str, list[StrategyResult]]],
    card_set_ids: dict[str, str],
    card_variants: dict[str, str | None],
    cross_strategy_weight: float,
    internal_limit: int,
) -> tuple[list[StrategyResult], str]:
    """Merge results across strategies using cross-strategy blending.

    Returns (scored list, best_strategy_name).
    """
    card_distances: dict[str, list[tuple[float, int, dict, str]]] = {}
    for strat_name, strat_results in strategies:
        for sr in strat_results:
            card_distances.setdefault(sr.card_id, []).append(
                (sr.combined_distance, sr.main_distance, sr.query_hashes, strat_name)
            )

    w = cross_strategy_weight
    merged: dict[str, tuple[float, int, dict, str]] = {}
    for card_id, entries in card_distances.items():
        entries.sort(key=lambda x: x[0])
        best_dist, best_main, best_qh, best_strat = entries[0]
        if len(entries) >= 2:
            blended = best_dist * (1 - w) + entries[1][0] * w
        else:
            blended = best_dist
        merged[card_id] = (blended, best_main, best_qh, best_strat)

    scored = []
    for cid, (comb, md, qh, _) in merged.items():
        if card_set_ids.get(cid) in _REPRINT_SET_IDS:
            comb = comb + _REPRINT_PENALTY
        if card_variants.get(cid):
            comb = comb + _STAMPED_PENALTY
        scored.append(StrategyResult(cid, comb, md, qh))
    scored.sort(key=lambda x: x.combined_distance)
    scored = scored[:internal_limit]

    best_strategy_name = merged[scored[0].card_id][3] if scored else "unknown"
    return scored, best_strategy_name


def _hp_indicates_pokemon(text_info: dict | None) -> bool:
    """True if OCR read a plausible HP value — only Pokémon cards have HP.

    HP is the single most reliable Pokémon/Trainer discriminator: the HP region
    OCR (``ocr.py:_extract_hp``) only matches ``<n> HP`` / ``HP <n>`` patterns,
    which never appear on Trainer or Energy cards.
    """
    if not text_info:
        return False
    hp = text_info.get("hp")
    return bool(hp and hp.isdigit() and 10 <= int(hp) <= 400)


def infer_supertype(
    scored: list[StrategyResult],
    card_names: dict[str, str],
    text_info: dict | None = None,
    card_supertypes: dict[str, str | None] | None = None,
    visual_confidence: float | None = None,
) -> str | None:
    """Infer the scanned card's supertype for OCR constraints.

    A plausible OCR'd HP value is a definitive Pokémon signal and takes
    priority. Otherwise fall back to the energy-cluster heuristic over hash
    candidates (Trainer scans are not detected — no banner OCR).
    """
    if _hp_indicates_pokemon(text_info):
        return "Pokémon"
    if not scored:
        return None
    top_n = scored[: min(len(scored), 5)]
    if card_supertypes:
        known = [card_supertypes.get(s.card_id) for s in top_n]
        # Trainer artwork has no HP/type marker, so a strong visual consensus is
        # useful only when the visual hit itself is credible. A low-confidence
        # cluster of unrelated Trainers must not circularly exclude a Pokémon
        # name recovered by OCR.
        # Do not infer Pokémon this way for the same circularity reason.
        if (
            (visual_confidence is None or visual_confidence >= 30.0)
            and known[0] == "Trainer"
            and top_n[0].combined_distance <= 12.0
            and sum(t == "Trainer" for t in known) >= max(3, (len(top_n) * 3 + 4) // 5)
        ):
            return "Trainer"
    energy_count = sum(1 for s in top_n if _card_energy_type(card_names.get(s.card_id, "")) is not None)
    if energy_count >= len(top_n) // 2:
        return "Energy"
    return None


def apply_supertype_guard(
    scored: list[StrategyResult],
    scan_supertype: str | None,
    card_supertypes: dict[str, str | None],
) -> list[StrategyResult]:
    """Hard-exclude candidates whose supertype conflicts with the scan.

    Only fires when the scan is confidently a Pokémon (HP read by OCR).
    Candidates with a *known* differing supertype (Trainer/Energy) are dropped;
    candidates with an unknown (NULL) supertype are kept as compatible. If
    excluding would empty the list, the original list is returned unchanged so
    over-filtering never produces a no-result.
    """
    if scan_supertype not in ("Pokémon", "Trainer"):
        return scored
    kept = [s for s in scored if card_supertypes.get(s.card_id) in (None, scan_supertype)]
    return kept if kept else scored


def apply_ocr_reranking(
    scored: list[StrategyResult],
    top_confidence: float,
    method: str,
    ocr_image: Image.Image,
    card_hashes: dict[str, dict],
    ocr_fallback_threshold: float,
    ocr_confidence_boost: float,
    best_strategy_name: str,
    set_ids: list[str] | None,
    text_info: dict | None,
    language: str,
    supertype: str | None,
    card_names_raw: dict[str, str] | None = None,
) -> tuple[list[StrategyResult], float, str, dict | None]:
    """Apply OCR-based reranking when confidence is below threshold.

    Returns (scored, top_confidence, method, text_info).
    """
    if not (top_confidence < ocr_fallback_threshold):
        return scored, top_confidence, method, text_info

    ocr_result = ocr_verify_and_rerank(
        ocr_image,
        scored,
        card_hashes,
        set_ids=set_ids,
        text_info=text_info,
        language=language,
        top_confidence=top_confidence,
        supertype=supertype,
        card_names_raw=card_names_raw,
    )
    if ocr_result:
        scored, ocr_set_matched = ocr_result
        base_conf = compute_confidence(scored, 0)
        if ocr_set_matched:
            top_confidence = min(99.0, max(base_conf, 50.0) + ocr_confidence_boost)
        else:
            top_confidence = min(99.0, base_conf + ocr_confidence_boost)
        method = f"phash+ocr({best_strategy_name})"

    return scored, top_confidence, method, text_info


def _refs_indistinguishable(card_hashes: dict[str, dict], id_a: str, id_b: str) -> bool:
    """True when two candidates' stored reference images hash near-identically.

    Missing hashes count as indistinguishable so the legacy (distance-only)
    clustering behavior is preserved for cards without reference data.
    """
    hash_a = (card_hashes.get(id_a) or {}).get("phash")
    hash_b = (card_hashes.get(id_b) or {}).get("phash")
    if hash_a is None or hash_b is None:
        return True
    return _hamming(hash_a, hash_b) <= IDENTICAL_ART_MAX_REF_DISTANCE


def _identical_art_cluster(
    scored: list[StrategyResult],
    card_names: dict[str, str],
    card_set_ids: dict[str, str],
    max_gap: float = IDENTICAL_ART_MAX_GAP,
    card_hashes: dict[str, dict] | None = None,
) -> list[StrategyResult]:
    """Return the unresolvable-by-image reprint cluster, or [].

    A cluster is the top match plus every near-distance candidate that shares the
    top's name, when at least one of those shares the name but differs in set_id —
    i.e. the same card reprinted across sets (e.g. Dreepy in Twilight Masquerade /
    Ascended Heroes / Prismatic Evolutions), where the printed set number is the
    only remaining discriminator. ``max_gap`` is tight on purpose: pixel-identical
    reprints sit within photo noise of each other, so a small gap avoids pulling a
    genuinely-different card into the cluster.

    When ``card_hashes`` is provided, a candidate only joins the cluster if its
    stored reference image is itself near-identical to the top's — a stamped
    variant (Classic Collection gold stamp) is distinguishable by phash and must
    not be collapsed into an "unresolvable" cluster with its original.
    """
    if len(scored) < 2:
        return []
    top = scored[0]
    top_name = (card_names.get(top.card_id) or "").strip()
    if not top_name:
        return []
    top_set = card_set_ids.get(top.card_id)
    cluster = [top]
    has_other_set = False
    for s in scored[1:]:
        if s.combined_distance - top.combined_distance > max_gap:
            break
        if (card_names.get(s.card_id) or "").strip() != top_name:
            continue
        if card_hashes is not None and not _refs_indistinguishable(card_hashes, top.card_id, s.card_id):
            continue
        cluster.append(s)
        if card_set_ids.get(s.card_id) != top_set:
            has_other_set = True
    return cluster if has_other_set else []


def _reprint_ambiguous(
    scored: list[StrategyResult],
    card_names: dict[str, str],
    card_set_ids: dict[str, str],
    max_gap: float = SET_RERANK_MAX_DISTANCE_GAP_STRONG,
) -> bool:
    """True if a near-distance candidate shares the top match's name but a different
    set — i.e. a same-artwork reprint, where the set number is the only discriminator.

    Uses the looser ``SET_RERANK_MAX_DISTANCE_GAP_STRONG`` gap: this only gates the
    "should we bother re-OCRing the set number" deskew-retry, so it can be generous.
    """
    return bool(_identical_art_cluster(scored, card_names, card_set_ids, max_gap))


def _release_sort_key(date_str: str | None) -> str:
    """Sort key for a set's release date (``YYYY/MM/DD`` strings sort lexically).

    Undated cards sort last via a high sentinel so a dated original always wins the
    "earliest print" tiebreak over an undated candidate.
    """
    return date_str or "9999"


def _resolve_cluster_by_total(
    cluster: list[StrategyResult],
    set_verifications: dict,
) -> StrategyResult | None:
    """Resolve an identical-art reprint cluster using the OCR'd set *total* alone.

    The collector number is printed identically-sized but differs across reprints,
    so it collides under fuzzy matching (e.g. 166/198 vs 186/197 both fuzzy-match an
    OCR'd 186). The printed *total* (the ``/NNN`` denominator) is the far stronger
    discriminator: it is the set size and is unique per set, so across a verified
    corpus of 222 same-art mismatches the total contradicted the wrongly-picked twin
    202/212 times while the number alone never uniquely fingered the wrong one.

    This runs only after ``verify_and_rerank_by_set`` declined to rerank — i.e. the
    standard path (which gates on ``number_matches``) could not arbitrate, typically
    because OCR garbled or missed the number even though it read a clean total. We
    promote the *unique* cluster member whose total matched OCR, and only when the
    current top's total is positively contradicted, so a correct top is never
    disturbed. Returns the member to promote, or None when the total is absent,
    ambiguous (matches 0 or >1 members), or does not contradict the top.
    """
    if len(cluster) < 2:
        return None
    top_v = set_verifications.get(cluster[0].card_id)
    # Only act when OCR actually read a total and it does NOT match the top twin.
    if top_v is None or not top_v.ocr_total or top_v.total_matches is not False:
        return None
    matches = [
        s
        for s in cluster
        if (v := set_verifications.get(s.card_id)) is not None and v.total_matches is True and v.expected_total
    ]
    # Exactly one member's total matches OCR — an unambiguous set fingerprint.
    if len(matches) == 1 and matches[0].card_id != cluster[0].card_id:
        return matches[0]
    return None


def _resolve_cluster_by_partial_total(
    cluster: list[StrategyResult],
    set_verifications: dict,
) -> StrategyResult | None:
    """Resolve an identical-art reprint cluster from a *truncated* OCR read of the set total.

    The narrow bottom-strip crop sometimes clips the collector line's leading character, and
    with it the total's last digit — "106/217" comes back as "06/21". ``total_matches`` is
    then False for every candidate (the fuzzy matcher handles phantom digits, not dropped
    ones), so ``_resolve_cluster_by_total`` above finds nothing and the cluster falls through
    to the earliest-print default, which loses to every set that reprints old artwork.

    The clipped read still discriminates when it prefixes exactly one twin's total: "21"
    prefixes 217 (Ascended Heroes) but not 132, 167 or 131. Promote that twin, and abstain
    whenever two or more members stay compatible. Runs only after the exact/fuzzy resolver
    declined, so a member with a genuine ``total_matches`` keeps winning on the stronger
    signal — and any such member still counts here, so it can block a weaker prefix pick.
    """
    if len(cluster) < 2:
        return None
    top_v = set_verifications.get(cluster[0].card_id)
    # Same precondition as the exact resolver: OCR read a total, and it contradicts the top.
    if top_v is None or not top_v.ocr_total or top_v.total_matches is not False:
        return None
    compatible = [
        s
        for s in cluster
        if (v := set_verifications.get(s.card_id)) is not None
        and v.expected_total
        and (v.total_matches is True or ocr_total_prefix_match(top_v.ocr_total, v.expected_total))
    ]
    if len(compatible) == 1 and compatible[0].card_id != cluster[0].card_id:
        return compatible[0]
    return None


def _total_confirms_top(cluster: list[StrategyResult], set_verifications: dict) -> bool:
    """True when the OCR'd set total matches the top twin of a cluster and no other member.

    The resolvers above deliberately only act when the total *contradicts* the top, so they
    stay silent in this case — but silence then hands the cluster to the earliest-print
    default, which would discard the very evidence that confirms the top. Detect it so that
    default can stand down.
    """
    matches = [s for s in cluster if (v := set_verifications.get(s.card_id)) is not None and v.total_matches is True]
    return len(matches) == 1 and matches[0].card_id == cluster[0].card_id


def apply_set_verification(
    scored: list[StrategyResult],
    top_confidence: float,
    method: str,
    ocr_image: Image.Image,
    original_image: Image.Image | None,
    text_info: dict | None,
    use_set_ocr: bool,
    verify_set: bool,
    ocr_pool,
    card_names: dict[str, str] | None = None,
    card_set_ids: dict[str, str] | None = None,
    card_release_dates: dict[str, str | None] | None = None,
    card_hashes: dict[str, dict] | None = None,
    card_numbers: dict[str, str] | None = None,
    card_printed_totals: dict[str, str | None] | None = None,
) -> tuple[list[StrategyResult], float, str, dict, bool, dict | None, bool]:
    """Apply set-number verification and reranking.

    Returns (scored, top_confidence, method, set_verifications, set_reranked,
    set_text, reprint_ambiguous_unresolved).
    """
    set_verifications: dict = {}
    set_reranked = False
    set_text = None
    reprint_ambiguous_unresolved = False

    if not (use_set_ocr and verify_set):
        return scored, top_confidence, method, set_verifications, set_reranked, set_text, reprint_ambiguous_unresolved

    set_text = text_info
    if set_text is None:
        try:
            orig_set_fut = (
                ocr_pool.submit(extract_set_number_only, original_image) if original_image is not None else None
            )
            set_text = extract_set_number_only(ocr_image)
            if orig_set_fut is not None:
                sn = set_text.get("set_number") or ""
                if "/" not in sn:
                    orig_text = orig_set_fut.result()
                    orig_sn = orig_text.get("set_number") or ""
                    if "/" in orig_sn or len(orig_sn) > len(sn):
                        set_text["set_number"] = orig_text["set_number"]
        except Exception as e:
            logger.warning("Lightweight set-number OCR failed: %s", e)
            set_text = {"name": None, "set_number": None, "hp": None}
    elif original_image is not None:
        # The extracted/deskewed image is normally easier to OCR, but its narrow
        # bottom crop can occasionally collapse a three-digit collector number
        # to one digit (for example 086/217 -> 0/714).  In that specific case,
        # retain the collector line read from the uncropped source instead.
        try:
            original_text = extract_set_number_only(original_image)
            current_sn = (set_text.get("set_number") or "").strip()
            original_sn = (original_text.get("set_number") or "").strip()
            current_num = current_sn.split("/", 1)[0].strip()
            original_num = original_sn.split("/", 1)[0].strip()
            if "/" in original_sn and ("/" not in current_sn or len(current_num) <= 1 < len(original_num)):
                set_text = {**set_text, "set_number": original_sn}
        except Exception as e:
            logger.debug("Original-image set-number OCR failed: %s", e)

    scored, set_verifications, set_reranked = verify_and_rerank_by_set(
        ocr_image,
        scored,
        text_info=set_text,
        card_numbers=card_numbers,
        card_printed_totals=card_printed_totals,
    )

    # High-confidence matches skip card extraction, so set-number OCR ran on the raw,
    # un-deskewed scan — which garbles the bottom strip (e.g. "4054/0917" for "54/091")
    # and defeats reranking. For same-artwork reprints, where the set number is the only
    # discriminator, deskew the scan and retry once with the cleaner read.
    if (
        not set_reranked
        and original_image is None
        and card_names is not None
        and card_set_ids is not None
        and _reprint_ambiguous(scored, card_names, card_set_ids)
    ):
        try:
            deskewed = extract_card_from_scan(ocr_image)
            if deskewed.size != ocr_image.size:
                retry_text = extract_set_number_only(deskewed)
                s2, v2, reranked2 = verify_and_rerank_by_set(
                    deskewed,
                    scored,
                    text_info=retry_text,
                    card_numbers=card_numbers,
                    card_printed_totals=card_printed_totals,
                )
                if reranked2:
                    scored, set_verifications, set_reranked = s2, v2, True
                    set_text = retry_text
        except Exception as e:
            logger.warning("Deskew set-verification retry failed: %s", e)

    # Identical-artwork reprint cluster handling, strictly subordinate to the
    # standard number+total rerank above (only runs when set_reranked is False):
    #   1. resolve from the OCR'd set total when it uniquely fingers one twin, then
    #   2. fall back to the earliest-released print + flag-for-review when it can't.
    if not set_reranked and card_names is not None and card_set_ids is not None:
        top_v = set_verifications.get(scored[0].card_id)
        top_ocr_verified = top_v is not None and top_v.verified
        if not top_ocr_verified:
            cluster = _identical_art_cluster(scored, card_names, card_set_ids, card_hashes=card_hashes)
            if len(cluster) >= 2:
                # First, try to resolve the cluster from the OCR'd set *total* — the
                # discriminating signal for same-art reprints (the number collides;
                # the total is unique per set). The standard rerank above gates on
                # number_matches, so a clean total with a garbled number slips
                # through; recover it here as a genuine, verified resolution.
                total_pick = _resolve_cluster_by_total(cluster, set_verifications)
                # Fall back to a clipped read of the same total ("06/21" for "106/217"),
                # which still prefixes exactly one twin often enough to save the cluster.
                partial_total = total_pick is None
                if partial_total:
                    total_pick = _resolve_cluster_by_partial_total(cluster, set_verifications)
                if total_pick is not None:
                    idx = next(i for i, s in enumerate(scored) if s.card_id == total_pick.card_id)
                    reranked = list(scored)
                    reranked[0], reranked[idx] = reranked[idx], reranked[0]
                    scored = reranked
                    set_reranked = True
                    method = f"{method}+{'set_total_partial' if partial_total else 'set_total'}"
                # ...unless the total already singles out the current top, in which case
                # both resolvers stay silent by design and the default below must too:
                # promoting the earliest print would discard the confirming evidence and
                # relabel a new reprint as the original it copies. The read was only fuzzy,
                # so the unverified set verification still forces review either way.
                elif not _total_confirms_top(cluster, set_verifications):
                    # OCR could not arbitrate this identical-artwork cluster. Don't
                    # silently keep whichever twin landed marginally closer to the
                    # photo. Default to the earliest-released print — the canonical
                    # original — and flag for review so the ambiguity surfaces rather
                    # than being committed silently.
                    release_dates = card_release_dates or {}
                    earliest = min(cluster, key=lambda s: _release_sort_key(release_dates.get(s.card_id)))
                    if earliest.card_id != scored[0].card_id:
                        idx = next(i for i, s in enumerate(scored) if s.card_id == earliest.card_id)
                        reranked = list(scored)
                        reranked[0], reranked[idx] = reranked[idx], reranked[0]
                        scored = reranked
                        method = f"{method}+reprint_default"
                    reprint_ambiguous_unresolved = True

    if set_reranked:
        top_confidence = compute_confidence(scored, 0)
        method = f"{method}+set_rerank"
    else:
        top = scored[0]
        top_sv = set_verifications.get(top.card_id)
        if top_sv and top_sv.verified:
            raw_sn = (set_text.get("set_number") or "") if set_text else ""
            ocr_num = raw_sn.split("/")[0].strip() if "/" in raw_sn else raw_sn.strip()
            if ocr_num and _ocr_number_strong_match(ocr_num, top_sv.expected_number or ""):
                if top_sv.total_matches is not False:
                    top_confidence = max(top_confidence, 50.0)
            method = f"{method}+set_verified"

    return scored, top_confidence, method, set_verifications, set_reranked, set_text, reprint_ambiguous_unresolved


def apply_energy_reranking(
    scored: list[StrategyResult],
    top_confidence: float,
    method: str,
    ocr_image: Image.Image,
    card_hashes: dict[str, dict],
    card_names: dict[str, str],
    card_set_ids: dict[str, str],
    card_numbers: dict[str, str],
    language: str,
    text_info: dict | None,
    set_text: dict | None,
    set_verifications: dict,
    use_set_ocr: bool,
    card_printed_totals: dict[str, str | None] | None = None,
    scan_supertype: str | None = None,
) -> tuple[list[StrategyResult], float, str, dict]:
    """Apply color-based energy card reranking with post-verification.

    Returns (scored, top_confidence, method, set_verifications).
    """
    if top_confidence >= 75.0 or scan_supertype == "Pokémon":
        return scored, top_confidence, method, set_verifications

    # A top match that already passed set verification with an exact OCR number
    # read is stronger evidence than either energy heuristic: gold/warm-toned
    # foils land squarely in the fire/fighting hue ranges, so color detection
    # would happily replace a verified Sky Seal Stone 143/159 with a Basic
    # Fighting Energy that contradicts the OCR'd set number.
    top_sv = set_verifications.get(scored[0].card_id)
    top_energy_type = _card_energy_type(card_names.get(scored[0].card_id, ""))
    if top_sv is not None and top_sv.verified and top_energy_type is None:
        sn_source = set_text if set_text is not None else text_info
        raw_sn = (sn_source.get("set_number") or "") if sn_source else ""
        ocr_num = raw_sn.split("/")[0].strip() if "/" in raw_sn else raw_sn.strip()
        if ocr_num and _ocr_number_strong_match(ocr_num, top_sv.expected_number or ""):
            return scored, top_confidence, method, set_verifications

    # Symbol-shape matching is the more reliable basic-energy discriminator (it is
    # immune to the warm-toned holo backgrounds that fool color detection), so try
    # it first and only fall back to color reranking when it is inconclusive.
    symbol_reranked = rerank_energy_by_symbol(ocr_image, scored, card_names)
    if symbol_reranked:
        scored = symbol_reranked
        method = f"{method}+energy_symbol"
    else:
        energy_reranked = rerank_energy_by_color(
            ocr_image,
            scored,
            card_hashes,
            card_names,
            language=language,
        )
        if not energy_reranked:
            return scored, top_confidence, method, set_verifications
        scored = energy_reranked
        method = f"{method}+energy_color"

    top_confidence = max(compute_confidence(scored, 0), 70.0)

    if set_text is None and use_set_ocr:
        try:
            set_text = extract_set_number_only(ocr_image)
        except Exception:
            set_text = None
    if text_info is not None and set_text is None:
        set_text = text_info

    raw_sn = (set_text.get("set_number") or "") if set_text else ""
    if set_text and "/" in raw_sn:
        scored2, sv2, sr2 = verify_and_rerank_by_set(
            ocr_image,
            scored,
            text_info=set_text,
            card_numbers=card_numbers,
            card_printed_totals=card_printed_totals,
        )
        set_verifications.update(sv2)
        if sr2:
            scored = scored2
            top_confidence = compute_confidence(scored, 0)
            method = f"{method}+set_reverify"
    elif raw_sn and "/" not in raw_sn:
        top_name = card_names.get(scored[0].card_id, "")
        top_set = card_set_ids.get(scored[0].card_id, "")
        if top_name and top_set:
            ocr_num = normalize_card_number(raw_sn.strip())
            best_idx = None
            for i, s in enumerate(scored[:10]):
                if card_names.get(s.card_id, "") != top_name or card_set_ids.get(s.card_id, "") != top_set:
                    continue
                card_number = card_numbers.get(s.card_id, "")
                if _ocr_number_strong_match(ocr_num, card_number):
                    best_idx = i
                    break
            if best_idx is not None and best_idx != 0:
                reranked = list(scored)
                reranked[0], reranked[best_idx] = reranked[best_idx], reranked[0]
                scored = reranked
                top_confidence = max(compute_confidence(scored, 0), 70.0)
                method = f"{method}+set_reverify"

    return scored, top_confidence, method, set_verifications
