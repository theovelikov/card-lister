from unittest.mock import MagicMock, patch

from PIL import Image

from app.services.identification.ocr_reranking import (
    _names_match_strict,
    ocr_only_identification,
    search_by_name,
)


def test_three_letter_fragment_is_not_a_strict_title_match():
    assert not _names_match_strict("sin", "Single Strike Urshifu VMAX")
    assert _names_match_strict("Mew", "Mew")
    assert _names_match_strict("Professor's Research", "Professor's Research (Professor Sada)")


def test_short_name_database_search_requires_the_complete_title():
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = []
    search_by_name(conn, "sin", None)
    assert "name = ?" in conn.execute.call_args_list[0].args[0]
    assert conn.execute.call_args_list[0].args[1][0] == "sin"


def test_cross_word_four_character_prefix_is_not_queried():
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = []
    search_by_name(conn, "TRA Dfarerermwe", None)
    like_terms = [call.args[1][0] for call in conn.execute.call_args_list]
    assert "%TRA %" not in like_terms


def test_ocr_only_tries_qualified_phrase_before_base_name():
    rows = [
        {
            "id": "swsh11-84",
            "name": "Hisuian Arcanine",
            "number": "84",
            "set_id": "swsh11",
            "set_name": "Lost Origin",
            "set_printed_total": 196,
            "language": "en",
        }
    ]
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = rows
    with patch("app.services.identification.ocr_reranking.get_connection", return_value=conn):
        result = ocr_only_identification(
            Image.new("RGB", (10, 10)),
            text_info={"name": "Hisuian Arcanine D", "set_number": "088/196"},
            visual_candidate_ids={"swsh11-84"},
        )
    assert conn.execute.call_args_list[0].args[1][1] == "%Hisuian Arcanine%"
    assert result.top_match.card.id == "swsh11-84"


def test_fuzzy_number_without_visual_support_cannot_override_visual_name_match():
    rows = [
        {
            "id": "ex12-83",
            "name": "Arcanine ex",
            "number": "83",
            "set_id": "ex12",
            "set_name": "Legend Maker",
            "set_printed_total": 92,
            "language": "en",
        },
        {
            "id": "swsh11-84",
            "name": "Hisuian Arcanine",
            "number": "84",
            "set_id": "swsh11",
            "set_name": "Lost Origin",
            "set_printed_total": 196,
            "language": "en",
        },
    ]
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = rows
    with patch("app.services.identification.ocr_reranking.get_connection", return_value=conn):
        result = ocr_only_identification(
            Image.new("RGB", (10, 10)),
            text_info={"name": "Arcanine", "set_number": "088"},
            visual_candidate_ids={"swsh11-84"},
        )
    assert result.top_match.card.id == "swsh11-84"
