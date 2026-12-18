"""Hash index — owns BK-trees and handles loading, querying, and card lookups.

Extracted from CardIdentifier to make the index testable independently
and separate data concerns from the identification pipeline.
"""

from __future__ import annotations

import logging

from app.db.database import get_connection
from app.models.card import Card

from .bktree import BKTree, _hamming
from .hashing import (
    MAX_SEARCH_DISTANCE,
    StrategyResult,
    compute_combined_distance,
    hex_to_int,
)

logger = logging.getLogger(__name__)

DEFAULT_EXCLUDED_SET_IDS = frozenset(
    {
        "bta",  # Battle Academy
        "ba22",  # Battle Academy 2022
        "ba24",  # Battle Academy 2024
        "mcap",  # Miscellaneous Cards & Products
        "20th",  # Pokemon Card Game Starter Pack
        "BGS",  # Thundurus VS Tornadus Battle Gift Set
        "EBB",  # EX Battle Boost
        "GBR",  # Garchomp Half Deck
        "KLD",  # Keldeo Half Deck
        "MBD",  # MEGA Starter Set Mega Diancie ex
        "MBG",  # MEGA Starter Set Mega Gengar ex
        "MC",  # Starter Decks 100 Battle Collection
        "MDB",  # Master Deck Build Box EX
        "MGg",  # Genesect Half Deck
        "MGm",  # Mewtwo Half Deck
        "MMBp",  # Master Deck Build Box MEGA Power Style
        "MMBs",  # Master Deck Build Box MEGA Speed Style
        "MP1",  # Starter Decks 100 Battle Collection CoroCiao ver.
        "PBG",  # Team Plasma Battle Gift Set
        "SAf",  # Starter Set V Fighting
        "SAg",  # Starter Set V Grass
        "SAl",  # Starter Set V Lightning
        "SAr",  # Starter Set V Fire
        "SAw",  # Starter Set V Water
        "SC2",  # Charizard VMAX Starter Set 2
        "SCd",  # Grimmsnarl VMAX Starter Set
        "SCr",  # Charizard VMAX Starter Set
        "SD",  # V Starter Decks
        "SEF",  # Venusaur VMAX Starter Set
        "SEK",  # Blastoise VMAX Starter Set
        "SI",  # Starter Decks 100
        "SLD",  # Starter Set Darkrai VSTAR
        "SLL",  # Starter Set Lucario VSTAR
        "SM4p",  # GX Battle Boost
        "SMA",  # Starter Set SM
        "SMC",  # Starter Set Tapu Bulu-GX
        "SMD",  # Ash VS Team Rocket Half Decks
        "SME",  # Starter Set Solgaleo-GX & Lunala-GX
        "SMG",  # Ultra Sun & Ultra Moon Deck Battle Box
        "SMH",  # GX Starter Decks
        "SMI",  # Starter Sets Flareon & Jolteon & Vaporeon
        "SMK",  # Brock & Misty Trainer Battle Decks
        "SMM",  # Tag Team GX Starter Sets
        "SMN",  # Tag Team GX Deck Build Box
        "SN",  # Starter Deck 100 CoroCoro ver.
        "SVAL",  # ex Starter Set Fuecoco & Ampharos ex
        "SVAM",  # ex Starter Set Sprigatito & Lucario ex
        "SVAW",  # ex Starter Set Quaxly & Mimikyu ex
        "SVC",  # ex Starter Set Pikachu ex & Pawmot
        "SVD",  # ex Starter Decks
        "SVEL",  # Terastal Starter Set Skeledirge ex
        "SVEM",  # Terastal Starter Set Mewtwo ex
        "SVF",  # Deck Build Box Ruler of the Black Flame
        "SVHK",  # Ancient Koraidon ex Starter Deck & Build Set
        "SVHM",  # Future Miradon ex Starter Deck & Build Set
        "SVI",  # Scarlet & Violet: Battle Academy
        "SVJL",  # Battle Master Deck Charizard ex
        "SVJP",  # Battle Master Deck Chien-Pao ex
        "SVK",  # Deck Build Box Stellar Miracle
        "SVLN",  # Starter Set Stellar Sylveon ex
        "SVLS",  # Starter Set Stellar Ceruledge ex
        "SVM",  # Starter Decks Generations
        "SVN",  # Battle Partners Deck Build Box
        "SVOD",  # ex Starter Set Steven's Beldum & Metagross ex
        "SVOM",  # ex Starter Set Marnie's Morpeko & Grimmsnarl ex
        "SZD",  # Hydreigon Half Deck
        "WAK",  # Everyone's Exciting Battle
        "X30",  # Xerneas Half Deck
        "XYE",  # Emboar-EX VS Togekiss-EX Half Decks
        "XYG",  # Perfect Battle Deck Zygarde-EX
        "XYH",  # Mega Battle Deck Audino-EX
        "Y30",  # Yveltal Half Deck
        "ppsc",  # Prize Pack Series Cards
        "ppp",  # Professor Program Promos
        "ppt",  # Player Placement Trainer Promos
        "kwbp",  # Kids WB Promos
        "ccp",  # Countdown Calendar Promos
        "pwcp",  # Pikachu World Collection Promos
        "ble",  # Blister Exclusives
        "dke",  # Deck Exclusives
        "bwtke",  # BW Trainer Kit: Excadrill
        "bwtkz",  # BW Trainer Kit: Zoroark
        "fpp",  # First Partner Pack
        "fpc26",  # First Partner Collection 2026
        "sample",  # e-Reader Sample Cards
        "smk1",  # SM Trainer Kit: Lycanroc & Alolan Raichu
        "smk2",  # SM Trainer Kit: Alolan Sandslash & Alolan Ninetales
        "tk1a",  # EX Trainer Kit Latias
        "tk1b",  # EX Trainer Kit Latios
        "tk2a",  # EX Trainer Kit 2 Plusle
        "tk2b",  # EX Trainer Kit 2 Minun
        "wcd",  # World Championship Decks
        "mfb",  # My First Battle
        "xytka",  # XY Trainer Kit Latias
        "xytkb",  # XY Trainer Kit Latios
        "xytkbw",  # XY Trainer Kit: Bisharp & Wigglytuff
        "xytkps",  # XY Trainer Kit: Pikachu Libre & Suicune
        "xytksn",  # XY Trainer Kit: Sylveon & Noivern
        "tcgc",  # Trading Card Game Classic
    }
)

# Individual cards inside an excluded set that are still worth indexing, because
# the reason for the exclusion does not apply to them.
#
# Trainer Kits are excluded as reprint decks: 114 of their 118 cards sit within
# phash distance 6 of a card already in the index (many at distance 0), so
# admitting a whole kit lets a twin displace the canonical printing. Measured on
# the collision zone, un-excluding turned a worn xy5-122 Acro Bike into
# "Acro Bike (#20 Latias)" at 96% with no review flag — and the identical-art
# guard could not catch it, because that guard matches on name and the kit rows
# carry a disambiguating suffix in theirs.
#
# The deck leaders are the exception: their artwork appears nowhere else
# (nearest neighbour is 14-16 bits away), so indexing them costs nothing and is
# the only way their scans can ever match. The two Excadrill and two Zoroark
# rows share art within their kit and are separated by the printed number.
#
# Trading Card Game Classic ("tcgc") is excluded for the same reason: 93 of its
# 102 rows are reprints sitting within phash distance 12 of the printing they
# reprint (many at 0-4), and its three decks reuse the same printed numbers, so
# an indexed CLV/CLC/CLB row readily outranks the real card — a Brilliant Stars
# Ultra Ball 150/172 scan landed on "Ultra Ball (CLV) #030/034" at 80%. The nine
# rows below carry art printed nowhere else (nearest same-name card is 18+ bits
# away, nearest card of any name 14+), so they stay indexed to remain scannable.
UNIQUE_ART_CARD_IDS = frozenset(
    {
        "bwtke-17",  # Excadrill 17/30 — BW Trainer Kit: Excadrill
        "bwtke-30",  # Excadrill 30/30 — same art as 17/30, split by collector number
        "bwtkz-17",  # Zoroark 17/30 — BW Trainer Kit: Zoroark
        "bwtkz-30",  # Zoroark 30/30
        "xytka-30",  # Latias 30/30 — XY Trainer Kit
        "xytkb-30",  # Latios 30/30 — XY Trainer Kit
        "tcgc-p527902",  # Chansey 015/034 — Trading Card Game Classic
        "tcgc-p527905",  # Lugia ex 017/034
        "tcgc-p527912",  # Pokemon Nurse 023/034 — new card, no earlier printing
        "tcgc-p527918",  # Sun Seed 027/034 — new card
        "tcgc-p527942",  # Ho-oh ex 007/034
        "tcgc-p527972",  # Scorching Charcoal 026/034 — new card
        "tcgc-p527998",  # Suicune ex 010/034
        "tcgc-p528026",  # Drops in the Ocean 021/034 — new card
        "tcgc-p528184",  # Mr. Mime 013/034
    }
)


# MTG layouts kept out of the index. Art series cards are oversized, borderless
# prints of a normal card's artwork sold as a separate product — so they carry
# no collector line for OCR to arbitrate with, and every one of them sits in the
# noise band of the printing it depicts. A 180°-off Time Spiral Remastered split
# card matched 'Myojin of Cryptic Dreams (Neon Dynasty Art Series)' at 34%
# purely because 4,976 of these crowd that band.
#
# Tokens, planes, schemes, vanguards and emblems stay indexed: they are real
# products a seller scans, and their artwork is their own.
EXCLUDED_MTG_LAYOUTS = frozenset({"art_series"})


def tree_key(game: str, language: str) -> str:
    """Compose the per-(game, language) BK-tree partition key.

    Pokemon keeps the bare language key ('en'/'ja'/'ch') so existing behavior
    and code that reads ``bk_trees['en']`` is byte-identical; other games are
    namespaced ('mtg:en') to keep their trees fully separate.
    """
    lang = language or "en"
    return lang if game == "pokemon" else f"{game}:{lang}"


class HashIndex:
    """Perceptual hash index with BK-tree lookup per (game, language)."""

    def __init__(self) -> None:
        self.bk_trees: dict[str, BKTree] = {}
        self.bk_trees_dhash: dict[str, BKTree] = {}
        self.bk_trees_hue: dict[str, BKTree] = {}
        self.card_hashes: dict[str, dict] = {}
        self.card_set_ids: dict[str, str] = {}
        self.card_variants: dict[str, str | None] = {}
        self.card_languages: dict[str, str] = {}
        self.card_games: dict[str, str] = {}
        self.card_names: dict[str, str] = {}
        # card_names is name_en-preferred for display; card_names_raw keeps the
        # verbatim `name` column so OCR name matching sees exactly what a
        # `SELECT name FROM cards` would return.
        self.card_names_raw: dict[str, str] = {}
        self.card_numbers: dict[str, str] = {}
        self.card_printed_totals: dict[str, str | None] = {}
        self.card_supertypes: dict[str, str | None] = {}
        self.card_release_dates: dict[str, str | None] = {}

    def load_from_db(self, excluded_set_ids: frozenset[str] | None = None) -> None:
        """Load all card hashes from DB and build per-language BK-tree indexes.

        The new indexes are built into local structures and only swapped onto
        ``self`` once fully populated, so a concurrent ``search()`` never observes
        a half-cleared index (which previously caused transient identify() errors
        during a rebuild).
        """
        if excluded_set_ids is None:
            excluded_set_ids = DEFAULT_EXCLUDED_SET_IDS

        columns = (
            "SELECT id, set_id, language, game, name, name_en, number, variant, supertype, "
            "set_release_date, set_printed_total, "
            "phash, phash_r, phash_g, phash_b, "
            "dhash, dhash_r, dhash_g, dhash_b, "
            "hue_phash "
            "FROM cards WHERE phash IS NOT NULL"
        )
        layout_filter, layout_params = "", ()
        if EXCLUDED_MTG_LAYOUTS:
            layouts = ",".join("?" for _ in EXCLUDED_MTG_LAYOUTS)
            # COALESCE, not a bare `layout IN (...)`: for a row with no layout
            # the IN is NULL, `game='mtg' AND NULL` is NULL, and NOT NULL is
            # NULL — so every unlabelled MTG row would silently leave the index.
            layout_filter = f" AND NOT (game='mtg' AND COALESCE(layout,'') IN ({layouts}))"
            layout_params = tuple(sorted(EXCLUDED_MTG_LAYOUTS))

        conn = get_connection()
        try:
            if excluded_set_ids:
                placeholders = ",".join("?" for _ in excluded_set_ids)
                allowed = ",".join("?" for _ in UNIQUE_ART_CARD_IDS)
                rows = conn.execute(
                    f"{columns} AND (set_id NOT IN ({placeholders}) OR id IN ({allowed})){layout_filter}",
                    (*tuple(excluded_set_ids), *tuple(sorted(UNIQUE_ART_CARD_IDS)), *layout_params),
                ).fetchall()
            else:
                rows = conn.execute(f"{columns}{layout_filter}", layout_params).fetchall()
        finally:
            conn.close()

        new_bk_trees: dict[str, BKTree] = {}
        new_bk_trees_dhash: dict[str, BKTree] = {}
        new_bk_trees_hue: dict[str, BKTree] = {}
        new_card_hashes: dict[str, dict] = {}
        new_card_set_ids: dict[str, str] = {}
        new_card_variants: dict[str, str | None] = {}
        new_card_languages: dict[str, str] = {}
        new_card_games: dict[str, str] = {}
        new_card_names: dict[str, str] = {}
        new_card_names_raw: dict[str, str] = {}
        new_card_numbers: dict[str, str] = {}
        new_card_printed_totals: dict[str, str | None] = {}
        new_card_supertypes: dict[str, str | None] = {}
        new_card_release_dates: dict[str, str | None] = {}

        for row in rows:
            card_id = row["id"]
            lang = row["language"] or "en"
            # sqlite3.Row: bare `in` scans values, so membership must use keys()
            row_columns = row.keys()
            game = (row["game"] if "game" in row_columns else None) or "pokemon"
            key = tree_key(game, lang)
            try:
                if key not in new_bk_trees:
                    new_bk_trees[key] = BKTree()
                    new_bk_trees_dhash[key] = BKTree()
                    new_bk_trees_hue[key] = BKTree()

                main_hash = hex_to_int(row["phash"])
                new_bk_trees[key].insert(card_id, main_hash)
                hashes = {
                    "phash": main_hash,
                    "phash_r": hex_to_int(row["phash_r"]) if row["phash_r"] else None,
                    "phash_g": hex_to_int(row["phash_g"]) if row["phash_g"] else None,
                    "phash_b": hex_to_int(row["phash_b"]) if row["phash_b"] else None,
                    "dhash": None,
                    "dhash_r": None,
                    "dhash_g": None,
                    "dhash_b": None,
                    "hue_phash": None,
                }
                if row["dhash"]:
                    dhash_main = hex_to_int(row["dhash"])
                    hashes["dhash"] = dhash_main
                    hashes["dhash_r"] = hex_to_int(row["dhash_r"]) if row["dhash_r"] else None
                    hashes["dhash_g"] = hex_to_int(row["dhash_g"]) if row["dhash_g"] else None
                    hashes["dhash_b"] = hex_to_int(row["dhash_b"]) if row["dhash_b"] else None
                    new_bk_trees_dhash[key].insert(card_id, dhash_main)
                if row["hue_phash"]:
                    hue_hash = hex_to_int(row["hue_phash"])
                    hashes["hue_phash"] = hue_hash
                    new_bk_trees_hue[key].insert(card_id, hue_hash)
                new_card_hashes[card_id] = hashes
                new_card_set_ids[card_id] = row["set_id"]
                new_card_variants[card_id] = row["variant"]
                new_card_languages[card_id] = lang
                new_card_games[card_id] = game
                new_card_names[card_id] = row["name_en"] or row["name"] or ""
                new_card_names_raw[card_id] = row["name"] or ""
                new_card_numbers[card_id] = row["number"] or ""
                new_card_printed_totals[card_id] = row["set_printed_total"]
                new_card_supertypes[card_id] = row["supertype"]
                new_card_release_dates[card_id] = row["set_release_date"]
            except (ValueError, KeyError, TypeError) as e:
                logger.warning("Skipping bad hash for card %s: %s", card_id, e)
                continue

        # Atomically swap the freshly-built indexes onto self.  In the runtime
        # rebuild path a brand-new HashIndex is built and the whole object is
        # swapped (see CardIdentifier.rebuild), so these dicts are never read
        # concurrently while being assigned here.
        self.bk_trees = new_bk_trees
        self.bk_trees_dhash = new_bk_trees_dhash
        self.bk_trees_hue = new_bk_trees_hue
        self.card_hashes = new_card_hashes
        self.card_set_ids = new_card_set_ids
        self.card_variants = new_card_variants
        self.card_languages = new_card_languages
        self.card_games = new_card_games
        self.card_names = new_card_names
        self.card_names_raw = new_card_names_raw
        self.card_numbers = new_card_numbers
        self.card_printed_totals = new_card_printed_totals
        self.card_supertypes = new_card_supertypes
        self.card_release_dates = new_card_release_dates
        self.excluded_set_ids = excluded_set_ids

        for lang, tree in new_bk_trees.items():
            dhash_tree = new_bk_trees_dhash.get(lang)
            dhash_size = dhash_tree.size if dhash_tree else 0
            hue_tree = new_bk_trees_hue.get(lang)
            hue_size = hue_tree.size if hue_tree else 0
            logger.info(
                "HashIndex [%s]: loaded %d phash + %d dhash + %d hue entries",
                lang,
                tree.size,
                dhash_size,
                hue_size,
            )
        if excluded_set_ids:
            logger.info(
                "HashIndex: excluded %d non-mainstream set(s) from index",
                len(excluded_set_ids),
            )

    def search(
        self,
        query_hashes: dict,
        set_ids: set[str] | None = None,
        language: str = "en",
        max_distance: int = MAX_SEARCH_DISTANCE,
        game: str = "pokemon",
    ) -> list[StrategyResult]:
        """Search both BK-trees using query hashes. Returns scored results."""
        key = tree_key(game, language)
        bk_tree = self.bk_trees.get(key)
        bk_tree_dhash = self.bk_trees_dhash.get(key)
        if not bk_tree:
            return []

        candidate_distances: dict[str, int] = {}
        for cid, d in bk_tree.search(query_hashes["phash"], max_distance):
            candidate_distances[cid] = d
        if bk_tree_dhash and bk_tree_dhash.root:
            for cid, _d in bk_tree_dhash.search(query_hashes["dhash"], max_distance):
                if cid not in candidate_distances:
                    card = self.card_hashes.get(cid)
                    if card and card.get("phash") is not None:
                        candidate_distances[cid] = _hamming(card["phash"], query_hashes["phash"])

        if set_ids:
            candidate_distances = {
                cid: d for cid, d in candidate_distances.items() if self.card_set_ids.get(cid) in set_ids
            }

        scored = []
        for card_id, main_dist in candidate_distances.items():
            combined = compute_combined_distance(
                query_hashes,
                self.card_hashes.get(card_id, {}),
                main_dist,
            )
            scored.append(StrategyResult(card_id, combined, main_dist, query_hashes))
        scored.sort(key=lambda x: x.combined_distance)
        return scored

    def search_hue(
        self,
        query_hashes: dict,
        set_ids: set[str] | None = None,
        language: str = "en",
        max_distance: int = MAX_SEARCH_DISTANCE,
        game: str = "pokemon",
    ) -> list[StrategyResult]:
        """Search hue BK-tree. Returns candidates scored by hue distance only."""
        hue_tree = self.bk_trees_hue.get(tree_key(game, language))
        if not hue_tree or not hue_tree.root:
            return []

        q_hue = query_hashes.get("hue_phash")
        if q_hue is None:
            return []

        candidate_distances: dict[str, int] = {}
        for cid, d in hue_tree.search(q_hue, max_distance):
            candidate_distances[cid] = d

        if set_ids:
            candidate_distances = {
                cid: d for cid, d in candidate_distances.items() if self.card_set_ids.get(cid) in set_ids
            }

        scored = []
        for card_id, hue_dist in candidate_distances.items():
            scored.append(StrategyResult(card_id, float(hue_dist), hue_dist, query_hashes))
        scored.sort(key=lambda x: x.combined_distance)
        return scored

    def load_cards(self, card_ids: list[str]) -> dict[str, Card]:
        """Load full Card objects from the database."""
        if not card_ids:
            return {}
        placeholders = ",".join("?" for _ in card_ids)
        conn = get_connection()
        try:
            rows = conn.execute(
                f"SELECT * FROM cards WHERE id IN ({placeholders})",
                card_ids,
            ).fetchall()
        finally:
            conn.close()
        return {row["id"]: Card.from_row(dict(row)) for row in rows}

    def backfill_name_en(self, cards_by_id: dict[str, Card]) -> None:
        """For non-EN cards missing name_en, find the EN equivalent via phash.

        A fuzzy image match can land on a completely different species, so the match is
        only accepted when the candidate's Pokedex number agrees with the card's (when it
        has one). Cards without a Pokedex number (Trainers, Energy) have no such cross-check
        and use a tighter distance threshold.
        """
        en_tree = self.bk_trees.get("en")
        if not en_tree:
            return

        MATCH_THRESHOLD = 12
        NO_POKEDEX_THRESHOLD = 8

        def single_pokedex(card: Card) -> int | None:
            nums = card.national_pokedex_numbers
            if isinstance(nums, list) and len(nums) == 1 and isinstance(nums[0], int):
                return nums[0]
            return None

        # First pass: gather phash candidates for each card needing name_en.
        candidates: dict[str, list[tuple[str, int]]] = {}
        en_ids_to_lookup: set[str] = set()
        for card_id, card in cards_by_id.items():
            if card.language == "en" or card.name_en:
                continue
            stored = self.card_hashes.get(card_id)
            if not stored or not stored.get("phash"):
                continue
            results = en_tree.search(stored["phash"], MATCH_THRESHOLD)
            if results:
                ranked = sorted(results, key=lambda x: x[1])
                candidates[card_id] = ranked
                en_ids_to_lookup.update(en_id for en_id, _ in ranked)

        if not en_ids_to_lookup:
            return

        en_cards = self.load_cards(list(en_ids_to_lookup))
        for ja_id, ranked in candidates.items():
            ja_pdex = single_pokedex(cards_by_id[ja_id])
            for en_id, dist in ranked:
                en_card = en_cards.get(en_id)
                if not en_card or not en_card.name:
                    continue
                if ja_pdex is not None:
                    if single_pokedex(en_card) == ja_pdex:
                        cards_by_id[ja_id].name_en = en_card.name
                        break
                elif dist <= NO_POKEDEX_THRESHOLD:
                    cards_by_id[ja_id].name_en = en_card.name
                    break
