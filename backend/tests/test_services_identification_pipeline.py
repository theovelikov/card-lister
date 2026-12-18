"""Tests for supertype inference and the supertype guard in the
identification pipeline (app.services.identification.pipeline)."""

from __future__ import annotations

from PIL import Image

import app.services.identification.pipeline as pipeline
from app.models.card import SetVerification
from app.services.identification.hashing import StrategyResult
from app.services.identification.ocr_number_matching import ocr_total_prefix_match
from app.services.identification.pipeline import (
    _identical_art_cluster,
    _release_sort_key,
    _resolve_cluster_by_partial_total,
    _resolve_cluster_by_total,
    _total_confirms_top,
    apply_set_verification,
    apply_supertype_guard,
    infer_supertype,
)


def _sr(card_id: str, dist: float = 5.0) -> StrategyResult:
    return StrategyResult(card_id, dist, int(dist), {"phash": 0})


# ---------- infer_supertype ----------


def test_infer_pokemon_from_hp():
    text_info = {"name": "Tangrowth", "set_number": "25/30", "hp": "130"}
    assert infer_supertype([_sr("a")], {"a": "Tangrowth"}, text_info) == "Pokémon"


def test_infer_hp_overrides_energy_cluster():
    # Even if candidates look like energy, a real HP means the scan is a Pokémon.
    scored = [_sr("e1"), _sr("e2")]
    names = {"e1": "Fire Energy", "e2": "Water Energy"}
    assert infer_supertype(scored, names, {"hp": "70"}) == "Pokémon"


def test_infer_ignores_implausible_hp():
    # Non-energy candidate list so the energy heuristic stays inactive.
    scored = [_sr("a"), _sr("b")]
    names = {"a": "Pikachu", "b": "Raichu"}
    assert infer_supertype(scored, names, {"hp": "9"}) is None
    assert infer_supertype(scored, names, {"hp": "999"}) is None
    assert infer_supertype(scored, names, {"hp": "abc"}) is None


def test_infer_no_text_info_falls_back_to_none():
    scored = [_sr("a"), _sr("b")]
    names = {"a": "Café Master", "b": "PokéNav"}
    assert infer_supertype(scored, names, None) is None
    assert infer_supertype(scored, names, {"hp": None}) is None


def test_infer_energy_cluster_still_works_without_hp():
    scored = [_sr("e1"), _sr("e2"), _sr("p1")]
    names = {"e1": "Fire Energy", "e2": "Water Energy", "p1": "Pikachu"}
    assert infer_supertype(scored, names, {"hp": None}) == "Energy"


def test_infer_trainer_from_visual_candidate_consensus():
    scored = [_sr("u1"), _sr("u2"), _sr("u3"), _sr("poke"), _sr("unknown")]
    supertypes = {"u1": "Trainer", "u2": "Trainer", "u3": "Trainer", "poke": "Pokémon", "unknown": None}
    assert infer_supertype(scored, {}, None, supertypes) == "Trainer"


def test_does_not_infer_trainer_from_low_confidence_visual_consensus():
    scored = [_sr("u1"), _sr("u2"), _sr("u3"), _sr("poke")]
    supertypes = {"u1": "Trainer", "u2": "Trainer", "u3": "Trainer", "poke": "Pokémon"}
    assert infer_supertype(scored, {}, None, supertypes, visual_confidence=14.1) is None


def test_does_not_infer_trainer_when_visual_top_is_pokemon():
    scored = [_sr("poke"), _sr("u1"), _sr("u2"), _sr("u3")]
    supertypes = {"poke": "Pokémon", "u1": "Trainer", "u2": "Trainer", "u3": "Trainer"}
    assert infer_supertype(scored, {}, None, supertypes, visual_confidence=91.0) is None


def test_does_not_infer_pokemon_from_visual_candidate_consensus():
    scored = [_sr("p1"), _sr("p2"), _sr("p3"), _sr("trainer"), _sr("energy")]
    supertypes = {"p1": "Pokémon", "p2": "Pokémon", "p3": "Pokémon", "trainer": "Trainer", "energy": "Energy"}
    assert infer_supertype(scored, {}, None, supertypes) is None


# ---------- apply_supertype_guard ----------


def test_guard_excludes_trainer_when_scan_is_pokemon():
    scored = [_sr("trainer"), _sr("poke")]
    supertypes = {"trainer": "Trainer", "poke": "Pokémon"}
    out = apply_supertype_guard(scored, "Pokémon", supertypes)
    assert [s.card_id for s in out] == ["poke"]


def test_guard_excludes_energy_when_scan_is_pokemon():
    scored = [_sr("energy"), _sr("poke")]
    supertypes = {"energy": "Energy", "poke": "Pokémon"}
    out = apply_supertype_guard(scored, "Pokémon", supertypes)
    assert [s.card_id for s in out] == ["poke"]


def test_guard_excludes_pokemon_when_scan_is_trainer():
    scored = [_sr("wrong-pokemon"), _sr("trainer")]
    supertypes = {"wrong-pokemon": "Pokémon", "trainer": "Trainer"}
    out = apply_supertype_guard(scored, "Trainer", supertypes)
    assert [s.card_id for s in out] == ["trainer"]


def test_guard_keeps_null_supertype_candidates():
    scored = [_sr("unknown"), _sr("trainer"), _sr("poke")]
    supertypes = {"unknown": None, "trainer": "Trainer", "poke": "Pokémon"}
    out = apply_supertype_guard(scored, "Pokémon", supertypes)
    assert [s.card_id for s in out] == ["unknown", "poke"]


def test_guard_returns_original_when_all_conflict():
    # Never over-filter to an empty result.
    scored = [_sr("t1"), _sr("t2")]
    supertypes = {"t1": "Trainer", "t2": "Energy"}
    out = apply_supertype_guard(scored, "Pokémon", supertypes)
    assert out is scored


def test_guard_noop_when_scan_supertype_unknown():
    scored = [_sr("trainer"), _sr("poke")]
    supertypes = {"trainer": "Trainer", "poke": "Pokémon"}
    assert apply_supertype_guard(scored, None, supertypes) is scored


def test_guard_noop_for_energy_scan():
    # Hard-exclude only fires for the strong Pokémon (HP) signal.
    scored = [_sr("trainer"), _sr("energy")]
    supertypes = {"trainer": "Trainer", "energy": "Energy"}
    assert apply_supertype_guard(scored, "Energy", supertypes) is scored


# ---------- _identical_art_cluster ----------

# The Dreepy reprint cluster: same artwork across three sets, distinguishable only
# by printed set number (Twilight Masquerade 128/167, Ascended Heroes 158/217,
# Prismatic Evolutions 071/131).
_DREEPY_NAMES = {"me2pt5-158": "Dreepy", "sv6-128": "Dreepy", "sv8pt5-71": "Dreepy"}
_DREEPY_SETS = {"me2pt5-158": "me2pt5", "sv6-128": "sv6", "sv8pt5-71": "sv8pt5"}
# Twilight Masquerade (2024) is the earliest print; Ascended Heroes (2026) the latest.
_DREEPY_RELEASE = {"me2pt5-158": "2026/01/30", "sv6-128": "2024/05/24", "sv8pt5-71": "2025/01/17"}


def test_cluster_includes_reprint_trio():
    scored = [_sr("me2pt5-158", 0.0), _sr("sv6-128", 0.5), _sr("sv8pt5-71", 1.0)]
    cluster = _identical_art_cluster(scored, _DREEPY_NAMES, _DREEPY_SETS)
    assert {s.card_id for s in cluster} == {"me2pt5-158", "sv6-128", "sv8pt5-71"}


def test_cluster_excludes_different_name():
    # A near-distance candidate with a different name (e.g. the next card in the
    # evolution line) is a genuinely different card, not a reprint twin.
    scored = [_sr("me2pt5-158", 0.0), _sr("sv6-129", 0.4)]
    names = {"me2pt5-158": "Dreepy", "sv6-129": "Drakloak"}
    sets = {"me2pt5-158": "me2pt5", "sv6-129": "sv6"}
    assert _identical_art_cluster(scored, names, sets) == []


def test_cluster_excludes_same_set_variant():
    # Same name, same set is a variant, not a cross-set reprint — no ambiguity.
    scored = [_sr("sv6-128", 0.0), _sr("sv6-128rev", 0.4)]
    names = {"sv6-128": "Dreepy", "sv6-128rev": "Dreepy"}
    sets = {"sv6-128": "sv6", "sv6-128rev": "sv6"}
    assert _identical_art_cluster(scored, names, sets) == []


def test_cluster_excludes_beyond_gap():
    scored = [_sr("me2pt5-158", 0.0), _sr("sv6-128", 9.0)]
    assert _identical_art_cluster(scored, _DREEPY_NAMES, _DREEPY_SETS) == []


# ---------- _release_sort_key ----------


def test_release_sort_key_orders_earliest_first():
    assert _release_sort_key("2024/05/24") < _release_sort_key("2025/01/17")
    assert _release_sort_key("2025/01/17") < _release_sort_key("2026/01/30")


def test_release_sort_key_undated_sorts_last():
    assert _release_sort_key("2026/01/30") < _release_sort_key(None)


# ---------- apply_set_verification: identical-art reprint fallback ----------


def _img() -> Image.Image:
    return Image.new("RGB", (40, 56))


def test_reprint_fallback_promotes_earliest_print_when_ocr_fails(monkeypatch):
    # OCR can't read the set number (set_number=None) -> verify_and_rerank_by_set
    # returns no rerank without touching the DB. Keep the deskew retry a no-op.
    monkeypatch.setattr(pipeline, "extract_card_from_scan", lambda img: img)
    scored = [_sr("me2pt5-158", 0.0), _sr("sv6-128", 0.5), _sr("sv8pt5-71", 1.0)]
    out, _conf, _method, _sv, reranked, _set_text, reprint_unresolved = apply_set_verification(
        scored,
        95.0,
        "phash",
        _img(),
        None,
        {"set_number": None},
        True,
        True,
        None,
        _DREEPY_NAMES,
        _DREEPY_SETS,
        _DREEPY_RELEASE,
    )
    assert out[0].card_id == "sv6-128"  # earliest print wins the default
    assert reprint_unresolved is True
    assert reranked is False


def test_reprint_fallback_skipped_when_ocr_verifies_top(monkeypatch):
    # OCR reads "158/217" and verify_and_rerank_by_set confirms the me2pt5 top.
    # The fallback must NOT fire — currently-correct OCR-arbitrated cases untouched.
    scored = [_sr("me2pt5-158", 0.0), _sr("sv6-128", 0.5), _sr("sv8pt5-71", 1.0)]

    def fake_verify(_img, sc, text_info=None, **_kwargs):
        verifications = {s.card_id: None for s in sc}
        verifications[sc[0].card_id] = SetVerification(verified=True, number_matches=True, total_matches=True)
        return sc, verifications, False

    monkeypatch.setattr(pipeline, "verify_and_rerank_by_set", fake_verify)
    monkeypatch.setattr(pipeline, "extract_card_from_scan", lambda img: img)
    out, _conf, _method, _sv, _reranked, _set_text, reprint_unresolved = apply_set_verification(
        scored,
        95.0,
        "phash",
        _img(),
        None,
        {"set_number": "158/217"},
        True,
        True,
        None,
        _DREEPY_NAMES,
        _DREEPY_SETS,
        _DREEPY_RELEASE,
    )
    assert out[0].card_id == "me2pt5-158"
    assert reprint_unresolved is False


def test_reprint_fallback_noop_for_non_reprint_scan(monkeypatch):
    # A normal scan whose runner-up is a different card (different name) forms no
    # cluster, so nothing is promoted and nothing is flagged.
    monkeypatch.setattr(pipeline, "extract_card_from_scan", lambda img: img)
    scored = [_sr("sv6-25", 0.0), _sr("sv6-26", 0.5)]
    names = {"sv6-25": "Pikachu", "sv6-26": "Raichu"}
    sets = {"sv6-25": "sv6", "sv6-26": "sv6"}
    out, _conf, _method, _sv, _reranked, _set_text, reprint_unresolved = apply_set_verification(
        scored,
        95.0,
        "phash",
        _img(),
        None,
        {"set_number": None},
        True,
        True,
        None,
        names,
        sets,
        {},
    )
    assert out[0].card_id == "sv6-25"
    assert reprint_unresolved is False


# ---------- _resolve_cluster_by_total ----------
#
# Regression coverage for the wrong-set reprint mismatches catalogued in
# data/verify_modern_matches/mismatch_corpus.json (222 confirmed). Across that
# corpus the printed collector *number* differs in every pair AND fuzzy-collides
# (it matched both twins 54x, the wrong twin only 0x), so number-only rerank
# can't arbitrate; the printed *total* (set size) uniquely fingered the correct
# twin and contradicted the wrong one 202/212 times. These cards are genuine
# pixel-twins (identical phash) drawn from the corpus's top set-pairs.


def _v(ocr_total, total_matches, expected_total):
    """A SetVerification with only the total leg populated (number unread)."""
    return SetVerification(
        ocr_total=ocr_total,
        total_matches=total_matches,
        expected_total=expected_total,
        number_matches=None,
        verified=bool(total_matches),
    )


def test_total_resolves_cluster_to_unique_match():
    # sv4-93 Groudon (93/182) wrongly chosen over sv8pt5-49 (49/131). OCR read the
    # /131 total but garbled the number -> total uniquely picks the correct twin.
    cluster = [_sr("sv4-93", 0.0), _sr("sv8pt5-49", 0.4)]
    verifs = {
        "sv4-93": _v("131", False, 182),
        "sv8pt5-49": _v("131", True, 131),
    }
    pick = _resolve_cluster_by_total(cluster, verifs)
    assert pick is not None and pick.card_id == "sv8pt5-49"


def test_total_noop_when_top_total_matches():
    # If OCR's total matches the current top, never disturb it.
    cluster = [_sr("sv8pt5-49", 0.0), _sr("sv4-93", 0.4)]
    verifs = {
        "sv8pt5-49": _v("131", True, 131),
        "sv4-93": _v("131", False, 182),
    }
    assert _resolve_cluster_by_total(cluster, verifs) is None


def test_total_noop_when_no_total_read():
    cluster = [_sr("sv4-93", 0.0), _sr("sv8pt5-49", 0.4)]
    verifs = {
        "sv4-93": _v(None, None, 182),
        "sv8pt5-49": _v(None, None, 131),
    }
    assert _resolve_cluster_by_total(cluster, verifs) is None


def test_total_noop_when_ambiguous_two_matches():
    # Two cluster members share the OCR'd total (e.g. 162 spans several sets) —
    # the total no longer fingerprints a single set, so we must NOT pick.
    cluster = [_sr("a", 0.0), _sr("b", 0.3), _sr("c", 0.4)]
    verifs = {
        "a": _v("162", False, 159),
        "b": _v("162", True, 162),
        "c": _v("162", True, 162),
    }
    assert _resolve_cluster_by_total(cluster, verifs) is None


# ---------- apply_set_verification: total-driven reprint resolution ----------
#
# The standard rerank gates on number_matches; when OCR reads a clean total but a
# garbled/unread number, these end-to-end cases prove the total path recovers the
# correct twin as a *verified* rerank (not the earliest-print fallback).

# Buddy-Buddy Poffin: me2pt5-184 (184/217, 2026) wrongly chosen over sv5-144
# (144/162, 2024). Correct twin is the OLDER print here — earliest-default would
# coincidentally agree, so this case is also asserted to use the total path.
_POFFIN_NAMES = {"me2pt5-184": "Buddy-Buddy Poffin", "sv5-144": "Buddy-Buddy Poffin"}
_POFFIN_SETS = {"me2pt5-184": "me2pt5", "sv5-144": "sv5"}
_POFFIN_RELEASE = {"me2pt5-184": "2026/01/30", "sv5-144": "2024/03/22"}

# Groudon: sv4-93 (93/182, 2023) wrongly chosen over sv8pt5-49 (49/131, 2025).
# Correct twin is the NEWER print -> earliest-default would pick the WRONG twin,
# so only the total signal yields the right answer. This is the load-bearing case.
_GROUDON_NAMES = {"sv4-93": "Groudon", "sv8pt5-49": "Groudon"}
_GROUDON_SETS = {"sv4-93": "sv4", "sv8pt5-49": "sv8pt5"}
_GROUDON_RELEASE = {"sv4-93": "2023/11/03", "sv8pt5-49": "2025/01/17"}


def _verify_with(verifs):
    """Build a fake verify_and_rerank_by_set returning the given verifications,
    no rerank — simulating OCR that read a total but couldn't arbitrate by number."""

    def fake(_img, sc, text_info=None, **_kwargs):
        return sc, {s.card_id: verifs.get(s.card_id) for s in sc}, False

    return fake


def test_apply_set_verification_total_resolves_newer_print(monkeypatch):
    # Groudon: earliest-print default would pick the WRONG (older) twin. The OCR'd
    # /131 total must override and pick the newer sv8pt5-49, marked resolved.
    monkeypatch.setattr(pipeline, "extract_card_from_scan", lambda img: img)
    monkeypatch.setattr(
        pipeline,
        "verify_and_rerank_by_set",
        _verify_with(
            {
                "sv4-93": _v("131", False, 182),
                "sv8pt5-49": _v("131", True, 131),
            }
        ),
    )
    scored = [_sr("sv4-93", 0.0), _sr("sv8pt5-49", 0.4)]
    out, _conf, method, _sv, reranked, _set_text, reprint_unresolved = apply_set_verification(
        scored,
        95.0,
        "phash",
        _img(),
        None,
        {"set_number": "/131"},
        True,
        True,
        None,
        _GROUDON_NAMES,
        _GROUDON_SETS,
        _GROUDON_RELEASE,
    )
    assert out[0].card_id == "sv8pt5-49"
    assert reranked is True  # genuine resolution, not the unverified fallback
    assert reprint_unresolved is False
    assert "set_total" in method


def test_apply_set_verification_total_resolves_older_print(monkeypatch):
    # Buddy-Buddy Poffin: correct twin is the older print. The total path resolves
    # it as a verified rerank (rather than relying on the earliest-print default).
    monkeypatch.setattr(pipeline, "extract_card_from_scan", lambda img: img)
    monkeypatch.setattr(
        pipeline,
        "verify_and_rerank_by_set",
        _verify_with(
            {
                "me2pt5-184": _v("162", False, 217),
                "sv5-144": _v("162", True, 162),
            }
        ),
    )
    scored = [_sr("me2pt5-184", 0.0), _sr("sv5-144", 0.4)]
    out, _conf, _method, _sv, reranked, _set_text, reprint_unresolved = apply_set_verification(
        scored,
        95.0,
        "phash",
        _img(),
        None,
        {"set_number": "/162"},
        True,
        True,
        None,
        _POFFIN_NAMES,
        _POFFIN_SETS,
        _POFFIN_RELEASE,
    )
    assert out[0].card_id == "sv5-144"
    assert reranked is True
    assert reprint_unresolved is False


def test_apply_set_verification_falls_back_when_total_unread(monkeypatch):
    # No usable total -> the total path can't fire, so the earliest-print default
    # takes over and flags the pick as reprint-ambiguous for review.
    monkeypatch.setattr(pipeline, "extract_card_from_scan", lambda img: img)
    monkeypatch.setattr(
        pipeline,
        "verify_and_rerank_by_set",
        _verify_with(
            {
                "me2pt5-184": _v(None, None, 217),
                "sv5-144": _v(None, None, 162),
            }
        ),
    )
    scored = [_sr("me2pt5-184", 0.0), _sr("sv5-144", 0.4)]
    out, _conf, method, _sv, reranked, _set_text, reprint_unresolved = apply_set_verification(
        scored,
        95.0,
        "phash",
        _img(),
        None,
        {"set_number": None},
        True,
        True,
        None,
        _POFFIN_NAMES,
        _POFFIN_SETS,
        _POFFIN_RELEASE,
    )
    assert out[0].card_id == "sv5-144"  # earliest print (2024) of the pair
    assert reranked is False
    assert reprint_unresolved is True  # surfaced for review, not silently committed
    assert "reprint_default" in method


# ---------- blind_number_override_blocked (identifier) ----------


def _blind_fallback(card_id: str = "jtg-104", method: str = "ocr_only_number"):
    from app.models.card import Card, IdentificationResponse, IdentificationResult

    return IdentificationResponse(
        top_match=IdentificationResult(
            card=Card(id=card_id, name="N's Klang", number="104", set_id="jtg", set_name="Journey Together"),
            confidence=45.0,
            phash_distance=999,
            method=method,
        ),
        needs_review=True,
    )


def test_blind_number_blocked_by_verified_alternative():
    """Regression: Tangela 004/159 reverse holo. The phash top was garbage but
    Tangela sat verified at rank 2; the OCR misread "104" exact-matched N's
    Klang in another /159 set and overrode it. Any verified candidate must
    block a blind number override, not just the top.
    """
    from app.services.identification.identifier import blind_number_override_blocked

    svs = {"crz-4": SetVerification(verified=True)}
    assert blind_number_override_blocked(_blind_fallback(), ["lotr-357", "crz-4"], svs) is True


def test_blind_number_blocked_by_verified_top():
    from app.services.identification.identifier import blind_number_override_blocked

    svs = {"lotr-357": SetVerification(verified=True)}
    assert blind_number_override_blocked(_blind_fallback(), ["lotr-357", "crz-4"], svs) is True


def test_blind_number_allowed_when_nothing_verified():
    from app.services.identification.identifier import blind_number_override_blocked

    svs = {"crz-4": SetVerification(verified=False)}
    assert blind_number_override_blocked(_blind_fallback(), ["lotr-357", "crz-4"], svs) is False


def test_blind_number_allowed_when_fallback_corroborates_visual_candidate():
    """A number-only match landing on a card phash already surfaced is
    corroboration, not a blind guess — even if another candidate is verified.
    """
    from app.services.identification.identifier import blind_number_override_blocked

    svs = {"crz-4": SetVerification(verified=True)}
    assert blind_number_override_blocked(_blind_fallback(card_id="crz-4"), ["lotr-357", "crz-4"], svs) is False


def test_name_anchored_fallback_never_blocked():
    from app.services.identification.identifier import blind_number_override_blocked

    svs = {"crz-4": SetVerification(verified=True)}
    assert blind_number_override_blocked(_blind_fallback(method="ocr_only"), ["lotr-357", "crz-4"], svs) is False


def test_no_fallback_not_blocked():
    from app.services.identification.identifier import blind_number_override_blocked

    assert blind_number_override_blocked(None, ["crz-4"], {}) is False


# ---------- apply_energy_reranking set-verified guard ----------


def _energy_args(scored, set_verifications, set_text, confidence=50.0):
    return dict(
        scored=scored,
        top_confidence=confidence,
        method="phash(direct_standard)+set_verified",
        ocr_image=Image.new("RGB", (100, 140)),
        card_hashes={},
        card_names={"crz-143": "Sky Seal Stone", "sve-14": "Basic Fighting Energy"},
        card_set_ids={"crz-143": "crz", "sve-14": "sve"},
        card_numbers={"crz-143": "143", "sve-14": "14"},
        language="en",
        text_info=None,
        set_text=set_text,
        set_verifications=set_verifications,
        use_set_ocr=False,
    )


def test_energy_rerank_skipped_when_top_set_verified(monkeypatch):
    """Gold-foil scan: color detection reads warm hue as Fighting, but the top
    match already verified against OCR 143/159 — energy rerank must not run."""
    scored = [_sr("crz-143", 20.0), _sr("sve-14", 21.0)]
    svs = {
        "crz-143": SetVerification(
            ocr_number="143",
            ocr_total="159",
            expected_number="143",
            expected_total=159,
            number_matches=True,
            total_matches=True,
            verified=True,
        )
    }
    called = []
    monkeypatch.setattr(pipeline, "rerank_energy_by_symbol", lambda *a, **k: called.append("symbol"))
    monkeypatch.setattr(pipeline, "rerank_energy_by_color", lambda *a, **k: called.append("color"))

    out, conf, method, _ = pipeline.apply_energy_reranking(**_energy_args(scored, svs, {"set_number": "143/159"}))
    assert out[0].card_id == "crz-143"
    assert conf == 50.0
    assert "energy" not in method
    assert called == []


def test_energy_rerank_runs_when_top_unverified(monkeypatch):
    scored = [_sr("crz-143", 20.0), _sr("sve-14", 21.0)]
    monkeypatch.setattr(pipeline, "rerank_energy_by_symbol", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "rerank_energy_by_color", lambda img, s, *a, **k: [s[1], s[0]])
    monkeypatch.setattr(pipeline, "verify_and_rerank_by_set", lambda *a, **k: (a[1], {}, False))

    out, conf, method, _ = pipeline.apply_energy_reranking(**_energy_args(scored, {}, {"set_number": "14/8"}))
    assert out[0].card_id == "sve-14"
    assert method.endswith("+energy_color")
    assert conf == 70.0


def test_energy_rerank_never_runs_for_hp_verified_pokemon(monkeypatch):
    scored = [_sr("crz-143", 20.0), _sr("sve-14", 21.0)]
    called = []
    monkeypatch.setattr(pipeline, "rerank_energy_by_symbol", lambda *a, **k: called.append("symbol"))
    monkeypatch.setattr(pipeline, "rerank_energy_by_color", lambda *a, **k: called.append("color"))

    args = _energy_args(scored, {}, {"set_number": "176/217"})
    args["scan_supertype"] = "Pokémon"
    out, _conf, method, _ = pipeline.apply_energy_reranking(**args)

    assert out[0].card_id == "crz-143"
    assert "energy" not in method
    assert called == []


def test_energy_rerank_runs_when_verification_only_fuzzy(monkeypatch):
    """verified=True with a fuzzy (non-exact) number read must not block —
    fuzzy verification is too weak to pin the top against energy evidence."""
    scored = [_sr("crz-143", 20.0), _sr("sve-14", 21.0)]
    svs = {
        "crz-143": SetVerification(
            ocr_number="145",
            expected_number="143",
            number_matches=True,
            verified=True,
        )
    }
    monkeypatch.setattr(pipeline, "rerank_energy_by_symbol", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "rerank_energy_by_color", lambda img, s, *a, **k: [s[1], s[0]])
    monkeypatch.setattr(pipeline, "verify_and_rerank_by_set", lambda *a, **k: (a[1], {}, False))

    out, _conf, method, _ = pipeline.apply_energy_reranking(**_energy_args(scored, svs, {"set_number": "145/159"}))
    assert out[0].card_id == "sve-14"
    assert method.endswith("+energy_color")


# ---------- evolution_banner_override_blocked (identifier) ----------


def _name_fallback(card_id: str = "ex6-23", name: str = "Farfetch'd", method: str = "ocr_only"):
    from app.models.card import Card, IdentificationResponse, IdentificationResult

    return IdentificationResponse(
        top_match=IdentificationResult(
            card=Card(id=card_id, name=name, number="23", set_id="ex6", set_name="FireRed & LeafGreen"),
            confidence=50.0,
            phash_distance=999,
            method=method,
        ),
        needs_review=True,
    )


def test_ocr_name_from_evolution_banner_blocked():
    """Regression: Chilling Reign Galarian Sirfetch'd. Holo glare killed the
    title read, OCR came back with the "Evolves from Galarian Farfetch'd"
    banner, and the OCR-only fallback swapped in a 2004 Farfetch'd."""
    from app.services.identification.identifier import evolution_banner_override_blocked

    assert evolution_banner_override_blocked(_name_fallback(), "swsh6-79", "Galarian Farfetch'd") is True


def test_exact_pre_evolution_name_blocked():
    from app.services.identification.identifier import evolution_banner_override_blocked

    assert evolution_banner_override_blocked(_name_fallback(name="Kirlia"), "swsh6-61", "Kirlia") is True


def test_unrelated_ocr_name_not_blocked():
    from app.services.identification.identifier import evolution_banner_override_blocked

    assert evolution_banner_override_blocked(_name_fallback(name="Jynx"), "swsh6-79", "Galarian Farfetch'd") is False


def test_basic_visual_top_never_blocks():
    from app.services.identification.identifier import evolution_banner_override_blocked

    assert evolution_banner_override_blocked(_name_fallback(), "swsh6-79", None) is False


def test_number_only_fallback_not_banner_blocked():
    """The banner is a *name* artifact; number-derived matches have their own
    guard and must not be suppressed here."""
    from app.services.identification.identifier import evolution_banner_override_blocked

    assert (
        evolution_banner_override_blocked(_name_fallback(method="ocr_only_number"), "swsh6-79", "Galarian Farfetch'd")
        is False
    )


def test_fallback_agreeing_with_visual_top_not_blocked():
    from app.services.identification.identifier import evolution_banner_override_blocked

    assert (
        evolution_banner_override_blocked(_name_fallback(card_id="swsh6-79"), "swsh6-79", "Galarian Farfetch'd")
        is False
    )


# ---------- number_only_rescue_allowed (identifier) ----------


def test_number_only_rescue_allows_near_candidate():
    from app.services.identification.identifier import number_only_rescue_allowed

    assert number_only_rescue_allowed(14.0, 12.0) is True


def test_number_only_rescue_rejects_distant_candidate():
    """Malamar (12) must not lose to a promo at 18 verified on one digit run."""
    from app.services.identification.identifier import number_only_rescue_allowed

    assert number_only_rescue_allowed(18.0, 12.0) is False


def test_number_only_rescue_rejects_weak_absolute_match():
    from app.services.identification.identifier import number_only_rescue_allowed

    assert number_only_rescue_allowed(18.0, 17.0) is False


# ---------- truncated-total arbitration (Ascended Heroes reprints) ----------
#
# The bottom-strip crop sometimes beheads the collector line, costing the total its
# last digit: Solrock ASC "106/217" reads as "06/21" and Drakloak ASC "159/217" as
# "99/21". The fuzzy matcher handles phantom digits, not dropped ones, so every twin
# scores total_matches=False and the cluster fell through to the earliest-print
# default -- which relabels a 2026 reprint as the older print whose artwork it reuses.


def test_prefix_match_accepts_truncated_total():
    assert ocr_total_prefix_match("21", "217") is True
    assert ocr_total_prefix_match("21", 217) is True


def test_prefix_match_rejects_other_twins_totals():
    # The same "21" read must not fit Mega Evolution (132), Twilight Masquerade
    # (167) or Prismatic Evolutions (131) -- that uniqueness is what makes it safe.
    assert ocr_total_prefix_match("21", "132") is False
    assert ocr_total_prefix_match("21", "167") is False
    assert ocr_total_prefix_match("21", "131") is False


def test_prefix_match_rejects_reads_too_short_to_discriminate():
    assert ocr_total_prefix_match("2", "217") is False
    assert ocr_total_prefix_match("", "217") is False
    assert ocr_total_prefix_match(None, "217") is False


def test_prefix_match_requires_a_strictly_shorter_read():
    # Equal-length reads are the exact/fuzzy matcher's job, not this one.
    assert ocr_total_prefix_match("217", "217") is False
    assert ocr_total_prefix_match("2174", "217") is False


def test_prefix_match_requires_three_digit_expected_total():
    # A 2-digit total leaves only one digit of prefix -- far too weak.
    assert ocr_total_prefix_match("21", "21") is False
    assert ocr_total_prefix_match("15", "156") is True


def test_partial_total_resolves_solrock_to_ascended_heroes():
    # Solrock: phash prefers me1-75 (Mega Evolution 75/132, 2025) over the scanned
    # me2pt5-106 (Ascended Heroes 106/217, 2026); "21" fits only 217.
    cluster = [_sr("me1-75", 0.0), _sr("me2pt5-106", 0.4)]
    verifs = {
        "me1-75": _v("21", False, 132),
        "me2pt5-106": _v("21", False, 217),
    }
    pick = _resolve_cluster_by_partial_total(cluster, verifs)
    assert pick is not None and pick.card_id == "me2pt5-106"


def test_partial_total_abstains_when_two_twins_share_the_prefix():
    cluster = [_sr("a", 0.0), _sr("b", 0.3), _sr("c", 0.4)]
    verifs = {"a": _v("21", False, 167), "b": _v("21", False, 217), "c": _v("21", False, 213)}
    assert _resolve_cluster_by_partial_total(cluster, verifs) is None


def test_partial_total_abstains_when_an_exact_match_exists_elsewhere():
    # A member whose total genuinely matches outranks a prefix guess, and having
    # both compatible means the read no longer fingerprints one set.
    cluster = [_sr("a", 0.0), _sr("b", 0.3), _sr("c", 0.4)]
    verifs = {"a": _v("21", False, 167), "b": _v("21", True, 21), "c": _v("21", False, 217)}
    assert _resolve_cluster_by_partial_total(cluster, verifs) is None


def test_partial_total_never_disturbs_a_top_whose_total_matches():
    cluster = [_sr("me2pt5-106", 0.0), _sr("me1-75", 0.4)]
    verifs = {"me2pt5-106": _v("217", True, 217), "me1-75": _v("217", False, 132)}
    assert _resolve_cluster_by_partial_total(cluster, verifs) is None


_SOLROCK_NAMES = {"me1-75": "Solrock", "me2pt5-106": "Solrock"}
_SOLROCK_SETS = {"me1-75": "me1", "me2pt5-106": "me2pt5"}
_SOLROCK_RELEASE = {"me1-75": "2025/09/26", "me2pt5-106": "2026/01/30"}

_DRAKLOAK_NAMES = {"me2pt5-159": "Drakloak", "sv6-129": "Drakloak"}
_DRAKLOAK_SETS = {"me2pt5-159": "me2pt5", "sv6-129": "sv6"}
_DRAKLOAK_RELEASE = {"me2pt5-159": "2026/01/30", "sv6-129": "2024/05/24"}


def test_apply_set_verification_partial_total_beats_earliest_print(monkeypatch):
    # End-to-end Solrock: without the partial read the earliest-print default hands
    # the scan to me1-75. The clipped "21" must win instead.
    monkeypatch.setattr(pipeline, "extract_card_from_scan", lambda img: img)
    monkeypatch.setattr(
        pipeline,
        "verify_and_rerank_by_set",
        _verify_with({"me1-75": _v("21", False, 132), "me2pt5-106": _v("21", False, 217)}),
    )
    scored = [_sr("me1-75", 0.0), _sr("me2pt5-106", 0.4)]
    out, _conf, method, _sv, reranked, _set_text, reprint_unresolved = apply_set_verification(
        scored,
        95.0,
        "phash",
        _img(),
        None,
        {"set_number": "06/21"},
        True,
        True,
        None,
        _SOLROCK_NAMES,
        _SOLROCK_SETS,
        _SOLROCK_RELEASE,
    )
    assert out[0].card_id == "me2pt5-106"
    assert reranked is True
    assert reprint_unresolved is False
    assert "set_total_partial" in method


def test_earliest_print_default_stands_down_when_total_confirms_top(monkeypatch):
    # Drakloak: the top's own total matched (fuzzily), so no resolver fires -- but
    # the earliest-print default must not then hand the scan to sv6-129.
    monkeypatch.setattr(pipeline, "extract_card_from_scan", lambda img: img)
    monkeypatch.setattr(
        pipeline,
        "verify_and_rerank_by_set",
        _verify_with({"me2pt5-159": _v("2148", True, 217), "sv6-129": _v("2148", False, 167)}),
    )
    scored = [_sr("me2pt5-159", 0.0), _sr("sv6-129", 0.4)]
    out, _conf, method, _sv, _reranked, _set_text, reprint_unresolved = apply_set_verification(
        scored,
        95.0,
        "phash",
        _img(),
        None,
        {"set_number": "29/2148"},
        True,
        True,
        None,
        _DRAKLOAK_NAMES,
        _DRAKLOAK_SETS,
        _DRAKLOAK_RELEASE,
    )
    assert out[0].card_id == "me2pt5-159"
    assert "reprint_default" not in method
    assert reprint_unresolved is False


def test_total_confirms_top_requires_uniqueness():
    top_only = [_sr("a", 0.0), _sr("b", 0.4)]
    assert _total_confirms_top(top_only, {"a": _v("217", True, 217), "b": _v("217", False, 167)}) is True
    # Another member also matches -> the total no longer singles the top out.
    assert _total_confirms_top(top_only, {"a": _v("217", True, 217), "b": _v("217", True, 217)}) is False
    # The match sits below the top -> that is the resolvers' job, not this guard's.
    assert _total_confirms_top(top_only, {"a": _v("217", False, 167), "b": _v("217", True, 217)}) is False
