"""End-to-end regressions from real watcher sessions reported July 22, 2026."""

from pathlib import Path

import pytest
from PIL import Image

FIXTURES = Path(__file__).parent / "fixtures" / "scans" / "regressions"

CASES = [
    ("ho_oh_celebrations_a.png", "cel25-1"),
    ("ho_oh_celebrations_b.png", "cel25-1"),
    ("sableye_lost_origin.png", "swsh11-70"),
    ("camerupt_ascended_heroes.png", "me2pt5-28"),
    ("sylveon_pokemon_go.png", "pgo-35"),
    ("flabebe_scarlet_violet.png", "sv1-91"),
    ("gallade_chilling_reign.png", "swsh6-81"),
    ("altaria_champions_path.png", "swsh35-49"),
    ("drampa_ascended_heroes.png", "me2pt5-176"),
    ("fan_rotom_ascended_heroes.png", "me2pt5-171"),
    ("mismagius_ascended_heroes.png", "me2pt5-86"),
    ("kirlia_ascended_heroes.png", "me2pt5-88"),
    ("ultra_ball_brilliant_stars.png", "swsh9-150"),
]


@pytest.mark.slow
@pytest.mark.parametrize("filename,expected_id", CASES, ids=[case[0] for case in CASES])
def test_session_misidentification_regressions(identifier, filename: str, expected_id: str):
    with Image.open(FIXTURES / filename) as source:
        response = identifier.identify(source.convert("RGB"), use_ocr_fallback=True, max_results=5)

    assert response.top_match.card.id == expected_id, (
        f"expected {expected_id}, got {response.top_match.card.id} "
        f"via {response.top_match.method} ({response.top_match.confidence:.1f}%)"
    )
