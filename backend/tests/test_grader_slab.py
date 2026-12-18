"""Slab rectification on real eBay photos: the crop must be the card, not the slab's inner well."""

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.services.grader.rectify import LOW_SLAB_CONFIDENCE, rectify

DATA = Path(__file__).parent / "data" / "slabs"
CARDS: dict[str, list[list[float]]] = json.loads((DATA / "corners.json").read_text())["cards"]

pytestmark = pytest.mark.skipif(
    not (DATA / "psa_front_scan.jpg").exists(), reason="slab photos are third-party listing images kept out of the public repo"
)


@pytest.mark.parametrize("name", sorted(CARDS))
def test_rectify_finds_the_card_in_the_slab(name):
    image = Image.open(DATA / name).convert("RGB")
    rect = rectify(image, slab_hint=True)
    w, h = image.size
    truth = np.array(CARDS[name]) * [w, h]
    worst = float(np.linalg.norm(rect.quad - truth, axis=1).max())
    assert worst <= 0.02 * w, f"corner off by {worst:.1f}px ({worst / w:.1%} of width)"
    assert "card_not_located_in_slab" not in rect.flags and rect.confidence == 1.0


def test_no_confident_crop_without_a_card():
    rect = rectify(Image.open(DATA / "seller_card_not_a_slab.jpg").convert("RGB"), slab_hint=True)
    assert "card_not_located_in_slab" in rect.flags and rect.confidence <= LOW_SLAB_CONFIDENCE


def test_pick_front_back_prefers_the_sharpest_photo_of_each_side():
    from app.services.grader.ebay_source import pick_front_back

    front = Image.open(DATA / "psa_front_scan.jpg").convert("RGB")
    small_front = front.resize((front.width // 2, front.height // 2))
    back = Image.open(DATA / "psa_back_scan.jpg").convert("RGB")
    seller_card = Image.open(DATA / "seller_card_not_a_slab.jpg").convert("RGB")
    picked_front, picked_back = pick_front_back([small_front, seller_card, back, front])
    assert picked_front is front and picked_back is back


def test_pick_front_back_keeps_listing_order_without_a_clean_crop():
    from app.services.grader.ebay_source import pick_front_back

    seller_card = Image.open(DATA / "seller_card_not_a_slab.jpg").convert("RGB")
    back = Image.open(DATA / "psa_back_scan.jpg").convert("RGB")
    blurry = seller_card.resize((300, 300))
    assert pick_front_back([blurry, seller_card, back])[0] is blurry
