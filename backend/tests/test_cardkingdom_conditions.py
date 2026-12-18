"""Card Kingdom's published buylist condition schedule."""

import pytest

from app.services.cardkingdom_conditions import cash_offer, condition_share


def test_reproduces_card_kingdoms_own_worked_examples():
    # "an Amonkhet card that had a base buy price with us of $25, but it was
    # graded down to EX, we would pay $21.25 for the card, or 85%"
    assert cash_offer(25.0, "LP") == 21.25
    # "an Alpha card with a base buy price of $25 ... graded down to EX" -> 80%
    assert cash_offer(25.0, "LP", edition="Alpha") == 20.00


@pytest.mark.parametrize(
    ("price", "expected"),
    [
        (14.99, 0.80),  # under $15
        (15.00, 0.85),  # $15–24.99
        (99.99, 0.85),  # $25–99.99
        (100.00, 0.90),  # $100+
    ],
)
def test_ex_share_steps_at_every_published_band_boundary(price, expected):
    assert condition_share(price, "LP") == expected


@pytest.mark.parametrize(
    ("price", "vg", "g"),
    [(14.99, 0.70, 0.50), (15.00, 0.70, 0.50), (25.00, 0.75, 0.65), (100.00, 0.80, 0.70)],
)
def test_vg_and_good_shares_step_with_the_same_bands(price, vg, g):
    assert condition_share(price, "MP") == vg
    assert condition_share(price, "HP") == g


def test_foils_use_their_own_row_and_ignore_the_price_bands():
    for price in (5.0, 50.0, 500.0):
        assert condition_share(price, "LP", foil=True) == 0.75
        assert condition_share(price, "MP", foil=True) == 0.50
        assert condition_share(price, "HP", foil=True) == 0.30


def test_abu_printings_use_their_own_row():
    for edition in ("Alpha", "beta", "UNLIMITED"):
        assert condition_share(50.0, "LP", edition=edition) == 0.80
        assert condition_share(50.0, "MP", edition=edition) == 0.60
        assert condition_share(50.0, "HP", edition=edition) == 0.40


def test_a_foil_alpha_is_priced_as_a_foil():
    # Foils are the harsher row, and Card Kingdom lists it last; a card that is
    # both must not be quoted at the gentler ABU share.
    assert condition_share(50.0, "MP", foil=True, edition="Alpha") == 0.50


def test_damaged_cards_get_no_offer_at_all():
    assert condition_share(25.0, "DMG") is None
    assert cash_offer(25.0, "DMG") is None


def test_an_unknown_condition_is_not_treated_as_wear():
    assert condition_share(25.0, "") == 1.0
    assert condition_share(25.0, "Graded") == 1.0
