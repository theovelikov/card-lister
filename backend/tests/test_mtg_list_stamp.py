"""The List's planeswalker stamp, read off real scans of a The List box.

Every stamped scan here identifies as the printing The List copied, so the stamp
is the only thing standing between the card and a wrong-product listing.
"""

from pathlib import Path

from PIL import Image

from app.services.identification.mtg_list_stamp import _MATCH_THRESHOLD, stamp_score

FIXTURES = Path(__file__).parent / "fixtures" / "scans" / "mtg"

STAMPED = [
    "ahn_crop_crasher_akh_117.jpg",
    "cackling_imp_ddc_41.jpg",
    "charging_rhino_bbd_192.jpg",
    "mnemonic_wall_ima_67.jpg",
    "mogg_fanatic_unverifiable.jpg",
    "rangers_guile_m15_193.jpg",
    "slave_of_bolas_e01_86.jpg",
    "yavimaya_elder_c18_166.jpg",
]
UNSTAMPED = ["unstamped_xln_84.jpg"]


def _scan(filename: str) -> Image.Image:
    with Image.open(FIXTURES / filename) as source:
        return source.convert("RGB")


def test_the_two_populations_do_not_touch():
    """The margin is what makes a card's printing safe to swap without review."""
    stamped = [stamp_score(_scan(f)) for f in STAMPED]
    unstamped = [stamp_score(_scan(f)) for f in UNSTAMPED]
    assert min(stamped) > _MATCH_THRESHOLD > max(unstamped)
