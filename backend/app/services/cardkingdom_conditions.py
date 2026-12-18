"""Card Kingdom's buylist condition schedule.

Card Kingdom publishes one cash price per product -- the Near Mint price -- and
pays a percentage of it for anything graded below NM. The schedule is banded by
that NM price, with two overriding rows: foils are discounted much harder than
non-foils at every price, and the three ABU printings have their own band.

Source: https://www.cardkingdom.com/purchasing/how_to_sell (checked 2026-08-19).
Their worked example: an Amonkhet card with a $25 NM buy price graded EX pays
$21.25 (85%); the same $25 base in Alpha pays $20.00 (80%).
"""

from __future__ import annotations

# Our condition vocabulary -> Card Kingdom's grades. Card Kingdom does not buy
# damaged cards, so DMG has no grade and no offer.
_CONDITION_TO_GRADE: dict[str, str | None] = {
    "NM": "NM",
    "LP": "EX",
    "MP": "VG",
    "HP": "G",
    "DMG": None,
}

# (exclusive upper bound on the NM buy price, {grade: share of that price}).
_PRICE_BANDS: tuple[tuple[float, dict[str, float]], ...] = (
    (15.0, {"EX": 0.80, "VG": 0.70, "G": 0.50}),
    (25.0, {"EX": 0.85, "VG": 0.70, "G": 0.50}),
    (100.0, {"EX": 0.85, "VG": 0.75, "G": 0.65}),
    (float("inf"), {"EX": 0.90, "VG": 0.80, "G": 0.70}),
)

# Both override the price bands outright rather than modifying them.
_FOIL_SHARES = {"EX": 0.75, "VG": 0.50, "G": 0.30}
_ABU_SHARES = {"EX": 0.80, "VG": 0.60, "G": 0.40}

# Card Kingdom's own edition names for the three printings on the ABU row.
ABU_EDITIONS = frozenset({"alpha", "beta", "unlimited"})


def condition_share(nm_buy_price: float, condition: str, *, foil: bool = False, edition: str = "") -> float | None:
    """Fraction of the NM buy price Card Kingdom pays for this grade.

    Returns ``None`` when Card Kingdom won't buy the card at that condition, and
    ``1.0`` for NM (and for any condition we don't recognise, which is the safe
    reading -- an unknown grade is not evidence of wear).
    """
    grade = _CONDITION_TO_GRADE.get((condition or "NM").strip().upper(), "NM")
    if grade is None:
        return None
    if grade == "NM":
        return 1.0

    if foil:
        return _FOIL_SHARES[grade]
    if edition.strip().casefold() in ABU_EDITIONS:
        return _ABU_SHARES[grade]

    for upper_bound, shares in _PRICE_BANDS:
        if nm_buy_price < upper_bound:
            return shares[grade]
    return _PRICE_BANDS[-1][1][grade]


def cash_offer(nm_buy_price: float, condition: str, *, foil: bool = False, edition: str = "") -> float | None:
    """What Card Kingdom pays in cash for one copy, or ``None`` if they won't buy it."""
    share = condition_share(nm_buy_price, condition, foil=foil, edition=edition)
    if share is None:
        return None
    return round(nm_buy_price * share, 2)
