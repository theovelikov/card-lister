"""The card-back guard's placement inside CardIdentifier.identify.

Placement is the whole substance of this guard, and it is easy to get subtly
wrong: ``identify`` hands MTG scans off to a different pipeline early, and the
Pokemon path returns from a fast path before OCR whenever phash lands within
distance 4 — which is exactly where a back sits relative to the two catalog rows
whose reference image is a card back. A guard placed anywhere downstream would
look correct and catch nothing.

So these run against a bare, un-initialised identifier: if the guard returns
before touching any engine state, an object with no index and no pools is all it
needs. That is the assertion, expressed as a fixture.
"""

import pytest
from PIL import Image

from app.services.identification import identifier as identifier_module
from app.services.identification.card_back import CARD_BACK_METHOD
from app.services.identification.identifier import CardIdentifier


@pytest.fixture
def engine():
    """An identifier with nothing set up — no index, no thread pools, no DB."""
    return object.__new__(CardIdentifier)


@pytest.fixture
def scan():
    return Image.new("RGB", (600, 820), "white")


@pytest.fixture(autouse=True)
def _every_scan_is_a_back(monkeypatch):
    monkeypatch.setattr(identifier_module, "back_distance", lambda _: 0)


@pytest.mark.parametrize("game", ["pokemon", "mtg"])
def test_a_back_is_refused_for_either_game(engine, scan, game):
    result = engine.identify(scan, game=game)

    assert result.top_match.method == CARD_BACK_METHOD
    assert result.top_match.confidence == 0.0
    assert result.top_match.card.name == "Card Back"
    assert result.top_match.card.game == game
    assert result.needs_review is True
    assert result.alternatives == []


def test_a_front_is_left_alone(engine, scan, monkeypatch):
    """A scan the detector clears must fall through to the normal pipeline."""
    monkeypatch.setattr(identifier_module, "back_distance", lambda _: 999)
    monkeypatch.setattr(
        "app.services.identification.mtg_identify.identify_mtg",
        lambda *a, **k: "delegated",
    )
    assert engine.identify(scan, game="mtg") == "delegated"
