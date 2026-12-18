"""Regression tests for MTG printing-level identification."""

from types import SimpleNamespace

import pytest

from app.models.card import Card
from app.services.identification import mtg_identify
from app.services.identification.mtg_identify import (
    _adopt_resolvable_set_code,
    _card_number_match,
    _printed_set_ids,
    _rerank_by_list_stamp,
    _rerank_by_partial_info,
    _resolve_set_ids,
    _stamped_printing,
)


def _card(card_id: str, set_id: str, number: str, name: str = "Stave Off") -> Card:
    """A minimal MTG row. The shared default name marks cards as the same artwork;
    pass distinct names where the pool stands in for genuinely different cards."""
    return Card(
        id=card_id,
        name=name,
        number=number,
        set_id=set_id,
        set_name=set_id.upper(),
        game="mtg",
        collector_number_raw=number,
    )


def _score(card_id: str, distance: int, combined: float | None = None):
    return SimpleNamespace(
        card_id=card_id,
        main_distance=distance,
        combined_distance=distance if combined is None else combined,
    )


@pytest.fixture
def ddn_vocab(monkeypatch):
    monkeypatch.setattr(mtg_identify, "_mtg_set_ids", lambda: frozenset({"cns", "ddn", "plst"}))
    monkeypatch.setattr(mtg_identify, "_printed_totals", dict)


def test_set_only_ocr_promotes_correct_same_art_printing(ddn_vocab):
    """A readable DDN set line must beat CNS's small raw-phash advantage."""
    scored = [
        _score("mtg-cns-83-en", 4),
        _score("mtg-ddn-61-en", 6),
        _score("mtg-plst-DDN-61-en", 6),
    ]
    cards = {
        "mtg-cns-83-en": _card("mtg-cns-83-en", "cns", "83"),
        "mtg-ddn-61-en": _card("mtg-ddn-61-en", "ddn", "61"),
        "mtg-plst-DDN-61-en": _card("mtg-plst-DDN-61-en", "plst", "DDN-61"),
    }

    reranked = _rerank_by_partial_info(scored, cards, {"set_code": "DDN", "collector_number": None})

    assert reranked[0].card_id == "mtg-ddn-61-en"


def test_set_only_ocr_does_not_promote_distant_image_match(ddn_vocab):
    scored = [_score("mtg-cns-83-en", 4), _score("mtg-ddn-61-en", 13)]
    cards = {
        "mtg-cns-83-en": _card("mtg-cns-83-en", "cns", "83"),
        "mtg-ddn-61-en": _card("mtg-ddn-61-en", "ddn", "61"),
    }

    reranked = _rerank_by_partial_info(scored, cards, {"set_code": "DDN", "collector_number": None})

    assert reranked[0].card_id == "mtg-cns-83-en"


class TestSetCodeResolution:
    """Set codes as Tesseract actually rendered them in the Aug 3, 2026 session."""

    @pytest.mark.slow
    @pytest.mark.parametrize(
        "token,expected",
        [
            ("CCXLN", "xln"),  # rarity letter of the line above glued on
            ("EO1", "e01"),  # O read for 0
            ("MIS", "m15"),  # I for 1, S for 5
            ("FRE", "frf"),  # E for F
            ("SO1L", "soi"),  # 1 for I, plus a trailing stray
            ("VOLMH1", "mh1"),  # leading noise, real code at the end
            ("DOP", "ddp"),  # O for D
            ("GKIE", "gk1"),
            ("TT8M20", "m20"),
        ],
    )
    def test_confused_glyphs_resolve(self, token, expected):
        assert expected in _resolve_set_ids(token)

    @pytest.mark.slow
    def test_two_glyph_windows_do_not_match_noise(self):
        # '205UOE' used to resolve to the 'p05' promo set via its '05' substring.
        assert "p05" not in _resolve_set_ids("205UOE")

    @pytest.mark.slow
    def test_clipped_two_glyph_code_resolves_but_only_exactly(self):
        """A whole two-glyph token is a clipped code, not a window into noise.

        Card extraction cuts the info line's left edge often enough that 'TSR'
        reaches OCR as 'SR' across a good fraction of a box, and refusing those
        outright cost two printings their set evidence and 25 more their
        OCR confirmation. But at two glyphs one repaired letter reaches almost
        any set, so a repair is where the line goes: 'GA' became 'ca' became
        'pca' and pulled Planechase Anthology into a Time Spiral scan.
        """
        assert _resolve_set_ids("SR") == {"tsr"}
        assert _resolve_set_ids("GA") == set()

    @pytest.mark.slow
    def test_the_printed_total_restores_a_clipped_leading_glyph(self):
        """The clip takes a glyph rather than mangling it, so no repair reaches it.

        'VOW • EN' arriving as 'OW' resolves to nothing on its own — six sets end
        in 'ow' and prepending a free letter guesses at all of them. The total
        printed beside the collector number picks one: only Crimson Vow prints
        '/277'. Without that corroboration the token stays unresolved, which is
        what keeps the alphabet from being a free repair.
        """
        assert _resolve_set_ids("OW") == set()
        assert _resolve_set_ids("OW", 277) == {"vow", "pvow", "tvow"}
        # A total that names no set ending in 'ow' resolves nothing at all.
        assert _resolve_set_ids("OW", 264) == set()

    @pytest.mark.slow
    def test_a_resolvable_read_beats_a_better_voted_noise_read(self):
        """Binarisations vote on the set line, but they cannot vote on meaning.

        A card's artist credit ('EN ♣ CHUCK LUKACS') parses as a set/lang pair
        on more binarisations than the true 'LCI • EN' printed below it, and it
        does resolve — to 'snc', through a repaired glyph in a window buried in
        its middle. Only the set vocabulary can tell the two apart, so the
        cleaner resolution wins regardless of the vote.
        """
        info = {
            "set_code": "ENCHUCKLUKA",
            "lang_code": "zhs",
            "set_code_candidates": [
                {"set_code": "ENCHUCKLUKA", "lang_code": "zhs", "sep": ""},
                {"set_code": "LCI", "lang_code": "en", "sep": "-"},
            ],
        }
        assert "lci" in _adopt_resolvable_set_code(info)
        assert (info["set_code"], info["lang_code"]) == ("LCI", "en")

    @pytest.mark.slow
    def test_a_long_noise_token_cannot_overrule_the_vote(self):
        """Almost any trigram resolves, so long blobs always contain a winner.

        Smeared rules text read as 'EEEEESIEG' reaches Legends at one repair and
        outranks the genuine 'SR' — which only looks weak because this scanner
        clipped 'TSR' to two glyphs. Overriding the vote is reserved for reads
        short enough to be a set code in the first place.
        """
        info = {
            "set_code": "SR",
            "lang_code": "en",
            "set_code_candidates": [
                {"set_code": "SR", "lang_code": "en", "sep": "-"},
                {"set_code": "EEEEESIEG", "lang_code": "es", "sep": ""},
            ],
        }
        assert _adopt_resolvable_set_code(info) == {"tsr"}
        assert info["lang_code"] == "en"

    @pytest.mark.slow
    def test_a_long_read_that_won_the_vote_still_resolves(self):
        # The cap is on overruling the vote, not on resolving: when the smear is
        # the only read there is, its buried code is still the best evidence.
        info = {
            "set_code": "ALLUECVIS",
            "lang_code": "es",
            "set_code_candidates": [{"set_code": "ALLUECVIS", "lang_code": "es", "sep": ""}],
        }
        assert _adopt_resolvable_set_code(info) == {"vis"}

    @pytest.mark.slow
    def test_vote_still_decides_between_equally_clean_reads(self):
        """The smeared 'ALLUEC VISES' ends in a real code, so quality ties.

        Nothing in the vocabulary separates 'VIS' at the end of a smear from
        'TSR' read cleanly, and that is correct — the tie falls back to how many
        binarisations agreed, which is what the vote is for.
        """
        info = {
            "set_code": "TSR",
            "lang_code": "en",
            "set_code_candidates": [
                {"set_code": "TSR", "lang_code": "en", "sep": "+"},
                {"set_code": "ALLUECVIS", "lang_code": "es", "sep": ""},
            ],
        }
        assert "tsr" in _adopt_resolvable_set_code(info)
        assert info["lang_code"] == "en"


class TestNumberMatchStrength:
    """The List files a reprint's number prefixed ('IMA-86'); the face prints '86'."""

    def test_a_list_card_matches_on_the_number_its_face_shows(self):
        original = _card("mtg-ima-86-en", "ima", "86")
        the_list = _card("mtg-plst-IMA-86-en", "plst", "IMA-86")
        assert _card_number_match(original, ["86"]) == 2
        # OCR reads the face, and both faces read '86'. Which of the two this is
        # comes from the corner stamp, not from Scryfall's filing convention.
        assert _card_number_match(the_list, ["86"]) == 2

    def test_a_list_card_carries_the_set_code_its_face_shows(self):
        assert _printed_set_ids(_card("mtg-plst-IMA-86-en", "plst", "IMA-86")) == {"plst", "ima"}
        assert _printed_set_ids(_card("mtg-ima-86-en", "ima", "86")) == {"ima"}


class TestRadiusEdgeRescue:
    """A moiréd TSR scan pushed Battering Sliver's artwork to the search rim.

    img_0589 (Aug 4, 2026): the true card phash-scored 22 — the radius edge —
    while a pool of junk sat at 14-19, and OCR misread '154/289' as '54/289'
    (clipped leading digit) on one run and '184/289' (substituted digit) on
    another. Set-only evidence then promoted the only *other* tsr card in the
    pool, shipping Ethereal Armor at 6.8%.
    """

    @staticmethod
    def _pool():
        cards = {
            "mtg-oc14-43-en": _card("mtg-oc14-43-en", "oc14", "43", "Sol Ring"),
            "mtg-gk1-13-en": _card("mtg-gk1-13-en", "gk1", "13", "Ethereal Armor"),
            "mtg-tsr-293-en": _card("mtg-tsr-293-en", "tsr", "293", "Sacred Foundry"),
            "mtg-tsr-154-en": _card("mtg-tsr-154-en", "tsr", "154", "Battering Sliver"),
        }
        scored = [
            _score("mtg-oc14-43-en", 16, 18.5),
            _score("mtg-gk1-13-en", 14, 18.7),
            _score("mtg-tsr-293-en", 20, 20.5),
            _score("mtg-tsr-154-en", 22, 22.0),
        ]
        return scored, cards

    @pytest.fixture(autouse=True)
    def _tsr_total(self, monkeypatch):
        monkeypatch.setattr(mtg_identify, "_set_printed_totals", {"tsr": 289})
        # _set_ids_by_total is derived from the totals above and cached
        # separately. Without clearing it under monkeypatch too, it either
        # answers from real data during this test or — worse — is built from
        # this one-set stub and outlives it, leaving every later test in the
        # process unable to resolve any total but 289.
        monkeypatch.setattr(mtg_identify, "_set_ids_by_total", None)

    def test_clipped_leading_digit_with_total_beats_bare_set_match(self):
        scored, cards = self._pool()
        info = {"set_code": "SR", "collector_number": "54", "number_candidates": ["54", "5"], "total": "289"}
        reranked = _rerank_by_partial_info(scored, cards, info, {"tsr"})
        assert reranked[0].card_id == "mtg-tsr-154-en"

    def test_one_substituted_digit_with_total_beats_bare_set_match(self):
        scored, cards = self._pool()
        info = {"set_code": "SR", "collector_number": "184", "number_candidates": ["184"], "total": "289"}
        reranked = _rerank_by_partial_info(scored, cards, info, {"tsr"})
        assert reranked[0].card_id == "mtg-tsr-154-en"

    def test_set_only_evidence_still_cannot_reach_the_radius_edge(self):
        # The 'pca' incident: a misread set code alone must never promote a
        # card the scan does not resemble at all.
        scored, cards = self._pool()
        scored = [s for s in scored if s.card_id != "mtg-tsr-293-en"]
        info = {"set_code": "SR", "collector_number": None, "number_candidates": [], "total": None}
        reranked = _rerank_by_partial_info(scored, cards, info, {"tsr"})
        assert reranked[0].card_id == "mtg-oc14-43-en"

    def test_fuzzy_number_needs_the_total_to_corroborate(self):
        scored, cards = self._pool()
        info = {"set_code": "SR", "collector_number": "184", "number_candidates": ["184"], "total": None}
        reranked = _rerank_by_partial_info(scored, cards, info, {"tsr"})
        assert reranked[0].card_id == "mtg-tsr-293-en"  # inside the radius, set evidence only

    def test_contradiction_is_measured_against_the_image_best_not_the_promoted_head(self):
        """Promoting the true card must not shield a wrong direct pick.

        With Battering Sliver reranked to the head at 22, Rift Bolt (the card
        the '184' misread names) sits at 26 — within margin of the *head*, but
        the pool's best image match is 14, and 26 is nothing like that.
        """
        _, cards = self._pool()
        cards["mtg-tsr-184-en"] = _card("mtg-tsr-184-en", "tsr", "184", "Rift Bolt")
        scored = [
            _score("mtg-tsr-154-en", 22, 22.0),
            _score("mtg-gk1-13-en", 14, 18.7),
            _score("mtg-tsr-184-en", 26, 26.0),
        ]
        engine = SimpleNamespace(_card_hashes={})
        assert mtg_identify._image_contradicts(engine, cards["mtg-tsr-184-en"], scored, cards)

    def test_a_reprint_of_the_same_art_answers_for_the_ocr_pick(self):
        """Two reference scans of one painting disagree; the card is still the card.

        Ballista Watcher's Crimson Vow row landed 26 from a moire'd foil while
        Double Feature's copy of the same artwork landed 16 — the pool's best.
        Refuting the collector line there would be refuting it for the gap between
        two photographs, not for anything the scan shows.
        """
        _, cards = self._pool()
        cards["mtg-vow-143-en"] = _card("mtg-vow-143-en", "vow", "143", "Ballista Watcher")
        cards["mtg-dbl-410-en"] = _card("mtg-dbl-410-en", "dbl", "410", "Ballista Watcher")
        scored = [
            _score("mtg-dbl-410-en", 16, 17.5),
            _score("mtg-vow-143-en", 26, 26.0),
        ]
        engine = SimpleNamespace(_card_hashes={})
        assert not mtg_identify._image_contradicts(engine, cards["mtg-vow-143-en"], scored, cards)


class TestLineNamesPrintingOutright:
    """A cleanly printed collector line versus a pool of foil noise.

    Modelled on the foil Time Spiral Remastered scan that came back as
    Blightsteel Colossus: moire put the card its own line names at 22 while an
    unrelated set's card won the field at 10.
    """

    @pytest.fixture(autouse=True)
    def _totals(self, monkeypatch):
        monkeypatch.setattr(mtg_identify, "_set_printed_totals", {"tsr": 289, "mbs": 155})
        monkeypatch.setattr(mtg_identify, "_set_ids_by_total", None)

    def _info(self, *, number="71", total="289", clean=True):
        return {
            "set_code": "TSR",
            "collector_number": number,
            "number_candidates": [number],
            "pair_candidates": [(number, total)],
            "total": total,
            "number_source": "pair",
            "number_suspect": False,
            "set_code_clean": clean,
        }

    def _pool(self):
        cards = {
            "mtg-tsr-71-en": _card("mtg-tsr-71-en", "tsr", "71", "Infiltrator il-Kor"),
            "mtg-mbs-99-en": _card("mtg-mbs-99-en", "mbs", "99", "Blightsteel Colossus"),
        }
        # Nothing here is a real match; the rival merely won a field of noise.
        scored = [_score("mtg-mbs-99-en", 10, 10.0), _score("mtg-tsr-71-en", 22, 22.0)]
        return scored, cards

    def test_noise_from_another_set_cannot_refute_a_clean_line(self):
        scored, cards = self._pool()
        engine = SimpleNamespace(_card_hashes={})
        assert not mtg_identify._image_contradicts(engine, cards["mtg-tsr-71-en"], scored, cards, self._info(), {"tsr"})

    def test_a_rival_inside_the_named_set_still_refutes(self):
        """Where the rival is the set's own, a misread digit explains the line."""
        scored, cards = self._pool()
        cards["mtg-tsr-171-en"] = _card("mtg-tsr-171-en", "tsr", "171", "Ovinize")
        scored = [_score("mtg-tsr-171-en", 10, 10.0), _score("mtg-tsr-71-en", 22, 22.0)]
        engine = SimpleNamespace(_card_hashes={})
        assert mtg_identify._image_contradicts(engine, cards["mtg-tsr-71-en"], scored, cards, self._info(), {"tsr"})

    def test_a_clipped_set_code_forfeits_the_rescue(self):
        """'ER 38/184' names a real Aether Revolt card and agrees with itself.

        The clip that cost the set code its leading glyph cost the collector
        number its leading digit too, so the line cannot vouch for itself.
        """
        scored, cards = self._pool()
        engine = SimpleNamespace(_card_hashes={})
        assert mtg_identify._image_contradicts(
            engine, cards["mtg-tsr-71-en"], scored, cards, self._info(clean=False), {"tsr"}
        )

    def test_a_total_that_is_not_the_printings_own_forfeits_the_rescue(self):
        scored, cards = self._pool()
        engine = SimpleNamespace(_card_hashes={})
        assert mtg_identify._image_contradicts(
            engine, cards["mtg-tsr-71-en"], scored, cards, self._info(total="274"), {"tsr"}
        )


class TestFuzzyNumberMatch:
    def test_single_digit_reads_are_too_ambiguous_to_repair(self):
        card = _card("mtg-tsr-154-en", "tsr", "154")
        assert not mtg_identify._fuzzy_number_match(card, ["5"])
        assert not mtg_identify._fuzzy_number_match(card, [])

    def test_only_one_digit_may_be_substituted(self):
        card = _card("mtg-tsr-154-en", "tsr", "154")
        assert mtg_identify._fuzzy_number_match(card, ["184"])
        assert not mtg_identify._fuzzy_number_match(card, ["284"])
        assert not mtg_identify._fuzzy_number_match(card, ["293"])


class TestListStamp:
    """The stamp picks a side of a List/original pair; it never picks the artwork."""

    @staticmethod
    def _pair(monkeypatch):
        cards = {
            "mtg-plst-IMA-86-en": _card("mtg-plst-IMA-86-en", "plst", "IMA-86"),
            "mtg-ima-86-en": _card("mtg-ima-86-en", "ima", "86"),
            "mtg-ema-138-en": _card("mtg-ema-138-en", "ema", "138"),
        }
        twins = {("ima", "86"): "mtg-plst-IMA-86-en", ("plst", "IMA-86"): "mtg-ima-86-en"}
        monkeypatch.setattr(mtg_identify, "_list_twin_id", lambda s, n, lang: twins.get((s, n)))
        monkeypatch.setattr(mtg_identify, "_load_card", lambda card_id: cards[card_id])
        return cards

    def test_stamped_scan_takes_the_list_copy(self, monkeypatch):
        cards = self._pair(monkeypatch)
        assert _stamped_printing(cards["mtg-ima-86-en"], True).id == "mtg-plst-IMA-86-en"
        assert _stamped_printing(cards["mtg-plst-IMA-86-en"], True).id == "mtg-plst-IMA-86-en"

    def test_unstamped_scan_takes_the_original_printing(self, monkeypatch):
        cards = self._pair(monkeypatch)
        assert _stamped_printing(cards["mtg-plst-IMA-86-en"], False).id == "mtg-ima-86-en"
        assert _stamped_printing(cards["mtg-ima-86-en"], False).id == "mtg-ima-86-en"

    def test_a_printing_the_list_never_carried_cannot_be_the_stamped_scan(self, monkeypatch):
        """Eternal Masters wins on artwork, but The List has no copy of it."""
        cards = self._pair(monkeypatch)
        scored = [_score("mtg-ema-138-en", 4), _score("mtg-ima-86-en", 8)]
        assert _stamped_printing(cards["mtg-ema-138-en"], True) is None
        assert _rerank_by_list_stamp(scored, cards, True)[0].card_id == "mtg-ima-86-en"

    def test_the_stamp_cannot_rescue_a_distant_image_match(self, monkeypatch):
        cards = self._pair(monkeypatch)
        scored = [_score("mtg-ema-138-en", 4), _score("mtg-ima-86-en", 20)]
        assert _rerank_by_list_stamp(scored, cards, True)[0].card_id == "mtg-ema-138-en"
