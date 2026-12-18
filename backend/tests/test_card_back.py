"""Tests for the card-back guard.

The guard stands between a scan and identification. A back has nothing OCR can
read, so it falls to phash, and phash returns its nearest neighbour whatever the
input — including two catalog rows whose reference image is itself a Magic card
back. One dropped scanner frame put 67 cards through that path in a single
session.

What matters here is the direction of the errors, not just their count. A missed
back costs one card the user can flip by hand; a *front* mistaken for a back
costs a correct identification and hides a real card behind a warning. The
separation test below is the one that guards the threshold.
"""

from pathlib import Path

import pytest
from PIL import Image

from app.services.identification import card_back
from app.services.identification.card_back import MAX_BACK_DISTANCE, back_distance, is_card_back, is_card_back_file

FIXTURES = Path(__file__).parent / "fixtures" / "scans"

# Every distinct back appearance the scanners produce, plus one fed in upside
# down — cards go through the feeder however they were boxed.
BACKS = [
    "backs/mtg_deckmaster_mtg2_18.png",  # the scan that identified as Inzerva, Heroes of the Realm
    "backs/mtg_deckmaster_upside_down.png",  # 13 of the 67 arrived rotated like this
    "backs/pokemon_en_scanner.png",
    "backs/pokemon_en_photo.png",
    "backs/pokemon_ja_scanner.png",
]

# Fronts spanning both games and both capture paths, weighted towards the ones
# that come closest to a back: dark borders, low contrast, heavy texture.
FRONTS = [
    "mtg/ahn_crop_crasher_akh_117.jpg",
    "mtg/cackling_imp_ddc_41.jpg",
    "mtg/ballista_watcher_vow_143_moire.png",
    "mtg/cloudseeder_tsr_57.png",
    "charizard.png",
    "gastly.png",
    "garchomp_ja.png",
    "zapdos_ja.png",
]


def _open(name: str) -> Image.Image:
    with Image.open(FIXTURES / name) as image:
        return image.convert("RGB")


@pytest.mark.parametrize("name", BACKS)
@pytest.mark.parametrize("angle", [90, 180, 270])
def test_a_back_is_a_back_at_any_orientation(name, angle):
    """Rotation invariance, the thing an upright-only template got wrong.

    Backs fed sideways or upside down scored 24-34 against a single upright
    template — indistinguishable from a front, and silently identified.
    """
    assert is_card_back(_open(name).rotate(angle, expand=True))


# The closest any real front got over the full corpus sweep (700 OCR-confirmed
# fronts): a Nantuko Shaman, whose deskewed view lands here. None of the
# fixtures below come near it — they bottom out around 16 — so without this
# number the test would wave through a threshold that flags real cards.
# Re-derive it with scripts/build_card_back_templates.py --report.
CORPUS_NEAREST_FRONT = 12


def test_the_threshold_stays_clear_of_real_fronts():
    assert MAX_BACK_DISTANCE < CORPUS_NEAREST_FRONT, (
        f"a threshold of {MAX_BACK_DISTANCE} flags fronts that measured {CORPUS_NEAREST_FRONT}"
    )


def test_the_two_populations_do_not_touch():
    """The margin the threshold sits in, measured rather than assumed.

    Fails the moment a new template or a new scanner narrows the gap, which is
    the point at which the threshold needs re-deriving rather than nudging.
    """
    worst_back = max(back_distance(_open(n)) for n in BACKS)
    best_front = min(back_distance(_open(n)) for n in FRONTS)
    assert worst_back <= MAX_BACK_DISTANCE < best_front, f"backs reach {worst_back}, fronts come down to {best_front}"


def test_detection_fails_open_without_templates(tmp_path, monkeypatch):
    """No templates must mean no flags, never a flag on everything.

    A guard that cannot see is not entitled to an opinion: refusing scans
    because an asset went missing would break identification outright.
    """
    monkeypatch.setattr(card_back, "_TEMPLATE_DIR", tmp_path)
    monkeypatch.setattr(card_back, "_template_hashes", None)
    monkeypatch.setattr(card_back, "_templates_failed", False)
    assert not card_back.is_card_back(_open(BACKS[0]))


class TestFileInterface:
    def test_reads_a_back_off_disk(self):
        assert is_card_back_file(FIXTURES / BACKS[0])

    def test_reads_a_front_off_disk(self):
        assert not is_card_back_file(FIXTURES / FRONTS[0])

    def test_a_missing_file_is_not_a_back(self, tmp_path):
        assert not is_card_back_file(tmp_path / "nothing.png")

    def test_an_unreadable_file_is_not_a_back(self, tmp_path):
        broken = tmp_path / "broken.png"
        broken.write_bytes(b"not an image")
        assert not is_card_back_file(broken)
