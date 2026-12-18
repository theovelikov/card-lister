"""
Identification regression tests.

Add test cases as (scan_filename, expected_card_id) tuples.
Drop the corresponding scan photo into tests/fixtures/scans/.
"""

import pytest
from PIL import Image

from tests.conftest import ITERATIONS, SCANS_DIR

# (scan image filename, expected card ID)
CASES: list[tuple[str, str]] = [
    ("haxorus.png", "sv6pt5-46"),
    ("carracosta.png", "sv7-38"),
    ("froslass.png", "sv6-53"),
    ("gouging_fire.png", "sv8-38"),
    ("iron_crown.png", "sv8-132"),
    ("pawmot.png", "me2-34"),
    ("cramorant.png", "swshp-SWSH086"),
    ("here_comes_team_rocket.png", "cel25c-15_A2"),
    ("tornadus.png", "swsh6-125"),
    ("lucario.png", "swshp-SWSH213"),
    ("koraidon.png", "me2pt5-121"),
    ("precious_trolley.png", "sv8-185"),
    ("latias.png", "sv8-76"),
    ("amulet_of_hope.png", "sv8-162"),
    ("ogerpon.png", "svp-166"),
    ("grass_energy_mee.png", "mee-1"),
    ("water_energy_mee.png", "mee-3"),
    ("lightning_energy_sve.png", "sve-12"),
    ("crabrawler.png", "swsh6-84"),
    ("dragapult.png", "swshp-SWSH096"),
    ("charizard.png", "sv4pt5-54"),
    ("hitmontop.png", "swsh4-88"),
    ("mudbray.png", "swsh4-96"),
    ("groudon.png", "me2pt5-108"),
    ("spectrier.png", "me2pt5-98"),
    ("gastly.png", "me2pt5-123"),
    ("weavile_mep.png", "mep-21"),
    # latios_xytk moved to XFAIL_CASES — xytkb excluded from matching
    ("whimsicott.png", "sv8pt5-8"),
    ("dedenne_g1.png", "g1-RC10"),
    ("jirachi_g1.png", "g1-RC13"),
    ("irida.png", "swsh10-147"),
    ("therapeutic_energy.png", "sv2-193"),
    ("wondrous_patch.png", "me2-94"),
    ("volcarona_xy7.png", "xy7-17"),
    ("shaymin_lot33.png", "sm8-33"),
    ("gift_energy.png", "swsh11-171"),
    ("vengeful_punch.png", "sv3-197"),
    ("judge_dri.png", "sv10-167"),
    ("artazon.png", "sv2-171"),
    ("mystery_garden.png", "me1-122"),
    ("fire_energy_sve.png", "sve-26"),
    ("grass_energy_sve.png", "sve-25"),
    ("darkness_energy_mee.png", "mee-7"),
    ("metal_energy_galaxy.png", "swsh12pt5-159"),  # galaxy-foil basic Metal Energy — symbol-shape rerank
    ("xerneas_cel25.png", "cel25-12"),  # full-holo Celebrations — RGB phash collapses, hue-tree rescue
    # Trainer Kit deck leaders. Their kits stay excluded as reprint decks; these
    # two carry kit-exclusive art and are admitted by id (UNIQUE_ART_CARD_IDS).
    ("excadrill_bwtk.png", "bwtke-30"),  # shares art with bwtke-17, split by the printed 30/30
    ("latios_xytk.png", "xytkb-30"),
]

# Cards where phash finds the correct card but not at rank #1.
# Tracked as xfail so they appear in test output without blocking CI.
XFAIL_CASES: list[tuple[str, str]] = []


@pytest.mark.slow
@pytest.mark.parametrize("scan_file,expected_id", CASES, ids=[c[0] for c in CASES])
def test_identification_deterministic(identifier, scan_file, expected_id):
    path = SCANS_DIR / scan_file
    assert path.exists(), f"Scan fixture not found: {path}"
    image = Image.open(path).convert("RGB")

    results = []
    for _ in range(ITERATIONS):
        resp = identifier.identify(image, use_ocr_fallback=True, max_results=5)
        results.append(resp)

    card_ids = [r.top_match.card.id for r in results]

    # Determinism: all iterations must produce the same top match
    assert len(set(card_ids)) == 1, (
        f"Non-deterministic: got {len(set(card_ids))} distinct top matches across {ITERATIONS} runs: {set(card_ids)}"
    )

    # Correctness: top match must be the expected card
    actual_id = card_ids[0]
    first = results[0]
    confidence = first.top_match.confidence
    method = first.top_match.method

    assert actual_id == expected_id, (
        f"Expected {expected_id}, got {actual_id} (confidence={confidence:.1f}%, method={method})"
    )


@pytest.mark.slow
@pytest.mark.xfail(reason="Known limitation — see XFAIL_CASES comments")
@pytest.mark.parametrize("scan_file,expected_id", XFAIL_CASES, ids=[c[0] for c in XFAIL_CASES])
def test_identification_xfail(identifier, scan_file, expected_id):
    """Same as test_identification_deterministic but expected to fail."""
    path = SCANS_DIR / scan_file
    assert path.exists(), f"Scan fixture not found: {path}"
    image = Image.open(path).convert("RGB")

    resp = identifier.identify(image, use_ocr_fallback=True, max_results=5)
    actual_id = resp.top_match.card.id
    confidence = resp.top_match.confidence
    method = resp.top_match.method

    assert actual_id == expected_id, (
        f"Expected {expected_id}, got {actual_id} (confidence={confidence:.1f}%, method={method})"
    )


@pytest.mark.slow
def test_upside_down_scan_reports_orientation_correction(identifier):
    """An upside-down scan still matches, and the response records the 180°
    correction so ingest can re-orient the stored preview + front estimates.

    Guards the reverse-holo case where ingest OCR (orient_scan) can't decide
    the flip: the identifier's phash 180-retry is authoritative and must be
    surfaced, not swallowed."""
    image = Image.open(SCANS_DIR / "carracosta.png").convert("RGB")

    upright = identifier.identify(image, use_ocr_fallback=True, max_results=5)
    assert upright.orientation_correction == 0

    flipped = identifier.identify(image.rotate(180), use_ocr_fallback=True, max_results=5)
    assert flipped.top_match.card.id == upright.top_match.card.id
    assert flipped.orientation_correction == 180


@pytest.mark.slow
@pytest.mark.parametrize(
    "transpose,expected_correction",
    [
        (Image.Transpose.ROTATE_90, 90),
        (Image.Transpose.ROTATE_270, 270),
    ],
)
def test_sideways_scan_reports_orientation_correction(identifier, transpose, expected_correction):
    """A missed ingest contour still recovers at identification time and
    reports the correction needed by the stored preview."""
    image = Image.open(SCANS_DIR / "carracosta.png").convert("RGB")
    upright = identifier.identify(image, use_ocr_fallback=True, max_results=5)

    sideways = identifier.identify(image.transpose(transpose), use_ocr_fallback=True, max_results=5)

    assert sideways.top_match.card.id == upright.top_match.card.id
    assert sideways.orientation_correction == expected_correction
