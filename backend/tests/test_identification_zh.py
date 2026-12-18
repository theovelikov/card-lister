"""
Chinese card identification regression tests.

Tests that Chinese cards are correctly identified and receive English name
backfill via cross-language phash lookup.

Add test cases as (scan_filename, expected_card_id, expected_name_en) tuples.
Drop the corresponding scan/reference image into tests/fixtures/scans/.
"""

import pytest
from PIL import Image

from tests.conftest import ITERATIONS, SCANS_DIR

# (scan image filename, expected card ID, expected English name)
ZH_CASES: list[tuple[str, str, str]] = [
    ("zh_img_0001.png", "ch-CBB2C-072", "Umbreon"),
    ("zh_img_0003.png", "ch-CBB2C-009", "Eevee"),
    ("zh_img_0007.png", "ch-CBB2C-058", "Espeon"),
    ("zh_img_0009.png", "ch-CBB2C-045", "Flareon"),
    ("zh_img_0011.png", "ch-CBB2C-074", "Umbreon"),
    ("zh_img_0013.png", "ch-CBB2C-118", "Sylveon"),
    ("zh_img_0015.png", "ch-CBB2C-080", "Umbreon"),
    ("zh_img_0017.png", "ch-CBB2C-033", "Jolteon"),
    ("zh_img_0019.png", "ch-CBB2C-001", "Eevee"),
    ("zh_img_0021.png", "ch-CBB2C-060", "Espeon"),
    ("zh_img_0023.png", "ch-CBB2C-119", "Sylveon"),
    ("zh_img_0025.png", "ch-CBB2C-073", "Umbreon"),
    ("zh_img_0027.png", "ch-CBB2C-046", "Flareon"),
    ("zh_img_0029.png", "ch-CBB2C-016", "Vaporeon"),
    ("zh_img_0031.png", "ch-CBB2C-111", "Glaceon"),
    ("zh_img_0033.png", "ch-CBB2C-044", "Flareon"),
    ("zh_img_0035.png", "ch-CBB2C-019", "Vaporeon"),  # printed 0204/14
    ("zh_img_0037.png", "ch-CBB2C-072", "Umbreon"),
    # 0039 and 0059 are Trainers, not the Pikachu sub-series they used to assert:
    # Vol. 2's species list invented an eleven-card Pikachu block the printed set
    # does not contain, and the positional zip draped these two Balls over it.
    # Those phantom rows are now retired (fetch_gem_packs.RETIRED_CARD_IDS).
    ("zh_img_0039.png", "ch-CBB2C-143", "Level Ball"),
    ("zh_img_0041.png", "ch-CBB2C-116", "Sylveon"),
    ("zh_img_0043.png", "ch-CBB2C-004", "Eevee"),
    ("zh_img_0045.png", "ch-CBB2C-030", "Jolteon"),
    ("zh_img_0047.png", "ch-CBB2C-090", "Leafeon"),
    ("zh_img_0049.png", "ch-CBB2C-080", "Umbreon"),
    ("zh_img_0051.png", "ch-CBB2C-002", "Eevee"),
    ("zh_img_0053.png", "ch-CBB2C-060", "Espeon"),
    ("zh_img_0055.png", "ch-CBB2C-066", "Espeon"),
    ("zh_img_0057.png", "ch-CBB2C-117", "Sylveon"),
    ("zh_img_0059.png", "ch-CBB2C-144", "Quick Ball"),
    ("zh_img_0061.png", "ch-CBB2C-016", "Vaporeon"),
    ("zh_img_0063.png", "ch-CBB2C-004", "Eevee"),
    ("zh_img_0065.png", "ch-CBB2C-016", "Vaporeon"),
    ("zh_img_0067.png", "ch-CBB2C-119", "Sylveon"),
    ("zh_img_0069.png", "ch-CBB2C-105", "Glaceon"),
    ("zh_img_0071.png", "ch-CBB2C-004", "Eevee"),
    ("zh_img_0073.png", "ch-CBB2C-103", "Glaceon"),
    ("zh_img_0075.png", "ch-CBB2C-018", "Vaporeon"),
    ("zh_img_0077.png", "ch-CBB2C-073", "Umbreon"),
    ("zh_img_0079.png", "ch-CBB2C-038", "Jolteon"),
    ("zh_img_0081.png", "ch-CBB2C-088", "Leafeon"),
    ("zh_img_0083.png", "ch-CBB2C-104", "Glaceon"),
    ("zh_img_0085.png", "ch-CBB2C-031", "Jolteon"),
    ("zh_img_0087.png", "ch-CBB2C-118", "Sylveon"),
    ("zh_img_0089.png", "ch-CBB2C-055", "Flareon"),
    ("zh_img_0091.png", "ch-CBB2C-022", "Vaporeon"),
    ("zh_img_0093.png", "ch-CBB2C-117", "Sylveon"),
    ("zh_img_0095.png", "ch-CBB2C-105", "Glaceon"),
    ("zh_img_0097.png", "ch-CBB2C-025", "Vaporeon"),
    ("zh_img_0099.png", "ch-CBB2C-017", "Vaporeon"),
    ("zh_img_0101.png", "ch-CBB2C-004", "Eevee"),
    ("zh_img_0103.png", "ch-CBB2C-067", "Espeon"),
    ("zh_img_0105.png", "ch-CBB2C-002", "Eevee"),
    ("zh_img_0107.png", "ch-CBB2C-061", "Espeon"),  # printed 0504/14
    ("zh_img_0109.png", "ch-CBB2C-017", "Vaporeon"),
    ("zh_img_0111.png", "ch-CBB2C-119", "Sylveon"),
    ("zh_img_0113.png", "ch-CBB2C-031", "Jolteon"),
    ("zh_img_0115.png", "ch-CBB2C-122", "Sylveon"),
    ("zh_img_0117.png", "ch-CBB2C-105", "Glaceon"),
    ("zh_img_0119.png", "ch-CBB2C-024", "Vaporeon"),
    ("zh_img_0121.png", "ch-CBB2C-087", "Leafeon"),
    ("zh_img_0123.png", "ch-CBB2C-003", "Eevee"),
    ("zh_img_0125.png", "ch-CBB2C-096", "Leafeon"),
    ("zh_img_0127.png", "ch-CBB2C-120", "Sylveon"),  # printed 0905/15
    ("zh_img_0129.png", "ch-CBB2C-088", "Leafeon"),
    ("zh_img_0131.png", "ch-CBB2C-104", "Glaceon"),
    ("zh_img_0133.png", "ch-CBB2C-031", "Jolteon"),
    ("zh_img_0135.png", "ch-CBB2C-053", "Flareon"),
    ("zh_img_0137.png", "ch-CBB2C-059", "Espeon"),
    ("zh_img_0139.png", "ch-CBB2C-088", "Leafeon"),
    ("zh_img_0141.png", "ch-CBB2C-001", "Eevee"),
    ("zh_img_0143.png", "ch-CBB2C-033", "Jolteon"),
    ("zh_img_0145.png", "ch-CBB2C-091", "Leafeon"),
    ("zh_img_0147.png", "ch-CBB2C-091", "Leafeon"),
    ("zh_img_0149.png", "ch-CBB2C-058", "Espeon"),
    ("zh_img_0151.png", "ch-CBB2C-024", "Vaporeon"),
    ("zh_img_0153.png", "ch-CBB2C-070", "Espeon"),
    ("zh_img_0155.png", "ch-CBB2C-013", "Eevee"),
    ("zh_img_0157.png", "ch-CBB2C-070", "Espeon"),
    ("zh_img_0159.png", "ch-CBB2C-028", "Vaporeon"),
    ("zh_img_0161.png", "ch-CBB2C-081", "Umbreon"),
    # The six Energies share three artworks (each plain printing and its stamped
    # twin sit ~2 bits apart in phash), so the image only narrows the search to
    # this set — the printed 1101/06 is what picks the row.
    ("zh_img_0163.png", "ch-CBB2C-146", "Lightning Energy"),
    ("zh_img_0165.png", "ch-CS151C-006", "Charizard ex"),
    ("zh_img_0167.png", "ch-CBB1C-005", "Sprigatito"),
    ("zh_img_0169.png", "ch-CBB1C-028", "Crocalor"),
    ("zh_img_0171.png", "ch-CBB1C-035", "Quaxly"),
]


@pytest.mark.parametrize(
    "scan_file,expected_id,expected_name_en",
    ZH_CASES,
    ids=[c.values[0] if hasattr(c, "values") else c[0] for c in ZH_CASES],
)
def test_zh_identification_deterministic(identifier, scan_file, expected_id, expected_name_en):
    path = SCANS_DIR / scan_file
    assert path.exists(), f"Scan fixture not found: {path}"
    image = Image.open(path).convert("RGB")

    results = []
    for _ in range(ITERATIONS):
        resp = identifier.identify(image, use_ocr_fallback=True, max_results=5, language="ch", verify_set=True)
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
