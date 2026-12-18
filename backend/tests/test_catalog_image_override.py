"""The "Catalog images" publish override swaps a card's own scans for stock art.

Ticking the box next to Publish lists the matched card's catalog image plus a
generic card back instead of the seller's photos. A card whose match carries no
catalog image has to keep publishing from its scans rather than sink the batch.
The same choice can be made one row at a time from the match panel.
"""

from app.models.card import Card, EbayListingItem
from app.services.ebay_inventory import _apply_catalog_images, _with_catalog_images

CATALOG = "https://images.pokemontcg.io/sm4/84_hires.png"


def _make_item(**card_kwargs) -> EbayListingItem:
    card = Card(
        id="sm4-84",
        name="Regigigas",
        number="84",
        set_id="sm4",
        set_name="Crimson Invasion",
        **card_kwargs,
    )
    return EbayListingItem(card=card, front_image_b64="data:image/png;base64,AAAA", back_image_b64="/uploads/b.png")


def test_swaps_scans_for_catalog_art_and_a_stock_back():
    result = _with_catalog_images(_make_item(image_url_large=CATALOG))

    assert result.image_urls == [CATALOG, "/assets/card_back_pokemon.jpg"]
    assert result.front_image_b64 is None
    assert result.back_image_b64 is None


def test_game_without_a_stock_back_gets_catalog_art_only():
    """We ship no MTG back, so those listings show the artwork and nothing else."""
    result = _with_catalog_images(_make_item(game="mtg", image_url_large=CATALOG))

    assert result.image_urls == [CATALOG]


def test_one_flagged_row_swaps_and_leaves_the_rest_on_their_scans():
    flagged = _make_item(image_url_large=CATALOG).model_copy(update={"use_catalog_images": True})
    untouched = _make_item(image_url_large=CATALOG)

    swapped, fallbacks = _apply_catalog_images([flagged, untouched], batch=False)

    assert swapped[0].image_urls == [CATALOG, "/assets/card_back_pokemon.jpg"]
    assert swapped[1] is untouched
    assert fallbacks == 0


def test_batch_flag_still_swaps_every_row():
    items = [_make_item(image_url_large=CATALOG), _make_item(image_url_large=CATALOG)]

    swapped, fallbacks = _apply_catalog_images(items, batch=True)

    assert all(i.front_image_b64 is None for i in swapped)
    assert fallbacks == 0


def test_flagged_row_without_catalog_art_falls_back_and_is_counted():
    flagged = _make_item().model_copy(update={"use_catalog_images": True})

    swapped, fallbacks = _apply_catalog_images([flagged, _make_item()], batch=False)

    assert swapped[0] is flagged  # keeps its scans
    assert fallbacks == 1  # only the row that asked is counted
