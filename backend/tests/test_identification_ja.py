"""
Japanese card identification regression tests.

Tests that Japanese cards are correctly identified and receive English name
backfill via cross-language phash lookup.

Add test cases as (scan_filename, expected_card_id, expected_name_en) tuples.
Drop the corresponding scan/reference image into tests/fixtures/scans/.
"""

import pytest
from PIL import Image

from app.services.identification.hash_index import DEFAULT_EXCLUDED_SET_IDS, UNIQUE_ART_CARD_IDS
from tests.conftest import ITERATIONS, SCANS_DIR

# (scan image filename, expected card ID, expected English name)
JA_CASES: list[tuple[str, str, str]] = [
    ("garchomp_ja.png", "ja-SM10a-24", "Garchomp"),
    ("pikachu_ja.png", "ja-SV2a-025", "Pikachu"),
    ("zapdos_ja.png", "ja-SV5a-027", "Zapdos"),
]

# Energy cards: exact card ID may vary (scanned card may not be in DB),
# but the energy TYPE in name_en must match.
# (scan_filename, expected_name_substring)
JA_ENERGY_CASES: list[tuple[str, str]] = [
    ("lightning_energy_ja.png", "Lightning Energy"),
]


def test_excluded_sets_not_in_hash_index(identifier):
    """Non-mainstream starter/battle deck sets must not be in the BK-tree index.

    The one sanctioned exception is UNIQUE_ART_CARD_IDS — a handful of Trainer
    Kit deck leaders whose artwork exists nowhere else. Everything else in those
    sets is a reprint that would displace the canonical printing, so the leak
    must be exactly the allowlist and nothing more.
    """
    index = identifier._index
    leaked = {card_id: set_id for card_id, set_id in index.card_set_ids.items() if set_id in DEFAULT_EXCLUDED_SET_IDS}
    unsanctioned = {cid: sid for cid, sid in leaked.items() if cid not in UNIQUE_ART_CARD_IDS}
    assert not unsanctioned, (
        f"Found {len(unsanctioned)} card(s) from excluded sets in hash index: {dict(list(unsanctioned.items())[:5])}"
    )
    # The allowlist must actually take effect, or the two Trainer Kit scans in
    # test_identification.py would silently regress to a wrong card.
    assert set(leaked) == set(UNIQUE_ART_CARD_IDS), (
        f"allowlisted cards missing from the index: {sorted(set(UNIQUE_ART_CARD_IDS) - set(leaked))}"
    )


@pytest.mark.parametrize(
    "scan_file,expected_id,expected_name_en",
    JA_CASES,
    ids=[c[0] for c in JA_CASES],
)
def test_ja_identification_deterministic(identifier, scan_file, expected_id, expected_name_en):
    path = SCANS_DIR / scan_file
    assert path.exists(), f"Scan fixture not found: {path}"
    image = Image.open(path).convert("RGB")

    results = []
    for _ in range(ITERATIONS):
        resp = identifier.identify(image, use_ocr_fallback=False, max_results=5, language="ja")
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

    # English name backfill: name_en should be populated via cross-language lookup
    actual_name_en = first.top_match.card.name_en
    assert actual_name_en == expected_name_en, f"Expected name_en='{expected_name_en}', got '{actual_name_en}'"


@pytest.mark.parametrize(
    "scan_file,expected_name_substr",
    JA_ENERGY_CASES,
    ids=[c[0] for c in JA_ENERGY_CASES],
)
def test_ja_energy_type_correct(identifier, scan_file, expected_name_substr):
    """Energy cards must be identified as the correct energy TYPE.

    The exact card ID may differ (scanned card may not exist in DB),
    but the name_en must contain the expected energy type keyword.
    """
    path = SCANS_DIR / scan_file
    assert path.exists(), f"Scan fixture not found: {path}"
    image = Image.open(path).convert("RGB")

    results = []
    for _ in range(ITERATIONS):
        resp = identifier.identify(image, use_ocr_fallback=False, max_results=5, language="ja")
        results.append(resp)

    card_ids = [r.top_match.card.id for r in results]

    # Determinism
    assert len(set(card_ids)) == 1, (
        f"Non-deterministic: got {len(set(card_ids))} distinct top matches across {ITERATIONS} runs: {set(card_ids)}"
    )

    # Energy type correctness
    first = results[0]
    name_en = first.top_match.card.name_en or ""
    assert expected_name_substr in name_en, (
        f"Expected name_en to contain '{expected_name_substr}', "
        f"got '{name_en}' (id={first.top_match.card.id}, "
        f"confidence={first.top_match.confidence:.1f}%, method={first.top_match.method})"
    )
