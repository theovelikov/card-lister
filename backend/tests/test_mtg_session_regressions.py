"""End-to-end MTG regressions from the Aug 3, 2026 watcher session (139 cards).

Every scan here was identified as the wrong card or the wrong printing before the
collector-line OCR was hardened. Reading that line is what separates identical
artworks, so each case pins one way it used to fail:

  * the number OCR'd with letters glued to it, whose digit core named a real but
    different card in the same set ('wit7' -> Amonkhet #7);
  * the same failure landing inside the phash confirm band, so it was reported at
    85% instead of being flagged;
  * leading digits dropped entirely (166 -> 7);
  * the set code mangled by glyph confusion ('EO1' for E01, 'MIS' for M15);
  * the set code clipped, losing its leading glyph outright ('OW' for VOW);
  * a pre-M15 frame, which prints no set code at all, so the printing has to come
    from the number/total pair in the copyright line.

Every scan in this box is a The List printing — each carries the planeswalker
stamp in its bottom-left corner — so the expected id is ``plst`` throughout. The
collector line these cards print is the reprinted set's, which is why the
expectations read as ``mtg-plst-AKH-117-en`` for a card whose face says
'117/269 AKH'. One unstamped scan from the same box is kept as the counterpart.
"""

from pathlib import Path

import pytest
from PIL import Image

FIXTURES = Path(__file__).parent / "fixtures" / "scans" / "mtg"

CASES = [
    ("ahn_crop_crasher_akh_117.jpg", "mtg-plst-AKH-117-en"),
    ("charging_rhino_bbd_192.jpg", "mtg-plst-BBD-192-en"),
    ("yavimaya_elder_c18_166.jpg", "mtg-plst-C18-166-en"),
    ("slave_of_bolas_e01_86.jpg", "mtg-plst-E01-86-en"),
    ("rangers_guile_m15_193.jpg", "mtg-plst-M15-193-en"),
    ("cackling_imp_ddc_41.jpg", "mtg-plst-DDC-41-en"),
    ("unstamped_xln_84.jpg", "mtg-xln-84-en"),
    # From the Aug 4, 2026 MTG1-2 box: smeared rules text above the info line
    # read as '...ALLUEC VISES', which was taken as set VIS / language ES and
    # matched the Spanish Visions #57 — a printing with no image to check it
    # against and no price — while four clean reads of 'TSR • EN' were ignored.
    # Kept lossless: JPEG smooths the smear away and the case stops reproducing.
    ("cloudseeder_tsr_57.png", "mtg-tsr-57-en"),
    # Same box. A split card's text runs sideways whichever way up it is, so the
    # ingest orientation pass — which votes on upright-vs-flipped word confidence
    # — has nothing to read and left this one a quarter turn out. The info line
    # crop then looked at artwork and the phash matched noise, landing on a Neon
    # Dynasty *art series* print at 34%. One rotation away it matches at ~99%.
    ("rough_tumble_tsr_186_rotated.png", "mtg-tsr-186-en"),
    # Scanner moiré banded the whole face. The correct card still surfaced at
    # 30%, but '279/289' read as '79/289' and a two-glyph noise token resolved
    # to Planechase Anthology, which promoted a *0.0%* candidate over it — the
    # rerank only checked the raw phash gap, never the score it then reported.
    ("fungal_reaches_tsr_279_moire.png", "mtg-tsr-279-en"),
    # From the Aug 17, 2026 MTG1-17 box. The info block is cropped from the card's
    # left edge, and extraction trims that edge tight enough that '2' and 'V' sat
    # flush against the boundary of the image handed to Tesseract, which drops
    # such a glyph silently — off both printed lines at once, since they share
    # the margin. 'VOW' arrived as 'OW', which resolves to no set and so switched
    # off every OCR rescue below it, leaving a moire'd foil to artwork alone: a
    # Secret Lair card at 28%.
    ("toxic_scorpion_vow_224_clipped.png", "mtg-vow-224-en"),
    # Same box, and the first case where the collector line read perfectly and was
    # thrown away anyway. Foil moire left the whole pool in the noise (14-18), and
    # Crimson Vow's own row sat at 26 while Double Feature's copy of the identical
    # artwork sat at 16 — so the guard refuted 'VOW 143/277' over a disagreement
    # between two reference photographs of one painting, and shipped a Ticket
    # Tortoise at 34%.
    ("ballista_watcher_vow_143_moire.png", "mtg-vow-143-en"),
    # Same box, same moire, opposite failure: nothing was wrong with the ranking
    # at all. Tezzeret's Touch led its pool upright, but every orientation of an
    # unmatchable scan scores about the same, and 270° came in 2.3 better on
    # noise — enough to turn the card sideways, take the info line with it, and
    # land on a Portal Three Kingdoms card at 37%.
    ("tezzerets_touch_aer_138_moire.png", "mtg-aer-138-en"),
    # From the Aug 20, 2026 MTG2 boxes. A 2012 frame prints no set code, and
    # every later reprint of its artwork renders from the same digital file — so
    # the reprints sit at distance 2 of each other and this scan of the original
    # never entered the candidate list at all. Its copyright line read cleanly as
    # '245/274'; five sets print /274, and searching them puts Return to Ravnica
    # at 6 against the next candidate's 18. It came back as Foundations #264.
    ("rogues_passage_rtr_245.png", "mtg-rtr-245-en"),
    # The second copy out of the same box, and why the total cannot be gated on
    # the set code failing to read: above the copyright line of a pre-M15 card
    # there is nothing but artwork, and smeared artwork read as letters resolves
    # to some set almost every time. This one adopted 'OOEEOWNL' as Sixth
    # Edition, whose cards print /350.
    ("rogues_passage_rtr_245_noise_code.png", "mtg-rtr-245-en"),
    # Same boxes, opposite era: Wilds of Eldraine prints no total, only 'C 0153'.
    # With no slash to anchor on, the pair reader assembled 0/1 out of a stray
    # '112' and the '1' of a neighbouring line, leaving the artwork to choose
    # between the booster printing and the promo pack one — identical pictures at
    # 35% and 33%, and it took the promo.
    ("torch_the_tower_woe_153.png", "mtg-woe-153-en"),
    # From the Aug 20, 2026 MTG2-2/MTG2-3 boxes: four pre-M15 frames whose
    # copyright line is the only thing naming the printing, each failing a
    # different way.
    #
    # A Dominaria Remastered retro-frame basic, numbered past its set's printed
    # total so the line reads '2023 Wizards of the Coast 409' with no
    # denominator. Its artwork is John Avon's 1996 Mirage Mountain, rendered
    # from the same file, so the phash cannot separate them and it came back as
    # Mirage #346.
    ("mountain_dmr_409.png", "mtg-dmr-409-en"),
    # A white-bordered Sixth Edition common. The digits-only read of its line
    # turns 'Wizards of the Coast, Inc.' into digits that glue onto the number,
    # and the '350' degrades to 920/390/320 — so no two reads ever agreed and
    # the line was dropped, leaving the artwork to pick Tempest's copy.
    ("shatter_6ed_204.png", "mtg-6ed-204-en"),
    # A Conspiracy common whose '147' reads as 'IA2' against the red frame
    # texture. The '/210' and the 2014 date survive, and only Conspiracy prints
    # /210 in 2014 — but a pair assembled as '2/210' looked like a denominator
    # already read, so the located-line reader never ran. It came back as the
    # 2025 Tarkir Commander reprint at 92%.
    ("mana_geyser_cns_147.png", "mtg-cns-147-en"),
    # The second copy of that card, out of MTG2-8, and the same line failing one
    # step earlier. A hat kernel half the crop's height spans several glyphs, so
    # the red marble's grain survives the filter and Otsu splits '147/210' along
    # it — every read came back as '14 2/2 10' or '142/210' and none of them
    # agreed on a pair, so the line was dropped. The artwork then had a coincidence
    # to work with: the '247' the info-block crop made of those digits is a real
    # Strixhaven Commander collector number, and that reprint of the same painting
    # was sitting in the pool. It came back as Secrets of Strixhaven at 68%.
    ("mana_geyser_cns_147_grain.png", "mtg-cns-147-en"),
    # A Worldwake land printing '1993-2010 ... LLC 138/145'. Same shape as the
    # Conspiracy case; it came back as Commander 2018.
    ("khalni_garden_wwk_138.png", "mtg-wwk-138-en"),
    # Found by sweeping the same two boxes for anything the four above moved.
    # Gatecrash's line is legible — '2013 Wizards of the Coast 89/249' — and was
    # simply never read, so the artwork picked Battlebond's 2018 reprint of the
    # same David Rapoza painting and reported it at 85%.
    ("ember_beast_gtc_89.png", "mtg-gtc-89-en"),
    # From the Aug 21, 2026 MTG3-6 box. A foil whose line reads perfectly —
    # 'TSR • EN' over '071/289 C' — but whose foiling flattens every phash in
    # the pool: the card the line names sat at 22 while an unrelated Mirrodin
    # Besieged card won the field of noise at 10. The contradiction test is
    # relative, so noise refuted a clean read and it came back as Blightsteel
    # Colossus. Whether it did depended on which copy of the scan was read.
    ("infiltrator_il_kor_tsr_71_foil.png", "mtg-tsr-71-en"),
    # A split card, from MTG2-18. Each half of one is card-shaped in its own
    # right, so the extractor returned the Statue half alone and every hash
    # after it described half a picture: 32 against noise, which came back as
    # Aftermath Analyst, while the whole scan sat at 2 from the real printing.
    ("status_statue_grn_230_split.png", "mtg-grn-230-en"),
]


@pytest.mark.slow
@pytest.mark.parametrize("filename,expected_id", CASES, ids=[case[0] for case in CASES])
def test_mtg_misidentification_regressions(identifier, filename: str, expected_id: str):
    with Image.open(FIXTURES / filename) as source:
        response = identifier.identify(source.convert("RGB"), game="mtg", language="en", max_results=5)

    assert response.top_match.card.id == expected_id, (
        f"expected {expected_id}, got {response.top_match.card.id} "
        f"via {response.top_match.method} ({response.top_match.confidence:.1f}%)"
    )


@pytest.mark.slow
def test_stamp_picks_the_printing_ocr_cannot(identifier):
    """Mogg Fanatic's copyright line is dark-on-red and does not survive OCR.

    Its artwork is reused across a dozen printings that price very differently,
    and the collector line that would separate them is unreadable. What is left
    is the stamp: it rules out every printing The List never carried, which here
    leaves one — the Duel Decks copy — and demotes the Eternal Masters card the
    artwork phash liked best. Nothing corroborates the choice beyond the stamp,
    so it still goes to review with the siblings attached.
    """
    with Image.open(FIXTURES / "mogg_fanatic_unverifiable.jpg") as source:
        response = identifier.identify(source.convert("RGB"), game="mtg", language="en", max_results=5)

    assert response.top_match.card.id == "mtg-plst-DD1-44-en"
    assert response.needs_review, "an uncorroborated printing must not be reported as settled"
    # The unstamped twin stays one click away, in case the stamp read was wrong.
    assert "mtg-dd1-44-en" in [alt.card.id for alt in (response.alternatives or [])]


@pytest.mark.slow
def test_corroborated_printing_is_not_flagged(identifier):
    """The counterpart: number 67 plus Iconic Masters' 249-card total settles it.

    Same shape of scan as Mogg Fanatic — no set code — but here the copyright
    line reads, and a List card prints the reprinted set's line, so the pair
    corroborates the printing and review is not needed.
    """
    with Image.open(FIXTURES / "mnemonic_wall_ima_67.jpg") as source:
        response = identifier.identify(source.convert("RGB"), game="mtg", language="en", max_results=5)

    assert response.top_match.card.id == "mtg-plst-IMA-67-en"
    assert not response.needs_review


@pytest.mark.slow
def test_a_glyph_on_the_image_edge_is_still_read():
    """The info line's first glyph used to be lost to the crop boundary itself.

    Card extraction trims the left border tight, and the info block is cropped
    from x=0, so on these two scans '2' and 'V' ended up flush against the edge
    of the image handed to Tesseract, which drops such a glyph silently. Both
    printed lines share that margin, so both lost their first character at once
    — and a set code reading 'OW' resolves to no set, which switches off every
    OCR rescue downstream. Padding the binarisations restores the real read, so
    these identify off the collector line rather than off moire'd artwork.
    """
    from app.services.identification.mtg_identify import _adopt_resolvable_set_code
    from app.services.identification.mtg_ocr import extract_info_line
    from app.services.preprocessing import extract_card_from_scan

    for filename, number in (
        ("toxic_scorpion_vow_224_clipped.png", "224"),
        ("unhallowed_phalanx_vow_135_clipped.png", "135"),
    ):
        with Image.open(FIXTURES / filename) as source:
            image = source.convert("RGB")
        info = extract_info_line(extract_card_from_scan(image))

        assert info is not None, filename
        assert number in (info.get("number_candidates") or []), f"{filename}: {info.get('number_candidates')}"
        assert info.get("total") == "277", filename
        assert "vow" in _adopt_resolvable_set_code(info), f"{filename}: {info.get('set_code')!r}"


@pytest.mark.slow
@pytest.mark.parametrize("degrees", [90, 180, 270])
def test_split_card_identifies_from_any_orientation(identifier, degrees: int):
    """A split card reads sideways, so it lands in the scanner every which way.

    Its two halves each look like a card to the extractor, so the crop is no
    help in any orientation — only the whole scan matches, and the retry has to
    be willing to look at it.
    """
    with Image.open(FIXTURES / "status_statue_grn_230_split.png") as source:
        image = source.convert("RGB").rotate(degrees, expand=True)
    response = identifier.identify(image, game="mtg", language="en", max_results=5)

    assert response.top_match.card.id == "mtg-grn-230-en", (
        f"got {response.top_match.card.id} via {response.top_match.method} ({response.top_match.confidence:.1f}%)"
    )
