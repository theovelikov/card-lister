"""Tests for app.services.ocr — text cleaning and regex patterns."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.ocr import (
    _DIGITS_RE,
    _HP_FORWARD_RE,
    _HP_REVERSE_RE,
    _SET_NUMBER_RE,
    _clean_number_text,
    _clean_text,
    _strip_evolution_text,
)

# ---------------------------------------------------------------------------
# _clean_text
# ---------------------------------------------------------------------------


class TestCleanText:
    def test_strips_leading_trailing_whitespace(self):
        assert _clean_text("  Pikachu  ") == "Pikachu"

    def test_collapses_internal_whitespace(self):
        assert _clean_text("Pikachu   VMAX   GX") == "Pikachu VMAX GX"

    def test_removes_special_chars_keeps_letters(self):
        assert _clean_text("Pikachu!@#$%") == "Pikachu"

    def test_keeps_accented_characters(self):
        result = _clean_text("Pokémon éÉ")
        assert "é" in result
        assert "É" in result

    def test_removes_leading_digit_sequences(self):
        assert _clean_text("123 Pikachu") == "Pikachu"

    def test_keeps_hyphens_and_apostrophes(self):
        result = _clean_text("Mr. Mime's Ice-Cream")
        assert "." in result
        assert "'" in result
        assert "-" in result


class TestStripEvolutionText:
    def test_keeps_title_and_removes_evolution_label(self):
        assert _strip_evolution_text("Gallade Evolves from Kirlia") == "Gallade"

    def test_evolution_label_alone_is_not_a_name(self):
        assert _strip_evolution_text("Evolves from Kirlia") == ""

    def test_evolution_label_without_ocr_spaces_is_removed(self):
        assert _strip_evolution_text("noise EvolvesfromRockruff") == "noise"

    def test_evolution_label_with_clipped_prefix_is_removed(self):
        assert _strip_evolution_text("noise lves from Rockruff") == "noise"

    def test_evolution_label_with_split_garbled_prefix_is_removed(self):
        assert _strip_evolution_text("noise F volves from Rockruff") == "noise"


# ---------------------------------------------------------------------------
# _clean_number_text
# ---------------------------------------------------------------------------


class TestCleanNumberText:
    def test_strips_non_alphanumeric_except_slash_hyphen(self):
        result = _clean_number_text("095/131!!!")
        assert "!" not in result

    def test_strips_whitespace(self):
        assert _clean_number_text("  095/131  ") == "095/131"

    def test_collapses_internal_whitespace(self):
        result = _clean_number_text("095  /  131")
        assert "  " not in result

    def test_preserves_alphanumeric(self):
        result = _clean_number_text("TG01/TG30")
        assert "TG01" in result
        assert "TG30" in result


# ---------------------------------------------------------------------------
# Regex patterns
# ---------------------------------------------------------------------------


class TestSetNumberRegex:
    def test_matches_with_spaces(self):
        m = _SET_NUMBER_RE.search("95 / 131")
        assert m is not None

    def test_matches_mixed_prefix_and_plain(self):
        m = _SET_NUMBER_RE.search("RC10/32")
        assert m is not None
        assert m.group(1) == "RC10"
        assert m.group(2) == "32"

    def test_matches_prefix_in_surrounding_text(self):
        m = _SET_NUMBER_RE.search("Illus. kanahei RC10/RC32+")
        assert m is not None
        assert m.group(1) == "RC10"
        assert m.group(2) == "RC32"


class TestHPForwardRegex:
    def test_matches_hp_120(self):
        m = _HP_FORWARD_RE.search("120 HP")
        assert m is not None
        assert m.group(1) == "120"

    def test_matches_no_space(self):
        m = _HP_FORWARD_RE.search("120HP")
        assert m is not None
        assert m.group(1) == "120"

    def test_case_insensitive(self):
        m = _HP_FORWARD_RE.search("120 hp")
        assert m is not None


class TestHPReverseRegex:
    def test_matches_hp_120(self):
        m = _HP_REVERSE_RE.search("HP 120")
        assert m is not None
        assert m.group(1) == "120"

    def test_matches_no_space(self):
        m = _HP_REVERSE_RE.search("HP120")
        assert m is not None
        assert m.group(1) == "120"

    def test_case_insensitive(self):
        m = _HP_REVERSE_RE.search("hp 60")
        assert m is not None
        assert m.group(1) == "60"


class TestDigitsRegex:
    def test_matches_two_or_more_digits(self):
        assert _DIGITS_RE.search("25") is not None
        assert _DIGITS_RE.search("095") is not None

    def test_no_match_for_single_digit(self):
        assert _DIGITS_RE.search("5") is None


# ---------------------------------------------------------------------------
# _extract_set_number memoization + Tesseract timeout handling
# ---------------------------------------------------------------------------

import threading

from PIL import Image as _PILImage

import app.services.ocr as ocr_mod
from app.services.ocr import _extract_set_number


def _blank_card(color: str = "white") -> _PILImage.Image:
    return _PILImage.new("RGB", (200, 280), color)


class TestSetNumberMemo:
    def test_same_object_runs_pipeline_once(self, monkeypatch):
        calls = []
        monkeypatch.setattr(
            ocr_mod, "_extract_set_number_from_region", lambda region, top_trim=None: calls.append(1) or ""
        )
        img = _blank_card()
        first = _extract_set_number(img)
        count_after_first = len(calls)
        assert count_after_first > 0
        second = _extract_set_number(img)
        assert len(calls) == count_after_first
        assert first == second

    def test_distinct_identical_images_run_separately(self, monkeypatch):
        calls = []
        monkeypatch.setattr(
            ocr_mod, "_extract_set_number_from_region", lambda region, top_trim=None: calls.append(1) or ""
        )
        _extract_set_number(_blank_card())
        count_after_first = len(calls)
        _extract_set_number(_blank_card())
        assert len(calls) == 2 * count_after_first

    def test_concurrent_same_object_dedups(self, monkeypatch):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def slow_uncached(image):
            calls.append(1)
            started.set()
            release.wait(timeout=5)
            return "12/345"

        monkeypatch.setattr(ocr_mod, "_extract_set_number_uncached", slow_uncached)
        img = _blank_card()
        results = {}

        def owner():
            results["a"] = _extract_set_number(img)

        def waiter():
            started.wait(timeout=5)
            results["b"] = _extract_set_number(img)
            release.set()

        t1 = threading.Thread(target=owner)
        t2 = threading.Thread(target=waiter)
        t1.start()
        t2.start()
        # The waiter blocks on the owner's future; releasing lets both finish.
        started.wait(timeout=5)
        release.set()
        t1.join(timeout=5)
        t2.join(timeout=5)
        assert results == {"a": "12/345", "b": "12/345"}
        assert len(calls) == 1

    def test_exception_not_cached(self, monkeypatch):
        attempts = []

        def flaky(image):
            attempts.append(1)
            if len(attempts) == 1:
                raise ValueError("boom")
            return "9/99"

        monkeypatch.setattr(ocr_mod, "_extract_set_number_uncached", flaky)
        img = _blank_card()
        import pytest

        with pytest.raises(ValueError):
            _extract_set_number(img)
        assert _extract_set_number(img) == "9/99"
        assert len(attempts) == 2


class TestTesseractTimeout:
    def test_timeout_yields_none_without_raising(self, monkeypatch):
        if not ocr_mod.tesseract_available():
            import pytest

            pytest.skip("Tesseract not installed")

        def raise_timeout(*args, **kwargs):
            raise RuntimeError("Tesseract process timeout")

        monkeypatch.setattr(ocr_mod.pytesseract, "image_to_string", raise_timeout)
        assert _extract_set_number(_blank_card()) is None

    def test_all_calls_pass_timeout(self):
        import inspect

        src = inspect.getsource(ocr_mod)
        bare_calls = [
            line
            for line in src.splitlines()
            if "image_to_string(" in line and "timeout" not in line and "def " not in line
        ]
        # Multi-line calls put timeout= on a later line; verify none of the
        # single-line invocations omit it.
        single_line = [line for line in bare_calls if line.rstrip().endswith(")))") or line.rstrip().endswith("))")]
        assert single_line == []


# ---------------------------------------------------------------------------
# Copyright-year rejection in set-number extraction
# ---------------------------------------------------------------------------


def _region_reader(*reads: str):
    """Stub _extract_set_number_from_region, returning *reads* in crop order."""
    queue = list(reads)

    def read(region, top_trim=None):
        return queue.pop(0) if queue else ""

    return read


class TestCopyrightYearNotASetNumber:
    def test_bare_year_is_not_a_set_number(self, monkeypatch):
        """Regression: Chilling Reign Malamar 070/198. The bottom crops read the
        "©2021" line as "02021", which "verified" a promo numbered 21 and stole
        the match."""
        monkeypatch.setattr(ocr_mod, "_extract_set_number_from_region", _region_reader("02021"))
        assert _extract_set_number(_blank_card()) is None

    def test_year_read_does_not_shadow_a_later_crop(self, monkeypatch):
        monkeypatch.setattr(ocr_mod, "_extract_set_number_from_region", _region_reader("2021", "", "70/198"))
        assert _extract_set_number(_blank_card()) == "70/198"

    def test_digits_beside_the_year_still_win(self, monkeypatch):
        monkeypatch.setattr(ocr_mod, "_extract_set_number_from_region", _region_reader("2021 070"))
        assert _extract_set_number(_blank_card()) == "070"

    def test_numbered_pair_that_reads_like_a_year_is_kept(self, monkeypatch):
        """ "20/21" concatenates to "2021" — the slash keeps it a real number."""
        monkeypatch.setattr(ocr_mod, "_extract_set_number_from_region", _region_reader("20/21"))
        assert _extract_set_number(_blank_card()) == "20/21"

    def test_five_digit_read_is_not_treated_as_a_year(self, monkeypatch):
        monkeypatch.setattr(ocr_mod, "_extract_set_number_from_region", _region_reader("20211"))
        assert _extract_set_number(_blank_card()) == "20211"

    def test_dual_copyright_year_is_rejected(self, monkeypatch):
        """Regression: Numel 13/78. Pokemon GO stacks two copyright marks on one
        line ("(c)2022 Niantic, (c)2022 Pokemon"), so the year survives with two
        leading digits — "062022" — and raised a false "Set mismatch"."""
        monkeypatch.setattr(ocr_mod, "_extract_set_number_from_region", _region_reader("062022"))
        assert _extract_set_number(_blank_card()) is None


class TestNumberOnlyFallbackNeedsACleanRead:
    """Measured over 34.5k stored readings the number-only fallback was right 6%
    of the time — it was mining stray digits off the copyright strip. It now
    fires only when the crop yields exactly one digit run."""

    def test_scattered_digits_are_declined(self, monkeypatch):
        # The real Numel 13/78 read, once its year is discounted: pure noise.
        monkeypatch.setattr(ocr_mod, "_extract_set_number_from_region", _region_reader("6 5 2 2022"))
        assert _extract_set_number(_blank_card()) is None

    def test_clean_single_run_still_reads(self, monkeypatch):
        monkeypatch.setattr(ocr_mod, "_extract_set_number_from_region", _region_reader("SWSH086"))
        assert _extract_set_number(_blank_card()) == "086"

    def test_number_only_read_cannot_displace_pair_from_later_crop(self, monkeypatch):
        monkeypatch.setattr(
            ocr_mod,
            "_extract_set_number_from_region",
            _region_reader("201", "", "66/108"),
        )
        assert _extract_set_number(_blank_card()) == "66/108"


# ---------------------------------------------------------------------------
# Untrimmed retry for a collector line that sits high in the crop
# ---------------------------------------------------------------------------


class TestUntrimmedRetry:
    """The default top-trim keeps the regulation-mark/set-code row out of the read,
    but on cards whose collector line sits high in the crop it slices the digits in
    half instead — Fan Rotom ASC 171/217 came back as nothing at all, so the scan
    fell through to the earliest-print default and was labelled Stellar Crown."""

    @staticmethod
    def _trim_sensitive(trimmed: str, untrimmed: str):
        def read(region, top_trim=None):
            return untrimmed if top_trim == 0.0 else trimmed

        return read

    def test_untrimmed_retry_recovers_a_pair_no_crop_could_read(self, monkeypatch):
        monkeypatch.setattr(
            ocr_mod,
            "_extract_set_number_from_region",
            self._trim_sensitive("othe 41 427 4S", "171/217"),
        )
        assert _extract_set_number(_blank_card()) == "171/217"

    def test_untrimmed_retry_cannot_displace_an_earlier_pair(self, monkeypatch):
        # The retry runs last and only on failure, so a crop that already read a pair
        # keeps it — this is what makes the extra attempt strictly additive.
        monkeypatch.setattr(
            ocr_mod,
            "_extract_set_number_from_region",
            self._trim_sensitive("088/217", "10/088"),
        )
        assert _extract_set_number(_blank_card()) == "088/217"

    def test_untrimmed_retry_still_rejects_a_copyright_year(self, monkeypatch):
        monkeypatch.setattr(
            ocr_mod,
            "_extract_set_number_from_region",
            self._trim_sensitive("", "2026/2026"),
        )
        assert _extract_set_number(_blank_card()) is None
