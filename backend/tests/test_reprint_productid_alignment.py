"""Guard against the bundle number-collision productId leak.

Trick-or-Trade-style sets are number-keyed, so two distinct cards can normalize
to the same number (Mimikyu 037/091 vs Lampent 037/167 -> "37"). An older seeding
pass cross-assigned the wrong TCGPlayer product to such a row — the name/number
stayed correct but image/url/prices (and phash) came from the other card. The
validator must flag a row whose stored productId disagrees with the unambiguous
(name, number) -> productId truth, and leave correct rows alone.
"""

from __future__ import annotations

from scripts.fix_reprint_image_url_collisions import find_productid_misalignments


def _product(pid: int, number: str, name: str, slug: str) -> dict:
    return {
        "productId": pid,
        "name": name,
        "url": f"https://www.tcgplayer.com/product/{pid}/pokemon-trick-or-trade-booster-bundle-2024-{slug}",
        "imageUrl": f"https://tcgplayer-cdn.tcgplayer.com/product/{pid}_200w.jpg",
        "extendedData": [{"name": "Number", "value": number}],
    }


# The real 037 collision in group 23561, plus a clean neighbour.
PRODUCTS = [
    _product(569227, "037/091", "Mimikyu - 037/091 (Cosmos Holo)", "mimikyu-037-091-cosmos-holo"),
    _product(570564, "037/167", "Lampent", "lampent"),
    _product(569226, "036/167", "Litwick", "litwick"),
]


def _row(card_id: str, name: str, number: str, pid: int) -> dict:
    return {
        "id": card_id,
        "name": name,
        "number": number,
        "tcgplayer_url": f"https://www.tcgplayer.com/product/{pid}/whatever",
    }


def test_flags_row_pointing_at_wrong_collision_product():
    # ttbb24-37 is Mimikyu but its URL points at the Lampent product (570564).
    rows = [_row("ttbb24-37", "Mimikyu - 037/091", "37", 570564)]
    bad = find_productid_misalignments(rows, PRODUCTS)
    assert len(bad) == 1
    assert bad[0]["id"] == "ttbb24-37"
    assert bad[0]["stored_pid"] == "570564"
    assert bad[0]["correct_pid"] == "569227"


def test_correct_rows_are_not_flagged():
    rows = [
        _row("ttbb24-37", "Mimikyu - 037/091", "37", 569227),  # correct Mimikyu pid
        _row("ttbb24-36", "Litwick", "36", 569226),  # correct Litwick pid
    ]
    assert find_productid_misalignments(rows, PRODUCTS) == []


def test_unmatched_name_is_left_untouched():
    # A row whose (name, number) has no truth-map entry must never be flagged,
    # even with a bogus stored productId.
    rows = [_row("ttbb24-99", "Snorlax", "99", 111111)]
    assert find_productid_misalignments(rows, PRODUCTS) == []
