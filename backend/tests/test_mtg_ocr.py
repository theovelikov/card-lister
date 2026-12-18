"""Tests for the MTG collector info-line parser (app.services.identification.mtg_ocr)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.identification.mtg_ocr import (
    PRINTED_LANG_TO_SCRYFALL,
    _merge_copyright_line,
    _read_an_info_block,
    parse_copyright_line,
    parse_info_text,
)


class TestGrammarA:
    """Pre-March-of-the-Machine: number/total + rarity, then set • lang."""

    def test_basic_nonfoil(self):
        r = parse_info_text("047/277 U\nMID • EN")
        assert r is not None
        assert r["collector_number"] == "47"
        assert r["total"] == "277"
        assert r["rarity_letter"] == "U"
        assert r["set_code"] == "MID"
        assert r["lang_code"] == "en"
        assert r["foil"] is False

    def test_foil_star_bullet(self):
        # Traditional foil prints a ★ (often OCR'd as '*') instead of '•'.
        r = parse_info_text("047/277 U\nMID * EN")
        assert r["foil"] is True


class TestGrammarB:
    """March of the Machine onward: rarity letter first, 4-digit number, no total."""

    def test_motm_zero_padded(self):
        r = parse_info_text("M 0123\nMOM • EN")
        assert r is not None
        assert r["collector_number"] == "123"
        assert r["rarity_letter"] == "M"
        assert r["total"] is None
        assert r["set_code"] == "MOM"

    def test_three_digit(self):
        r = parse_info_text("R 073\nONE • EN")
        assert r["collector_number"] == "73"
        assert r["rarity_letter"] == "R"


class TestPaddedNumberFromTheDigitsPass:
    """The same totalless frame when the general pass cannot read its rarity letter.

    Grammar B needs the space between 'C' and '0153' to survive, and on a real
    scan it often does not: the letter comes back glued ('C0153'), as a currency
    glyph ('¢ 0153'), or not at all. The digits-only pass reads the number every
    time — the leading zero is what makes it safe to take on its own.
    """

    def test_glued_rarity_letter_still_yields_the_number(self):
        r = parse_info_text("C0153 | | it &\nWOE ¢EN &©® Urtan Votn", "0153\n0153\n0")
        assert r["collector_number"] == "153"
        assert r["total"] is None
        assert r["set_code"] == "WOE"

    def test_padded_read_beats_a_pair_assembled_from_noise(self):
        # Wilds of Eldraine prints no total, so any pair over these crops is two
        # unrelated fragments: '112' from a rules-text line and the '1' below it
        # came back as 0/1 and left the artwork to pick between the booster
        # printing and the promo pack one.
        r = parse_info_text("C0153\nWOE ¢EN", "112\n0153\n0\n\n/1\n0153\n0")
        assert r["collector_number"] == "153"
        assert r["number_candidates"][0] == "153"
        assert r["total"] is None

    def test_a_padded_number_with_a_total_keeps_its_total(self):
        # The 2015 frame pads too. Both grammars read 47 there, and the pair is
        # the better read of the two because it carries the set total with it.
        r = parse_info_text("047/277 U\nMID • EN", "047/277")
        assert r["collector_number"] == "47"
        assert r["total"] == "277"

    def test_unpadded_digits_are_still_ignored(self):
        # The number-only fallback this replaces mined the copyright strip for
        # bare digit runs and was wrong 94% of the time. Only the padding reads.
        r = parse_info_text("", "153\n153\n2012")
        assert r is None or r["collector_number"] is None


class TestLanguageCodes:
    def test_all_printed_codes_map(self):
        cases = {
            "EN": "en",
            "JP": "ja",
            "FR": "fr",
            "DE": "de",
            "IT": "it",
            "SP": "es",
            "PT": "pt",
            "KR": "ko",
            "RU": "ru",
        }
        for printed, scry in cases.items():
            r = parse_info_text(f"100/281 R\nDMU • {printed}")
            assert r is not None, printed
            assert r["lang_code"] == scry, printed

    def test_mapping_table_complete(self):
        # Every printed code the brief lists resolves to a Scryfall code.
        for printed in ("EN", "SP", "FR", "DE", "IT", "PT", "JP", "KR", "RU", "CS", "CT", "PH"):
            assert printed in PRINTED_LANG_TO_SCRYFALL


class TestPromoAndComposite:
    def test_partial_set_only(self):
        r = parse_info_text("blurry noise\nWOE • EN")
        assert r is not None
        assert r["set_code"] == "WOE"
        assert r["collector_number"] is None

    def test_partial_number_only(self):
        r = parse_info_text("123/456 R\n???")
        assert r is not None
        assert r["collector_number"] == "123"
        assert r["set_code"] is None

    def test_garbage_returns_none(self):
        assert parse_info_text("") is None
        assert parse_info_text("just some words here") is None


class TestMisreadDigits:
    """Real OCR output from the Aug 3, 2026 session's scans.

    At scan resolution Tesseract reads the info line's digits as letters
    (1->i/l/t, 3/4/8/9->s, 6->e, 0->o). The general pass used to fold those
    letters into the collector number, whose digit core then named a real but
    different card in the same set.
    """

    def test_letter_contaminated_number_is_marked_suspect(self):
        # Ahn-Crop Crasher, AKH 117/269, read as "wit7/269": the digit core is
        # 7, which is Cartouche of Solidarity.
        r = parse_info_text("wit7/ 269 U\nAKH • EN")
        assert r["number_suspect"] is True
        assert r["set_code"] == "AKH"

    def test_digits_pass_overrides_the_letter_read(self):
        r = parse_info_text("wit7/ 269 U\nAKH • EN", "117/269\n117/269")
        assert r["collector_number"] == "117"
        assert r["number_suspect"] is False
        assert r["number_candidates"] == ["117"]

    def test_candidates_ranked_by_agreement_across_variants(self):
        r = parse_info_text("", "86/280\n086/280\n8/280\n086/280")
        assert r["number_candidates"][0] == "86"
        assert "8" in r["number_candidates"]

    def test_number_above_total_is_a_split_read(self):
        # Kor Chant's copyright line "73/210" read as "2073/210".
        r = parse_info_text("", "2073/210")
        assert r is None or r["collector_number"] is None

    def test_clean_number_is_not_suspect(self):
        r = parse_info_text("018/272 C\nORI • EN")
        assert r["collector_number"] == "18"
        assert r["number_suspect"] is False


class TestSetCodeLine:
    def test_spaced_glyphs_are_joined(self):
        # Beleren caps are wide-tracked; Tesseract splits them.
        r = parse_info_text("086/105 U\nE O 1 • EN")
        assert r["set_code"] == "EO1"

    def test_rarity_letter_glued_to_code_is_kept_for_the_matcher(self):
        # "CC\nXLN" flattens; the matcher windows the token to find XLN.
        r = parse_info_text("178/279 C\nCC XLN • EN")
        assert "XLN" in r["set_code"]

    def test_the_read_most_binarisations_agree_on_wins(self):
        # Every binarisation OCRs the same crop, so the real line repeats while
        # artwork smeared into letters does not. One noise line reading as a set
        # code plus a language ('...VIS ES') used to win purely by coming first,
        # which matched a Time Spiral Remastered scan to the Spanish Visions #57.
        r = parse_info_text(
            ". ¥ PC oALLUEC VISES \\/ @.\n057/289 U\nTSR + EN be TSUTOMU KAWADE\n"
            "057/289 U\nTSR - EN be TSUTOMU KAWADE\n"
            "057/289 U\nTSR + EN be TSUTOMU KAWADE\n"
        )
        assert r["set_code"] == "TSR"
        assert r["lang_code"] == "en"


class TestPreM15CopyrightLine:
    """Frames before M15 print the pair in the copyright line and nothing else."""

    def test_pair_is_read_from_the_copyright_line(self):
        # Gatecrash "One Thousand Lashes": no set code, no language, and the
        # slash dropped out of the read — the pair is still the only thing that
        # separates it from its identical-art RNA Guild Kit reprint.
        r = parse_info_text("iM &/ 2D 2013 Wizards of the Goast 183 249")
        assert r["collector_number"] == "183"
        assert r["total"] == "249"
        assert r["number_suspect"] is False

    def test_copyright_pair_beats_the_digits_pass_garbage(self):
        # With no info block to read, the digits-only pass returns whatever the
        # artwork and the copyright year degrade into.
        r = parse_info_text(
            "iM &/ 2 2013 Wizards of the Coast 183/249",
            "8/2013183249\n1\n3 534\n/\n1\n/22013183249",
        )
        assert r["collector_number"] == "183"
        assert r["number_candidates"][0] == "183"

    def test_copyright_year_is_not_a_set_total(self):
        # No MTG set totals four digits; "11/2013" is the year, not a pair.
        r = parse_info_text("", "11/2013")
        assert r is None or r["collector_number"] is None

    def test_bare_numbers_without_the_credit_are_ignored(self):
        # The publisher credit is the anchor; two numbers alone are not a pair.
        r = parse_info_text("2013 183 249")
        assert r is None or r["collector_number"] is None

    def test_m15_block_is_unaffected(self):
        # The modern copyright line carries no pair, so the two never collide.
        r = parse_info_text("041/133 U\nGK2 • EN\n™ & © 2019 Wizards of the Coast")
        assert r["collector_number"] == "41"
        assert r["total"] == "133"
        assert r["set_code"] == "GK2"


class TestCopyrightLineReadOnItsOwn:
    """The dedicated pass over the located copyright line."""

    @staticmethod
    def _read(reads):
        parsed = parse_copyright_line(reads)
        if parsed is None:
            return None
        return {k: parsed[k] for k in ("collector_number", "total", "copyright_year")}

    def test_pair_after_the_year(self):
        reads = ["20130233/249", "2013 233/249"]
        assert self._read(reads) == {"collector_number": "233", "total": "249", "copyright_year": "2013"}

    def test_bare_number_past_the_printed_total(self):
        # Dominaria Remastered's retro-frame Mountain: '409/261' would be a lie,
        # so the line prints '409' alone. The leading zero is the '©' glyph.
        reads = ["20230409", "120230409"]
        assert self._read(reads) == {"collector_number": "409", "total": None, "copyright_year": "2023"}

    def test_the_credit_anchors_a_line_whose_year_did_not_survive(self):
        # Conspiracy's line comes back as '20 PGi atus inf the Coast, 147/210'
        # about as often as it comes back with its date: the number is legible
        # where the year is not, and a word of the boilerplate is enough to say
        # the crop is on this line rather than on artwork.
        reads = ["20 PGi atus inf the Coast, 147/210 & eas!", "Pee 20 pAtizatus of the Coase, 147/210 3 ys"]
        assert self._read(reads) == {"collector_number": "147", "total": "210", "copyright_year": None}

    def test_number_and_denominator_are_voted_on_separately(self):
        # Sixth Edition's '204/350' keeps its numerator across every read and
        # spells the denominator differently in each. Handing the matcher the
        # most-agreed number glued to the most-agreed total would have it look
        # for a set printing /390, so the pairs are kept as they were read.
        reads = [
            "SST 00881999 Wiserds of the Coast; Inc, 204/390.",
            "E5981 90321999 Wizards of the Coast, Inc. 204/920.",
            "MER W 25987 90321999 Wazards-of the Coast, Inc. 204/920.",
        ]
        parsed = parse_copyright_line(reads)
        assert parsed["collector_number"] == "204"
        assert parsed["copyright_year"] == "1999"
        assert set(parsed["pair_candidates"]) == {("204", "390"), ("204", "920")}

    def test_a_pair_needs_a_separator_between_its_halves(self):
        # Worldwake's '138/145' loses its slash to the print and comes back as
        # '138445', which reading without one would take for 1384 of 45.
        assert self._read(["1993-2010 Wizards of the Coast LLC 138445"] * 2) is None

    def test_one_read_is_not_enough(self):
        assert parse_copyright_line(["20230409"]) is None

    def test_read_without_a_year_is_not_this_line(self):
        # The rules text and the power/toughness box a mislocated crop catches.
        assert parse_copyright_line(["4/1", "4/1"]) is None

    def test_mangled_year_disqualifies_the_read(self):
        # '1932' is what a smeared '1993' comes back as; nothing else on that
        # line survived either.
        assert parse_copyright_line(["19322", "19322"]) is None

    def test_low_bare_number_is_the_credit_misread(self):
        # A card only prints its number alone when it runs past the set total.
        assert parse_copyright_line(["20062", "20062"]) is None

    def test_truncated_number_loses_to_the_read_that_saw_more(self):
        # The thin '1's of '112/249' drop out of most binarisations; the one
        # read that kept them disqualifies the '2/240' the rest agreed on.
        reads = ["6199320122/240", "6199320122/240", "619932012112/249"]
        assert parse_copyright_line(reads) is None

    def test_pair_outvotes_a_bare_number(self):
        reads = ["2013 233/249", "2013 233/249", "2013233", "2013233"]
        assert parse_copyright_line(reads)["total"] == "249"

    def test_a_split_line_loses_the_tie_to_the_whole_one(self):
        # Conspiracy's '147/210' printed on marble: the reads that filter the
        # frame's grain out with it come back as '14 2/2 10', which offers '2'
        # over '10' — and the two readings drew two votes each, so the fragment
        # won a coin toss for the number the matcher then searched on.
        reads = [
            "20 Wizards of the Coast 14 2/2 10",
            "20 Wizards of the Coast 14 2/2 10",
            "2014 Wizards of the Coast 147/210",
            "2014 Wizards of the Coast 147/210",
        ]
        assert parse_copyright_line(reads)["collector_number"] == "147"


class TestMergingTheCopyrightRead:
    """How a copyright-line read folds into what the info block produced."""

    def test_bare_number_replaces_the_info_block_noise(self):
        # A retro frame has no info block, so what the digits pass found there
        # was artwork: a '0637' that the padded grammar took for a number.
        info = parse_info_text("", "0637")
        merged = _merge_copyright_line(info, {"collector_number": "409", "total": None, "copyright_year": "2023"})
        assert merged["collector_number"] == "409"
        assert merged["number_candidates"] == ["409"]
        assert merged["number_source"] == "copyright_solo"
        assert merged["copyright_year"] == "2023"

    def test_a_block_that_read_its_denominator_is_left_alone(self):
        # The pass never runs on these: the pair it would look for is already in
        # hand, and an M15 frame's copyright line carries no number anyway.
        assert _read_an_info_block(parse_info_text("047/277 U\nMID • EN")) is True

    def test_a_number_without_a_denominator_still_needs_the_line(self):
        # 'C 0153' on a Wilds of Eldraine frame, and the '50' a clipped crop
        # made of a Magic 2014 card printed 150/249.
        assert _read_an_info_block(parse_info_text("", "0153")) is False
