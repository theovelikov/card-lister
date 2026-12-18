"""Tests for the aspect audit forward auto-fix (title -> card matching).

Regression coverage for the "No auto-fix available" bug: when a listing's title
carries the set name and finish words between the Pokémon name and its number
(e.g. "Psyduck Sun & Moon Reverse Holo 28/149"), the naive name-equals lookup
extracted "Psyduck Sun & Moon Reverse Holo" as the card name and never matched a
DB row, so no correction was ever suggested. The forward matcher must trust the
title, tolerate that noise, and ignore the (wrong) item specifics entirely.
"""

import sqlite3

from app.services.aspect_audit import (
    _db_identity_verdict,
    _finish_matches,
    _match_card_id_from_title,
    _match_explicit_title_identity,
    _set_matches,
    _targeted_identity_fix,
    _title_supports_card,
)
from app.services.card_matching import _build_ptcgo_lookup, _build_set_name_list


class _FakeCard:
    """Minimal stand-in for the Card fields _title_supports_card reads."""

    def __init__(self, display_name, name=None, name_en=None):
        self.display_name = display_name
        self.name = name if name is not None else display_name
        self.name_en = name_en if name_en is not None else display_name


def _insert_card(conn, *, id, number, set_id, set_name, name, language="en", ptcgo=None):
    conn.execute(
        "INSERT INTO cards (id, name, number, set_id, set_name, language, set_ptcgo_code) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (id, name, number, set_id, set_name, language, ptcgo),
    )


def _match(conn: sqlite3.Connection, title: str) -> str | None:
    set_names = _build_set_name_list(conn)
    ptcgo = _build_ptcgo_lookup(conn)
    return _match_card_id_from_title(title, set_names, ptcgo, conn)


class TestForwardMatchFromTitle:
    def test_set_and_finish_words_between_name_and_number(self, mem_db):
        # The exact failing card: the set name + "Reverse Holo" sit between
        # "Psyduck" and "28/149", which used to defeat the name-equals lookup.
        _insert_card(mem_db, id="sm1-28", number="28", set_id="sm1", set_name="Sun & Moon", name="Psyduck")
        # Decoy that the *wrong* aspects (Card Name=Growlithe, Set=Base) point at —
        # the matcher must NOT pick it, because it only reads the title.
        _insert_card(mem_db, id="base1-28", number="28", set_id="base1", set_name="Base", name="Growlithe")
        mem_db.commit()

        assert _match(mem_db, "Psyduck Sun & Moon Reverse Holo 28/149 LP TCG") == "sm1-28"

    def test_clean_structured_title_still_matches(self, mem_db):
        _insert_card(mem_db, id="base1-58", number="58", set_id="base1", set_name="Base", name="Pikachu")
        mem_db.commit()

        assert _match(mem_db, "Pikachu Base 58/102 Holo") == "base1-58"

    def test_no_match_returns_none(self, mem_db):
        _insert_card(mem_db, id="sm1-28", number="28", set_id="sm1", set_name="Sun & Moon", name="Psyduck")
        mem_db.commit()

        # Number/set point at a card that doesn't exist in the DB.
        assert _match(mem_db, "Mewtwo Lost Origin 150/196 Holo") is None

    def test_explicit_number_selects_same_name_sibling(self, mem_db):
        _insert_card(mem_db, id="sv2-57", number="57", set_id="sv2", set_name="Paldea Evolved", name="Frigibax")
        _insert_card(mem_db, id="sv2-58", number="58", set_id="sv2", set_name="Paldea Evolved", name="Frigibax")
        mem_db.commit()

        row = _match_explicit_title_identity("Frigibax", "58", "Paldea Evolved", True, mem_db)

        assert row is not None
        assert row["id"] == "sv2-58"


class TestTargetedIdentityFix:
    def test_wrong_number_gets_meaningful_fix_without_catalog_match(self):
        current = {"Card Name": "Frigibax", "Card Number": "57", "Set": "Paldea Evolved"}
        fixed = _targeted_identity_fix("number", current, "Frigibax", "58/193")
        assert fixed == {**current, "Card Number": "58"}

    def test_numeric_donor_name_is_replaced_from_title(self):
        current = {"Card Name": "#10", "Card Number": "10", "Set": "Promos"}
        fixed = _targeted_identity_fix("name", current, "Fire Energy", None)
        assert fixed == {**current, "Card Name": "Fire Energy"}

    def test_does_not_return_noop(self):
        current = {"Card Name": "Pikachu", "Card Number": "25"}
        assert _targeted_identity_fix("number", current, "Pikachu", "25/102") is None


class TestForwardNameGuard:
    """The forward fix suggests the matched card's Card Name, so a number+set
    match that lands on a *different* Pokémon than the title names must be
    rejected — otherwise we'd confidently overwrite the name with the wrong one."""

    def test_rejects_card_the_title_does_not_name(self):
        # "Latios 13/30 XY Trainer Kit" resolves #13 -> Tangela; title says Latios.
        tangela = _FakeCard("Tangela")
        assert (
            _title_supports_card("Latios", "Pokemon Latios 13/30 XY Trainer Kit Latios Normal LP TCG", tangela) is False
        )

    def test_rejects_wrong_vmax(self):
        pikachu_vmax = _FakeCard("Pikachu VMAX")
        assert (
            _title_supports_card(
                "Ice Rider Calyrex VMAX", "Ice Rider Calyrex VMAX - 046/198 VMAX Climax (NM) [JPN]", pikachu_vmax
            )
            is False
        )

    def test_rejects_same_name_wrong_number(self):
        card = _FakeCard("Frigibax")
        card.number = "57"
        assert not _title_supports_card("Frigibax", "Frigibax - Paldea Evolved 58/193", card, "58")

    def test_accepts_when_title_omits_ex_suffix(self):
        # Title says "Hydreigon", DB card is "Hydreigon ex" — same card, keep it.
        hydreigon_ex = _FakeCard("Hydreigon ex")
        assert _title_supports_card("Hydreigon", "Pokemon Hydreigon 169/086 SIR White Flare - PSA 9", hydreigon_ex)

    def test_accepts_despite_punctuation_differences(self):
        # "Pikachu & Zekrom GX" in title vs "Pikachu & Zekrom-GX" in DB.
        card = _FakeCard("Pikachu & Zekrom-GX")
        assert _title_supports_card("Pikachu & Zekrom GX", "Pikachu & Zekrom GX 041/173 Sm12a Tag Team", card)


class TestSetMatches:
    def test_contaminated_donor_aspects_flagged(self):
        """Trick-or-Trade listing carrying donor Lost Origin aspects."""
        assert (
            _set_matches("Pokemon Trevenant Trick or Trade BOOster 2023 Holo (NM)", "Trevenant", "Lost Origin") is False
        )

    def test_single_stray_token_does_not_flag(self):
        assert _set_matches("Pikachu Title 1", "Pikachu", "Base Set") is True

    def test_empty_aspect_set_passes(self):
        assert _set_matches("Pikachu - Prismatic Evolutions (NM) Holo", "Pikachu", "") is True

    def test_promo_plural_alias_matches(self):
        assert (
            _set_matches("Oshawott SWSH222 Sword & Shield Promo Pokemon Holo", "Oshawott", "SWSH Black Star Promos")
            is True
        )


class TestFinishMatches:
    def test_explicit_disagreement_flagged(self):
        assert _finish_matches("Noctowl - Prismatic Evolutions (NM) Reverse Holo 78/131", "Poke Ball Holo") is False

    def test_silent_title_passes(self):
        assert _finish_matches("Pikachu 025/100 Prismatic Evolutions (NM)", "Reverse Holo") is True

    def test_empty_aspect_passes(self):
        assert _finish_matches("Pikachu 025/100 (NM) Reverse Holo", "") is True

    def test_same_finish_spelling_variants_pass(self):
        assert _finish_matches("Pikachu 025/100 (NM) Pokeball Holo", "Poke Ball Holo") is True

    def test_bare_stamp_compatible_with_fuller_variant(self):
        assert _finish_matches("Pikachu 025/100 Pokeball Colorless", "Poke Ball Reverse Holo") is True

    def test_bare_stamp_vs_plain_reverse_flagged(self):
        assert _finish_matches("Pikachu 025/100 Pokeball Colorless", "Reverse Holo") is False


class TestDbIdentityVerdict:
    _ENTRY = {"card_name": "Trevenant", "set_name": "Trick or Trade", "card_number": "17"}

    def test_db_agrees_with_title_aspects_wrong(self):
        verdict = _db_identity_verdict(
            self._ENTRY,
            "Pokemon Trevenant Trick or Trade BOOster 2023 Holo (NM)",
            "Trevenant",
            None,
            "Trevenant",
            "017/196",
            "Lost Origin",
        )
        assert verdict == "title"

    def test_db_agrees_with_aspects_title_wrong(self):
        entry = {"card_name": "Pikachu", "set_name": "Prismatic Evolutions", "card_number": "056"}
        verdict = _db_identity_verdict(
            entry,
            "Raichu - Prismatic Evolutions (NM) Holo 057/094",
            "Raichu",
            "057/094",
            "Pikachu",
            "056/094",
            "Prismatic Evolutions",
        )
        assert verdict == "aspects"

    def test_blank_identity_returns_none(self):
        entry = {"card_name": "", "set_name": "", "card_number": ""}
        assert _db_identity_verdict(entry, "t", "n", None, "a", "1", "s") is None

    def test_both_sides_agree_returns_none(self):
        entry = {"card_name": "Pikachu", "set_name": "Prismatic Evolutions", "card_number": "056"}
        verdict = _db_identity_verdict(
            entry,
            "Pikachu - Prismatic Evolutions (NM) Holo 056/094",
            "Pikachu",
            "056/094",
            "Pikachu",
            "056/094",
            "Prismatic Evolutions",
        )
        assert verdict is None


class TestAuditFalsePositiveClasses:
    """Regression coverage for noise classes found on the live listing set."""

    def test_pokemon_card_151_set_not_flagged(self):
        # Aspect keeps "Pokémon"/"Card"/"151", title tokenizer used to drop them
        # asymmetrically → same set read as disjoint.
        assert (
            _set_matches(
                "Leftovers - Pokemon Card 151 (NM) Poke Ball Holo 160/210 [JPN]", "Leftovers", "Pokémon Card 151"
            )
            is True
        )

    def test_ball_trainer_card_name_not_a_finish(self):
        assert _finish_matches("Great Ball - Delta Species (MP) 90/113 Item Nakaoka", "Normal", "Great Ball") is True
        assert (
            _finish_matches("Pokemon Heavy Ball 140/162 BREAKthrough Uncommon Normal LP TCG", "Normal", "Heavy Ball")
            is True
        )

    def test_reverse_valley_name_not_a_finish(self):
        assert (
            _finish_matches(
                "Pokemon Reverse Valley 110/122 BREAKpoint Uncommon Normal LP TCG", "Normal", "Reverse Valley"
            )
            is True
        )

    def test_rare_holo_rarity_phrase_not_a_finish(self):
        assert (
            _finish_matches(
                "Pokemon Rapid Strike Urshifu VMAX 88/163 Battle Styles Rare Holo VMAX Fighting",
                "Normal",
                "Rapid Strike Urshifu VMAX",
            )
            is True
        )

    def test_doubled_holo_after_rarity_still_explicit(self):
        # "Rare Holo Holo" = rarity + real finish; the second Holo must survive.
        assert (
            _finish_matches("Pokemon Barbaracle 107/196 Lost Origin Rare Holo Holo NM TCG", "Normal", "Barbaracle")
            is False
        )

    def test_stamp_sharing_words_with_card_name_not_flagged(self):
        # The card name overlaps its own stamp's words — raw reading must save it.
        assert (
            _finish_matches(
                "Team Rocket's Mimikyu - Ascended Heroes (NM) Team Rocket Reverse Holo Psychic",
                "Team Rocket Reverse Holo",
                "Team Rocket's Mimikyu",
            )
            is True
        )


class TestLanguageMismatch:
    """run_aspect_audit flags listings whose Language aspect contradicts the
    inventory DB's language column (build_aspects used to hardcode English)."""

    def _run(self, monkeypatch, mem_db, items, identity):
        from app.services import aspect_audit as aa

        monkeypatch.setattr(aa, "load_cache", lambda: {"items": items})
        monkeypatch.setattr(aa, "sellable_items", lambda cached: cached["items"])
        monkeypatch.setattr(aa, "_build_inventory_lookup", dict)
        monkeypatch.setattr(aa, "identity_by_listing", lambda: identity)
        monkeypatch.setattr(aa, "build_existing_titles_from_cache", dict)
        monkeypatch.setattr(aa, "get_connection", lambda: mem_db)
        monkeypatch.setattr(aa, "_save_cache", lambda result: None)
        return aa.run_aspect_audit()

    @staticmethod
    def _item(language="English"):
        return {
            "item_id": "206000000001",
            "title": "Snover - Dark Phantasma (NM) Mirror Holo 9/99 [JPN]",
            "aspects": {
                "Card Name": "Snover",
                "Card Number": "9",
                "Set": "Dark Phantasma",
                "Finish": "Mirror Holo",
                "Language": language,
                "Rarity": "Common",
            },
        }

    @staticmethod
    def _identity(language="ja"):
        return {
            "206000000001": {
                "card_name": "Snover",
                "set_name": "Dark Phantasma",
                "card_number": "9",
                "language": language,
                "conditions": set(),
                "finishes": set(),
            }
        }

    def test_flags_wrong_language(self, monkeypatch, mem_db):
        result = self._run(monkeypatch, mem_db, [self._item("English")], self._identity("ja"))
        assert result["total_mismatched"] == 1
        flagged = result["items"][0]
        assert flagged["mismatch_type"] == "language"
        assert flagged["suggested_aspects"]["Language"] == "Japanese"
        # Full-container push: every other specific is preserved verbatim.
        assert flagged["suggested_aspects"]["Rarity"] == "Common"
        assert flagged["suggested_aspects"]["Finish"] == "Mirror Holo"

    def test_explicit_jpn_title_overrides_stale_english_inventory(self, monkeypatch, mem_db):
        result = self._run(monkeypatch, mem_db, [self._item("Japanese")], self._identity("en"))
        assert result["total_mismatched"] == 0

    def test_explicit_title_language_works_without_inventory_row(self, monkeypatch, mem_db):
        result = self._run(monkeypatch, mem_db, [self._item("English")], {})
        assert result["total_mismatched"] == 1
        assert result["items"][0]["suggested_aspects"]["Language"] == "Japanese"

    def test_no_title_marker_or_inventory_language_does_not_guess(self, monkeypatch, mem_db):
        item = self._item("English")
        item["title"] = item["title"].replace(" [JPN]", "")
        result = self._run(monkeypatch, mem_db, [item], {})
        assert result["total_mismatched"] == 0

    def test_chinese_language(self, monkeypatch, mem_db):
        item = self._item("English")
        item["title"] = "Snover - Dark Phantasma (NM) Mirror Holo 9/99 [CHN]"
        result = self._run(monkeypatch, mem_db, [item], self._identity("ch"))
        assert result["total_mismatched"] == 1
        assert result["items"][0]["suggested_aspects"]["Language"] == "Chinese"
