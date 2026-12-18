"""Tests for the shared grading detector/parser (PSA/BGS/CGC)."""

import pytest

from app.services.grading import _normalize_grade, is_graded, parse_grading
from app.services.listing_health import resolve_display_condition


class TestParseGrading:
    def test_from_title(self):
        g = parse_grading({"title": "2021 POKEMON 25TH ANNIVERSARY COLLECTION #002 MEW PSA 10"})
        assert g.graded
        assert g.company == "PSA"
        assert g.grade == "10"

    def test_from_aspects(self):
        g = parse_grading({"aspects": {"Professional Grader": "BGS", "Grade": "9.5", "Graded": "Yes"}})
        assert g.graded
        assert g.company == "BGS"
        assert g.grade == "9.5"

    def test_aspects_grade_with_label(self):
        g = parse_grading({"aspects": {"Professional Grader": "PSA", "Grade": "GEM MT 10"}})
        assert g.company == "PSA"
        assert g.grade == "10"

    def test_condition_id_only(self):
        g = parse_grading({"condition_id": 2750})
        assert g.graded
        assert g.company is None
        assert g.grade is None

    def test_graded_aspect_lowercase_yes(self):
        assert parse_grading({"aspects": {"Graded": "yes"}}).graded

    def test_cgc_half_grade_from_title(self):
        g = parse_grading({"title": "Charizard CGC 8.5 Base Set"})
        assert g.company == "CGC"
        assert g.grade == "8.5"

    def test_raw_card_not_graded(self):
        g = parse_grading({"title": "Pikachu 58/102 Base Set Near Mint"})
        assert not g.graded
        assert g.company is None
        assert g.grade is None

    def test_aspects_take_precedence_over_title(self):
        g = parse_grading({"title": "Charizard PSA 9", "aspects": {"Professional Grader": "PSA", "Grade": "10"}})
        assert g.grade == "10"

    def test_missing_keys_safe(self):
        assert parse_grading({}).graded is False


class TestNormalizeGrade:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("10.0", "10"),
            ("9.50", "9.5"),
            ("GEM MT 10", "10"),
            ("9", "9"),
            ("8.5", "8.5"),
            ("", None),
            (None, None),
            ("not a grade", None),
        ],
    )
    def test_normalize(self, raw, expected):
        assert _normalize_grade(raw) == expected


class TestRegressionVsDisplayCondition:
    """is_graded must agree with the legacy resolve_display_condition 'Graded' cases."""

    def test_condition_id(self):
        item = {"condition_id": 2750}
        assert is_graded(item)
        assert resolve_display_condition(item, {}) == "Graded"

    def test_graded_aspect(self):
        item = {"aspects": {"Graded": "Yes"}}
        assert is_graded(item)
        assert resolve_display_condition(item, {}) == "Graded"

    def test_title_company(self):
        item = {"title": "Charizard PSA 10 Base Set"}
        assert is_graded(item)
        assert resolve_display_condition(item, {}) == "Graded"

    def test_raw_not_graded(self):
        item = {"title": "Pikachu Base Set"}
        assert not is_graded(item)
        assert resolve_display_condition(item, {}) == "NM"
