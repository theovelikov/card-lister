"""
HTTP client for TCGCSV (https://tcgcsv.com).

TCGCSV is a free, no-auth, no-rate-limit public cache of TCGPlayer price data,
updated daily around 20:00 UTC.

Data is organized by TCGPlayer category/group (set). Pokemon = category ID 3.

Endpoints used:
  GET https://tcgcsv.com/tcgplayer/3/groups
      -> list of all Pokemon sets with groupId, name, abbreviation
  GET https://tcgcsv.com/tcgplayer/3/{groupId}/products
      -> list of cards with extendedData (includes card Number)
  GET https://tcgcsv.com/tcgplayer/3/{groupId}/prices
      -> list of price objects keyed by productId + subTypeName

Matching strategy (in priority order):
  1. ptcgoCode from GitHub sets data (e.g. sv1 → "SVI") → exact TCGCSV abbreviation match
  2. set_id directly as abbreviation (e.g. "swsh12" → "SWSH12"), case-insensitive
  3. Zero-padded set_id (e.g. "swsh9" → "swsh09")
  4. Exact set_name match against TCGCSV group name (part after ": ")
  5. difflib fuzzy name match (cutoff 0.82)
"""

from __future__ import annotations

import difflib
import logging
import re
from threading import RLock
from typing import NamedTuple

import requests
from requests.adapters import HTTPAdapter

from app.models.card import KNOWN_VARIANT_PREFIXES
from app.services.retry import call_with_retries

logger = logging.getLogger(__name__)

TCGCSV_BASE = "https://tcgcsv.com/tcgplayer"
PTCGO_SETS_URL = "https://raw.githubusercontent.com/PokemonTCG/pokemon-tcg-data/master/sets/en.json"
POKEMON_CATEGORY_ID = 3
POKEMON_JP_CATEGORY_ID = 85
# Magic: The Gathering lives under TCGCSV/TCGplayer category 1. MTG sets resolve
# to a groupId via find_mtg_group_id(); prices then join on productId (Scryfall's
# tcgplayer_id), not on card number. build_mtg_card_db.py still seeds prices from
# Scryfall so unresolved sets have something to show.
MTG_CATEGORY_ID = 1
REQUEST_TIMEOUT = 30
RETRY_COUNT = 3
RETRY_BACKOFF = 2.0

# Variant priority for picking the "best" price when multiple subtypes exist
SUBTYPE_PRIORITY = ["Holofoil", "Normal", "Reverse Holofoil", "1st Edition Holofoil", "1st Edition Normal"]

SET_ID_TO_GROUP_ID: dict[str, int] = {
    # Promo sets
    "cel25c": 2931,  # Celebrations: Classic Collection
    "swsh45sv": 2781,  # Shining Fates: Shiny Vault
    "sma": 2594,  # Hidden Fates: Shiny Vault
    "swsh12pt5gg": 17689,  # Crown Zenith: Galarian Gallery
    "np": 1423,  # Nintendo Promos
    "dpp": 1421,  # Diamond and Pearl Promos
    "xyp": 1451,  # XY Promos
    "swshp": 2545,  # SWSH: Sword & Shield Promo Cards
    "basep": 1418,  # WoTC Promo
    "hsp": 1453,  # HGSS Promos
    "bwp": 1407,  # Black and White Promos
    # Name mismatch sets
    "bp": 1455,  # Best of Promos
    "ru1": 1433,  # Rumble
    "tk1a": 1543,  # EX Trainer Kit 1: Latias & Latios
    "tk1b": 1543,  # EX Trainer Kit 1: Latias & Latios
    "tk2a": 1542,  # EX Trainer Kit 2: Plusle & Minun
    "tk2b": 1542,  # EX Trainer Kit 2: Plusle & Minun
    # McDonald's sets
    "mcd11": 1401,  # McDonald's Promos 2011
    "mcd12": 1427,  # McDonald's Promos 2012
    "mcd14": 1692,  # McDonald's Promos 2014
    "mcd15": 1694,  # McDonald's Promos 2015
    "mcd16": 3087,  # McDonald's Promos 2016
    "mcd17": 2148,  # McDonald's Promos 2017
    "mcd18": 2364,  # McDonald's Promos 2018
    "mcd19": 2555,  # McDonald's Promos 2019
    "mcd21": 2782,  # McDonald's 25th Anniversary Promos
    "mcd22": 3150,  # McDonald's Promos 2022
    # Mega Evolution era
    "mee": 24461,  # Mega Evolution Energies
    "me1": 24380,  # Mega Evolution
    "mep": 24451,  # Mega Evolution Promo
    "me2": 24448,  # Phantasmal Flames
    "me2pt5": 24541,  # Ascended Heroes
    "me3": 24587,  # Perfect Order
    "me4": 24655,  # Chaos Rising
    "me5": 24688,  # Pitch Black
    "me55": 24722,  # 30th Celebration
    "me55c": 24837,  # 30th Celebration: Classic Collection
    # SV supplemental sets
    "rsv10pt5": 24326,  # White Flare
    "zsv10pt5": 24325,  # Black Bolt
    # e-Card era sets
    "ecard1": 1375,  # Expedition Base Set
    "ecard2": 1397,  # Aquapolis
    "ecard3": 1372,  # Skyridge
    # Classic / collectible sets
    "bss": 1663,  # Base Set (Shadowless)
    "si": 648,  # Southern Islands
    "tcgc": 23323,  # Pokémon Trading Card Game Classic
    # McDonald's promos (2023+)
    "mcd23": 23306,  # McDonald's Promos 2023
    "mcd24": 24163,  # McDonald's Promos 2024
    # Starter / bundle sets
    "fpp": 2776,  # First Partner Pack
    "ttbb": 3179,  # Trick or Trade BOOster Bundle
    "ttbb23": 23266,  # Trick or Trade BOOster Bundle 2023
    "ttbb24": 23561,  # Trick or Trade BOOster Bundle 2024
    # Miscellaneous / promo sets
    "mcap": 2374,  # Miscellaneous Cards & Products
    "fpc26": 24584,  # First Partner Collection 2026
    "ble": 2289,  # Blister Exclusives
    "dke": 1840,  # Deck Exclusives (theme-deck-only printings, mostly non-holo)
    "sample": 24493,  # e-Reader Sample Cards
    "kwbp": 2214,  # Kids WB Promos
    "ccp": 2155,  # Countdown Calendar Promos
    "pwcp": 2205,  # Pikachu World Collection Promos
    "ppp": 2332,  # Professor Program Promos
    "wcd": 2282,  # World Championship Decks
    "ppt": 24529,  # Player Placement Trainer Promos
    "ppsc": 22880,  # Prize Pack Series Cards
    # Battle Academy / Trainer Kit / starter sets
    "bta": 2686,  # Battle Academy
    "ba22": 3051,  # Battle Academy 2022
    "ba24": 23520,  # Battle Academy 2024
    "smk1": 2069,  # SM Trainer Kit: Lycanroc & Alolan Raichu
    "smk2": 2208,  # SM Trainer Kit: Alolan Sandslash & Alolan Ninetales
    "xytka": 1536,  # XY Trainer Kit: Latias & Latios (Latias half)
    "xytkb": 1536,  # XY Trainer Kit: Latias & Latios (Latios half)
    "xytkbw": 1533,  # XY Trainer Kit: Bisharp & Wigglytuff
    "xytksn": 1532,  # XY Trainer Kit: Sylveon & Noivern
    "xytkps": 1796,  # XY Trainer Kit: Pikachu Libre & Suicune
    "bwtke": 1538,  # BW Trainer Kit: Excadrill & Zoroark (Excadrill half)
    "bwtkz": 1538,  # BW Trainer Kit: Excadrill & Zoroark (Zoroark half)
    # fut20 (Pokémon Futsal Collection) is absent from TCGCSV — unpriceable.
    "avtr": 23095,  # Ash vs Team Rocket Deck Kit
    "mfb": 23330,  # My First Battle
    "svp": 22872,  # SV: Scarlet & Violet Promo Cards
    "sve": 24382,  # SVE: Scarlet & Violet Energies
}

# Sets where pokemontcg.io embeds a sub-set (e.g. Radiant Collection) into the
# parent set_id, but TCGCSV has a *separate* group for the sub-set.  After
# fetching the main group, we also fetch these secondary groups and merge the
# results so cards like RC1-RC25 get priced.
SET_ID_SECONDARY_GROUP_NAMES: dict[str, list[str]] = {
    "bw11": ["radiant collection"],  # Legendary Treasures: Radiant Collection
    "g1": ["radiant collection"],  # Generations: Radiant Collection
}

# Sets whose secondary group can't be name-matched to the parent set identity
# (the name guard in find_secondary_group_ids would reject it).  Listed by
# explicit TCGCSV groupId instead.  "sve" stores reverse-holo energy reprints
# whose productIds belong to other sets' groups (see fetch_energy_reprint_cards
# / _ENERGY_REPRINT_SETS in build_card_db.py); merging those groups lets each
# row resolve by its own productId in _resolve_price_entry.
SET_ID_SECONDARY_GROUP_IDS: dict[str, list[int]] = {
    "sve": [23529],  # SV: Shrouded Fable (reverse-holo energy reprints)
}


# Japanese (category 85) sets whose group cannot be reached by any find_jp_group_id
# strategy. Our DB stores these JA sets with English-style set_names ("Neo Genesis"),
# but the TCGCSV Japanese groups are named entirely differently ("Gold, Silver, to a
# New World...") and carry no usable abbreviation — so both the abbreviation and the
# name-match strategies miss. Without an explicit mapping the JA Neo cards were left
# unpriceable (and, via the old set_id-only enrichment grouping, got stamped with the
# English Neo groups' prices). Consulted first in find_jp_group_id (JA path only).
JP_GROUP_ID_OVERRIDES: dict[str, int] = {
    "neo1": 23727,  # Gold, Silver, to a New World... (Neo Genesis)
    "neo2": 23728,  # Crossing the Ruins... (Neo Discovery)
    "neo3": 23720,  # Awakening Legends (Neo Revelation)
    "neo4": 23729,  # Darkness, and to Light... (Neo Destiny)
}


class TcgcsvError(Exception):
    """Raised when TCGCSV returns an unexpected response."""


class _TcgcsvState:
    """Consolidated global state with a single lock for thread safety."""

    def __init__(self):
        self._lock = RLock()
        self._session: requests.Session | None = None
        self._groups_cache: list[dict] | None = None
        self._jp_groups_cache: list[dict] | None = None
        self._mtg_groups_cache: list[dict] | None = None
        self._ptcgo_codes: dict[str, str] | None = None

    def get_session(self) -> requests.Session:
        with self._lock:
            if self._session is None:
                s = requests.Session()
                s.headers["Accept"] = "application/json"
                s.headers["User-Agent"] = "PokemonCardLister/1.0"
                # Enrichment uses five workers and a second caller may briefly
                # overlap while it waits to be coalesced. Keep enough reusable
                # connections that urllib3 does not discard them on a cold run.
                adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20, pool_block=True)
                s.mount("https://", adapter)
                s.mount("http://", adapter)
                self._session = s
        return self._session

    def get_groups(self) -> list[dict]:
        with self._lock:
            if self._groups_cache is None:
                data = _get(f"{TCGCSV_BASE}/{POKEMON_CATEGORY_ID}/groups")
                assert isinstance(data, dict)
                self._groups_cache = data.get("results", [])
                logger.info("Loaded %d Pokemon TCG groups from TCGCSV", len(self._groups_cache))
        return self._groups_cache

    def get_jp_groups(self) -> list[dict]:
        with self._lock:
            if self._jp_groups_cache is None:
                data = _get(f"{TCGCSV_BASE}/{POKEMON_JP_CATEGORY_ID}/groups")
                assert isinstance(data, dict)
                self._jp_groups_cache = data.get("results", [])
                logger.info("Loaded %d Pokemon Japan groups from TCGCSV", len(self._jp_groups_cache))
        return self._jp_groups_cache

    def get_mtg_groups(self) -> list[dict]:
        with self._lock:
            if self._mtg_groups_cache is None:
                data = _get(f"{TCGCSV_BASE}/{MTG_CATEGORY_ID}/groups")
                assert isinstance(data, dict)
                self._mtg_groups_cache = data.get("results", [])
                logger.info("Loaded %d Magic groups from TCGCSV", len(self._mtg_groups_cache))
        return self._mtg_groups_cache

    def get_ptcgo_code(self, set_id: str) -> str | None:
        with self._lock:
            if self._ptcgo_codes is None:
                self._ptcgo_codes = _fetch_ptcgo_codes()
                logger.info("Loaded ptcgoCodes for %d sets", len(self._ptcgo_codes))
        return self._ptcgo_codes.get(set_id)


_state = _TcgcsvState()


def _get_session() -> requests.Session:
    return _state.get_session()


def _get(url: str) -> dict | list:
    """GET with retry/backoff. Returns parsed JSON."""
    session = _get_session()

    def _fetch() -> dict | list:
        resp = session.get(url, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        return resp.json()

    try:
        return call_with_retries(
            _fetch,
            attempts=RETRY_COUNT,
            base_delay=RETRY_BACKOFF,
            retry_exceptions=(requests.exceptions.RequestException,),
            label="TCGCSV request",
        )
    except requests.exceptions.RequestException as exc:
        raise TcgcsvError(f"Failed to fetch {url} after {RETRY_COUNT} attempts") from exc


def _fetch_ptcgo_codes() -> dict[str, str]:
    """
    Build a set_id → ptcgoCode map from the pokemontcg.io GitHub sets data.

    The ptcgoCode is the official TCGPlayer abbreviation (e.g. sv3 → "OBF"),
    which is exactly what TCGCSV uses as the group abbreviation.
    """
    try:
        sets = _get(PTCGO_SETS_URL)
        if not isinstance(sets, list):
            return {}
        return {s["id"]: s["ptcgoCode"] for s in sets if s.get("id") and s.get("ptcgoCode")}
    except Exception:
        logger.warning("Could not fetch ptcgoCode data from GitHub -- will rely on name matching")
        return {}


def _get_ptcgo_code(set_id: str) -> str | None:
    return _state.get_ptcgo_code(set_id)


def fetch_all_groups() -> list[dict]:
    """
    Return all Pokemon TCG groups (sets) from TCGCSV.

    Cached in-memory for the process lifetime -- the list rarely changes and
    a restart is cheap enough to refresh it.
    """
    return _state.get_groups()


def fetch_all_jp_groups() -> list[dict]:
    """
    Return all Pokemon Japan groups (sets) from TCGCSV.

    Cached in-memory for the process lifetime.
    """
    return _state.get_jp_groups()


def fetch_all_mtg_groups() -> list[dict]:
    """
    Return all Magic: The Gathering groups (sets) from TCGCSV.

    Cached in-memory for the process lifetime.
    """
    return _state.get_mtg_groups()


# Scryfall set codes that never line up with a TCGCSV abbreviation or name.
# "The List" is by far the most valuable of these (5k+ products), so it is worth
# pinning by hand rather than losing to the Scryfall seed.
MTG_SET_ID_TO_ABBREVIATION: dict[str, str] = {
    "plst": "LIST",  # The List Reprints
}


def _mtg_key(value: str) -> str:
    """Normalize a set code or name for comparison (drop case and punctuation)."""
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def find_mtg_group_id(set_id: str, set_name: str) -> int | None:
    """
    Find the TCGCSV groupId (category 1) for a Scryfall set.

    Unlike the Pokemon lookups this stays deliberately strict — MTG prices join
    on productId, so a wrong group simply finds nothing rather than mis-pricing a
    card, but a fuzzy name match could silently pair a set with its Commander or
    Art Series sibling. Strategies, in order:

      1. Explicit alias (MTG_SET_ID_TO_ABBREVIATION).
      2. Group abbreviation == set code ("LCI" → "lci"). Covers most sets.
      3. Normalized group name == set name.
      4. Token sets: retry the abbreviation with the leading "t" dropped
         ("tlci" → "LCI"), since TCGplayer files tokens inside the parent set.
      5. Promo sets: "p{code}" → the "Promo Pack: X" group ("PP{CODE}").

    Returns None when nothing matches; the caller keeps the Scryfall seed.
    """
    groups = fetch_all_mtg_groups()

    by_abbr: dict[str, int] = {}
    by_name: dict[str, int] = {}
    for g in groups:
        abbr = _mtg_key(str(g.get("abbreviation") or ""))
        if abbr:
            by_abbr.setdefault(abbr, g["groupId"])
        name = _mtg_key(str(g.get("name") or ""))
        if name:
            by_name.setdefault(name, g["groupId"])

    code = _mtg_key(set_id)

    alias = MTG_SET_ID_TO_ABBREVIATION.get(set_id.lower())
    if alias:
        gid = by_abbr.get(_mtg_key(alias))
        if gid:
            logger.debug("Matched MTG set %r via alias %r → group %d", set_id, alias, gid)
            return gid

    gid = by_abbr.get(code)
    if gid:
        logger.debug("Matched MTG set %r via abbreviation → group %d", set_id, gid)
        return gid

    gid = by_name.get(_mtg_key(set_name or ""))
    if gid:
        logger.debug("Matched MTG set %r via name %r → group %d", set_id, set_name, gid)
        return gid

    # Token sets ("tlci") price against their parent set's group — TCGplayer
    # sells the physical double-sided token as a product inside that group.
    if code.startswith("t") and len(code) > 1:
        gid = by_abbr.get(code[1:])
        if gid:
            logger.debug("Matched MTG token set %r via parent abbreviation → group %d", set_id, gid)
            return gid

    # Promo sets ("pkhm") map to the "Promo Pack: Kaldheim" group ("PPKHM").
    if code.startswith("p") and len(code) > 1:
        gid = by_abbr.get(f"pp{code[1:]}")
        if gid:
            logger.debug("Matched MTG promo set %r via promo-pack abbreviation → group %d", set_id, gid)
            return gid

    logger.warning("Could not map MTG set_id=%r set_name=%r to a TCGCSV group", set_id, set_name)
    return None


def find_jp_group_id(set_id: str, set_name: str) -> int | None:
    """
    Find the TCGCSV groupId for a Japanese pokemontcg set.

    Uses category 85 (Pokemon Japan). Skips ptcgoCode strategy since
    Japanese sets don't have ptcgoCodes. Otherwise same matching
    strategies as find_group_id.
    """
    override = JP_GROUP_ID_OVERRIDES.get(set_id.lower())
    if override:
        logger.debug("Matched JP set %r via override → group %d", set_id, override)
        return override

    groups = fetch_all_jp_groups()
    set_id_lower = set_id.lower()
    set_name_lower = set_name.lower().strip()

    abbr_map: dict[str, int] = {}
    norm_abbr_map: dict[str, int] = {}
    name_part_map: dict[str, int] = {}
    for g in groups:
        abbr = (g.get("abbreviation") or "").lower()
        if abbr:
            abbr_map.setdefault(abbr, g["groupId"])
            norm_abbr_map.setdefault(re.sub(r"[^a-z0-9]", "", abbr), g["groupId"])
        part = _group_name_part(g.get("name", ""))
        if part:
            name_part_map.setdefault(part, g["groupId"])

    # Strategy 1: set_id directly as abbreviation
    gid = abbr_map.get(set_id_lower)
    if gid:
        logger.debug("Matched JP set %r via direct abbreviation → group %d", set_id, gid)
        return gid

    # Strategy 2: zero-padded set_id
    padded = re.sub(r"([a-z])(\d)$", r"\g<1>0\2", set_id_lower)
    if padded != set_id_lower:
        gid = abbr_map.get(padded)
        if gid:
            logger.debug("Matched JP set %r via padded abbreviation %r → group %d", set_id, padded, gid)
            return gid

    # Strategy 2.5: hyphen-insensitive abbreviation. TCGCSV promo groups use
    # hyphenated abbreviations (SV-P, SM-P, XY-P, BW-P, S-P, M-P) while our
    # set_ids don't (SVP, SMP, ...), which left every JP promo set unmatched.
    gid = norm_abbr_map.get(re.sub(r"[^a-z0-9]", "", set_id_lower))
    if gid:
        logger.debug("Matched JP set %r via normalized abbreviation → group %d", set_id, gid)
        return gid

    # Strategy 3: exact name match
    if set_name_lower:
        gid = name_part_map.get(set_name_lower)
        if gid:
            logger.debug("Matched JP set %r via exact name %r → group %d", set_id, set_name_lower, gid)
            return gid

    # Strategy 4: fuzzy name match
    if set_name_lower:
        candidates = list(name_part_map.keys())
        close = difflib.get_close_matches(set_name_lower, candidates, n=1, cutoff=0.82)
        if close:
            gid = name_part_map[close[0]]
            logger.debug(
                "Matched JP set %r via fuzzy name %r → %r → group %d",
                set_id,
                set_name_lower,
                close[0],
                gid,
            )
            return gid

    logger.warning("Could not map JP set_id=%r set_name=%r to a TCGCSV group", set_id, set_name)
    return None


def _group_name_part(group_name: str) -> str:
    """
    Extract the meaningful part of a TCGCSV group name.

    "SWSH12: Silver Tempest"         → "silver tempest"
    "SV03: Obsidian Flames"          → "obsidian flames"
    "SWSH12: TG Silver Tempest TG"   → "silver tempest tg"  (last ": " split)
    """
    name = group_name.lower().strip()
    # Split on LAST ": " to handle nested prefixes like "SWSH12: TG: ..."
    if ": " in name:
        return name.split(": ")[-1]
    return name


def _names_compatible(set_name: str, group_name: str) -> bool:
    """Check if a set name is compatible with a TCGCSV group name.

    Prevents ptcgoCode abbreviation collisions (e.g. "BST" matching
    "EX Battle Stadium" instead of "SWSH05: Battle Styles").
    """
    sn = set_name.lower().strip()
    gn = _group_name_part(group_name)
    if sn in gn:
        return True
    return difflib.SequenceMatcher(None, sn, gn).ratio() >= 0.82


def find_group_id(set_id: str, set_name: str) -> int | None:
    """
    Find the TCGCSV groupId for a given pokemontcg.io set.

    Uses five strategies in priority order (see module docstring).
    """
    override = SET_ID_TO_GROUP_ID.get(set_id)
    if override:
        logger.debug("Matched set %r via override → group %d", set_id, override)
        return override

    groups = fetch_all_groups()
    set_id_lower = set_id.lower()
    set_name_lower = set_name.lower().strip()

    # Build abbreviation and name-part index once
    abbr_map: dict[str, int] = {}  # {abbr_lower: groupId}
    abbr_to_name: dict[str, str] = {}  # {abbr_lower: group_name}
    name_part_map: dict[str, int] = {}  # {name_part_lower: groupId}
    for g in groups:
        abbr = (g.get("abbreviation") or "").lower()
        if abbr:
            abbr_map.setdefault(abbr, g["groupId"])
            abbr_to_name.setdefault(abbr, g.get("name", ""))
        part = _group_name_part(g.get("name", ""))
        if part:
            name_part_map.setdefault(part, g["groupId"])

    # Strategy 1: ptcgoCode → exact abbreviation match (with name validation)
    ptcgo = _get_ptcgo_code(set_id)
    if ptcgo:
        gid = abbr_map.get(ptcgo.lower())
        if gid:
            group_name = abbr_to_name.get(ptcgo.lower(), "")
            if _names_compatible(set_name, group_name):
                logger.debug("Matched set %r via ptcgoCode %r → group %d", set_id, ptcgo, gid)
                return gid
            logger.debug(
                "ptcgoCode %r matched group %d (%r) but name %r is incompatible, skipping",
                ptcgo,
                gid,
                group_name,
                set_name,
            )

    # Strategy 2: set_id directly as abbreviation (works for e.g. "swsh12" → "SWSH12")
    gid = abbr_map.get(set_id_lower)
    if gid:
        logger.debug("Matched set %r via direct abbreviation → group %d", set_id, gid)
        return gid

    # Strategy 3: zero-padded set_id (e.g. "swsh9" → "swsh09", "xy1" → "xy01")
    padded = re.sub(r"([a-z])(\d)$", r"\g<1>0\2", set_id_lower)
    if padded != set_id_lower:
        gid = abbr_map.get(padded)
        if gid:
            logger.debug("Matched set %r via padded abbreviation %r → group %d", set_id, padded, gid)
            return gid

    # Strategy 4: exact name match
    if set_name_lower:
        gid = name_part_map.get(set_name_lower)
        if gid:
            logger.debug("Matched set %r via exact name %r → group %d", set_id, set_name_lower, gid)
            return gid

    # Strategy 5: difflib fuzzy name match
    if set_name_lower:
        candidates = list(name_part_map.keys())
        close = difflib.get_close_matches(set_name_lower, candidates, n=1, cutoff=0.82)
        if close:
            gid = name_part_map[close[0]]
            logger.debug(
                "Matched set %r via fuzzy name %r → %r → group %d",
                set_id,
                set_name_lower,
                close[0],
                gid,
            )
            return gid

    logger.warning("Could not map set_id=%r set_name=%r to a TCGCSV group", set_id, set_name)
    return None


def find_secondary_group_ids(set_id: str, set_name: str) -> list[int]:
    """Find additional TCGCSV groups for sets with embedded sub-sets.

    Some pokemontcg.io sets (like Legendary Treasures, bw11) embed sub-set
    cards (Radiant Collection with RC-prefixed numbers) that live in a
    separate TCGCSV group.  Returns a list of extra groupIds to fetch.
    """
    result: list[int] = list(SET_ID_SECONDARY_GROUP_IDS.get(set_id, []))

    patterns = SET_ID_SECONDARY_GROUP_NAMES.get(set_id, [])
    if not patterns:
        return result

    groups = fetch_all_groups()
    set_name_lower = set_name.lower().strip()
    set_id_lower = set_id.lower()

    for g in groups:
        gname = (g.get("name") or "").lower()
        for pattern in patterns:
            # Match groups whose name contains both the set identity AND the pattern
            if pattern in gname and (set_name_lower in gname or set_id_lower in gname):
                gid = g["groupId"]
                result.append(gid)
                logger.debug(
                    "Found secondary group %d (%r) for set %r",
                    gid,
                    g.get("name"),
                    set_id,
                )
                break

    return result


_VARIANT_PATTERN_RE = re.compile(r"\((.+?)\)")
_CARD_NUMBER_RE = re.compile(r"^\d+(?:\s*/\s*\d+)?$")


def _extract_variant_prefix(product_name: str) -> str | None:
    """
    Extract a genuine finish-variant prefix from a product name like
    "Umbreon (Poke Ball Pattern)".

    Returns "Poke Ball" for "(Poke Ball Pattern)", "Master Ball" for
    "(Master Ball Pattern)", "Cosmos" for "(Cosmos Holo)". Returns None when
    the parenthetical is not a recognized variant family — base products with
    no parenthesis, card numbers, and non-finish tags (Unown letters like
    "(F)", Ancient Traits like "(Omega)", World Championship player names,
    languages, store promos, …) all return None so they are not glued onto a
    subtype key and persisted as junk finishes.

    Suffixes like " Pattern", " Holo", and " Reverse Holo" are stripped
    because they duplicate the TCGCSV subtype name (e.g. "Holofoil",
    "Reverse Holofoil"). The remaining prefix is validated against
    KNOWN_VARIANT_PREFIXES (derived from the canonical finish vocabulary).
    """
    m = _VARIANT_PATTERN_RE.search(product_name)
    if not m:
        return None
    raw = m.group(1).strip()
    if _CARD_NUMBER_RE.match(raw):
        return None
    if raw.endswith(" Pattern"):
        prefix = raw[: -len(" Pattern")]
    else:
        # Strip holo-related suffixes – these duplicate the TCGCSV subtype name.
        prefix = raw
        for suffix in (" Reverse Holofoil", " Holofoil", " Reverse Holo", " Holo"):
            if raw.endswith(suffix):
                prefix = raw[: -len(suffix)]
                break
    # Normalize known TCGPlayer typo: "Cosmo" → "Cosmos"
    if prefix == "Cosmo":
        prefix = "Cosmos"
    return prefix if prefix in KNOWN_VARIANT_PREFIXES else None


_STORE_EXCLUSIVE_RE = re.compile(r"\(([^)]*\bExclusive\b[^)]*)\)", re.IGNORECASE)


def _store_exclusive_prefix(product_name: str) -> str | None:
    """Return a finish-style label for a store-exclusive product, else None.

    e.g. "Pokemon Center" for "(Pokemon Center Exclusive)", "Best Buy" for
    "(Best Buy Exclusive)". The accented "(Pokémon Center Exclusive)" spelling
    is normalized to ASCII so the subtype key is stable.

    Store promos are intentionally absent from KNOWN_VARIANT_PREFIXES so a lone
    exclusive stays a plain finish (no junk "finish" on the hundreds of
    exclusive-only promos). But when a number has BOTH a normal and a store-
    exclusive product, the exclusive needs its own subtype key so it doesn't
    collide with — and overwrite — the normal product's headline price/url
    (see _build_by_number).
    """
    m = _STORE_EXCLUSIVE_RE.search(product_name)
    if not m:
        return None
    label = re.sub(r"\s*\bExclusive\b\s*$", "", m.group(1).strip(), flags=re.IGNORECASE).strip()
    label = label.replace("Pokémon", "Pokemon")
    return label or None


_PRERELEASE_RE = re.compile(r"\(\s*Prerelease\s*\)", re.IGNORECASE)


def _stamp_prefix(product_name: str) -> str | None:
    """Return a finish-style prefix for prerelease-stamped promo products, else None.

    SV-era promos ship as separate TCGPlayer products that share the base card's
    number: "Togekiss - 038 (Prerelease)" and the pricier "Togekiss - 038
    (Prerelease) [Staff]". Both list a plain "Holofoil" subtype, so without their
    own prefix they collide onto one key and the last one wins (the Staff price
    masquerading as the card's only Holo). The "[Staff]" tag lives OUTSIDE the
    parentheses, so _extract_variant_prefix can't see it — hence this dedicated
    handler, which takes precedence over the generic variant-prefix logic.
    """
    if not _PRERELEASE_RE.search(product_name):
        return None
    return "Prerelease Staff" if "staff" in product_name.lower() else "Prerelease"


_MIRROR_FOIL_RE = re.compile(r"\(\s*Mirror Foil\s*\)", re.IGNORECASE)


def _variant_prefix_for(product_name: str, mirror_is_pokeball: bool) -> str | None:
    """Resolve a finish-variant prefix, accounting for set-specific conventions.

    Some JP pattern sets (e.g. SV8a Terastal Fest ex) label the Poke Ball pattern
    reverse holo as "(Mirror Foil)" instead of "(Poke Ball Pattern)", while the
    chase variant uses the standard "(Master Ball Pattern)". When a set is known
    to use this convention (it also contains Master Ball Pattern products),
    "(Mirror Foil)" resolves to the Poke Ball pattern. Otherwise the normal
    variant-prefix rules apply.
    """
    if mirror_is_pokeball and _MIRROR_FOIL_RE.search(product_name):
        return "Poke Ball"
    return _extract_variant_prefix(product_name)


def _set_uses_mirror_foil_as_pokeball(product_names: list[str]) -> bool:
    """True when the group uses "(Mirror Foil)" for its Poke Ball pattern.

    Detected by the presence of "(Master Ball Pattern)" siblings — the precise
    signal that this is a Poke Ball / Master Ball dual-pattern set rather than a
    set where "(Mirror Foil)" would mean a generic mirror reverse holo.
    """
    has_mirror = any(_MIRROR_FOIL_RE.search(n) for n in product_names)
    has_master = any(_extract_variant_prefix(n) == "Master Ball" for n in product_names)
    return has_mirror and has_master


def _pick_best_price(subtypes: dict[str, dict]) -> dict | None:
    """Pick the most relevant price variant from an already-resolved subtypes dict.

    Prefers base-product subtypes (Holofoil, Normal, etc.) over variant-prefixed
    ones (Poke Ball Holofoil, Master Ball Holofoil).
    """
    if not subtypes:
        return None

    for subtype in SUBTYPE_PRIORITY:
        if subtype in subtypes and subtypes[subtype].get("market") is not None:
            return subtypes[subtype]

    for data in subtypes.values():
        if data.get("market") is not None:
            return data

    return next(iter(subtypes.values()), None)


class SetPriceIndex(NamedTuple):
    """Three complementary views of a TCGCSV group's prices.

    by_number         -- card_number -> aggregated price entry. Multiple
                         products sharing one number are merged into a single
                         entry with variant-prefixed subtype keys (the legacy
                         shape used for normal sets with pattern variants).
    by_product        -- str(productId) -> that single product's price entry.
                         The only collision-safe view: each genuinely distinct
                         card keeps its own url + prices, even in catch-all sets
                         where many different cards share a normalized number.
    collision_numbers -- normalized numbers shared by >1 genuinely different
                         card (distinct base names), e.g. "3" mapping to both
                         Venusaur and Meganium in Blister Exclusives.
    """

    by_number: dict[str, dict]
    by_product: dict[str, dict]
    collision_numbers: set[str]


_PRODUCT_ID_RE = re.compile(r"/product/(\d+)")
_COLLISION_PAREN_RE = re.compile(r"\([^)]*\)")
_COLLISION_BRACKET_RE = re.compile(r"\[[^\]]*\]")
_COLLISION_SUFFIX_RE = re.compile(r"\s-\s\d+(?:/\d+)?\s*$")


def product_id_from_url(url: str | None) -> str | None:
    """Extract the TCGPlayer product id (as a string) from a product URL."""
    if not url:
        return None
    m = _PRODUCT_ID_RE.search(url)
    return m.group(1) if m else None


def _collision_name(product_name: str) -> str:
    """Reduce a product name to its base card identity for collision detection.

    Strips parenthetical finish/variant tags and the trailing " - NNN" suffix
    so finishes of the same card collapse together (Luxray Cosmos vs Cracked
    Ice) while genuinely different cards (Venusaur vs Meganium) stay distinct.

    Parentheticals are stripped first, then the suffix, so a tag that trails the
    number ("Pecharunt - 129 (Pokemon Center Exclusive)") still reduces to the
    bare name — otherwise the suffix's end-of-string anchor would miss and the
    exclusive would look like a different card from its own base printing.
    """
    cleaned = _COLLISION_PAREN_RE.sub("", product_name)
    # Also drop bracketed tags like "[Staff]" — a "(Prerelease) [Staff]" sibling
    # is the same card as its "(Prerelease)" base, so it must not look distinct.
    cleaned = _COLLISION_BRACKET_RE.sub("", cleaned)
    cleaned = _COLLISION_SUFFIX_RE.sub("", cleaned)
    return " ".join(cleaned.lower().split())


# TCGPlayer sells the SM Base Set basic energies as "(2017 Unnumbered)" products
# with an empty Number field — the physical cards carry no collector number, only
# "©2017 Pokémon". Our DB numbers them 164-172 (pokemontcg.io numbering), so the
# number-keyed price index could never link them and they sat priceless. Assign
# their DB numbers explicitly by productId (SM Base has no other 164-172 products,
# so no collision is possible).
_UNNUMBERED_PRODUCT_NUMBERS: dict[int, str] = {
    127381: "164",  # Grass Energy
    127382: "165",  # Fire Energy
    127389: "166",  # Water Energy
    127386: "167",  # Lightning Energy
    127388: "168",  # Psychic Energy
    127385: "169",  # Fighting Energy
    127383: "170",  # Darkness Energy
    127387: "171",  # Metal Energy
    127384: "172",  # Fairy Energy
}


def _product_number_maps(products_data: dict) -> tuple[dict[int, str], dict[int, str], dict[int, str], set[str]]:
    """Build productId -> number/url/name maps and the set of collision numbers."""
    product_to_number: dict[int, str] = {}
    product_to_url: dict[int, str] = {}
    product_to_name: dict[int, str] = {}
    number_to_names: dict[str, set[str]] = {}
    for product in products_data.get("results", []):
        product_id = product.get("productId")
        if product_id is None:
            continue
        product_to_url[product_id] = product.get("url", "")
        product_to_name[product_id] = product.get("name", "")

        card_number: str | None = None
        for ext in product.get("extendedData", []):
            if ext.get("name") == "Number":
                raw = ext.get("value", "")
                # Strip "/total" suffix (e.g. "139/195" → "139", "TG01/TG30" → "TG01")
                card_number = raw.split("/")[0].strip() if raw else None
                break

        if not card_number:
            card_number = _UNNUMBERED_PRODUCT_NUMBERS.get(product_id)

        if card_number:
            # Normalize numeric numbers to strip leading zeros so "001" == "1"
            # Alphanumeric numbers (TG01, GG01, SWSH001) are kept as-is
            if card_number.isdigit():
                card_number = str(int(card_number))
            product_to_number[product_id] = card_number
            number_to_names.setdefault(card_number, set()).add(_collision_name(product.get("name", "")))

    collision_numbers = {n for n, names in number_to_names.items() if len(names) > 1}
    return product_to_number, product_to_url, product_to_name, collision_numbers


def _has_variant_parenthetical(product_name: str) -> bool:
    """True when a product name carries a non-numeric parenthetical tag.

    "Lotad - 055/100 (EX Crystal Guardians Reverse Holofoil)" -> True.
    "Lotad" -> False. "Alolan Sandslash (16)" -> False: a bare number in parens
    is part of the card's identity, not a variant tag.
    """
    m = _VARIANT_PATTERN_RE.search(product_name)
    return bool(m) and not _CARD_NUMBER_RE.match(m.group(1).strip())


def _loses_to_base_sibling(
    subtype_key: str,
    pid: int | None,
    subtypes: dict[str, dict],
    product_to_name: dict[int, str],
) -> bool:
    """True when this product must yield an already-claimed subtype slot.

    Only a parenthesized duplicate yields, and only to a plain sibling that
    already holds the key — so ordering in the price feed cannot decide which
    price a finish shows.
    """
    held = subtypes.get(subtype_key)
    if held is None:
        return False
    if not _has_variant_parenthetical(product_to_name.get(pid, "")):
        return False
    return not _has_variant_parenthetical(product_to_name.get(held.get("product_id"), ""))


def _build_by_number(
    number_to_prices: dict[str, list[dict]],
    product_to_number: dict[int, str],
    product_to_name: dict[int, str],
    product_to_url: dict[int, str],
    mirror_is_pokeball: bool = False,
    variant_prefixes: bool = True,
) -> dict[str, dict]:
    """Aggregate prices per card number, disambiguating variant subtypes."""
    result: dict[str, dict] = {}
    for number, price_objs in number_to_prices.items():
        # Collect all productIds that share this card number
        pids_for_number = [pid for pid, n in product_to_number.items() if n == number]
        has_variants = len(pids_for_number) > 1

        # When a number has BOTH a normal product and a store-exclusive sibling
        # (e.g. "Pecharunt - 129" + "Pecharunt - 129 (Pokemon Center Exclusive)"),
        # split the exclusive into its own subtype key so it can't collide with
        # and overwrite the normal product's headline price/url. A lone
        # exclusive (no normal sibling) is left as a plain base product.
        exclusive_pids = (
            {pid for pid in pids_for_number if _store_exclusive_prefix(product_to_name.get(pid, ""))}
            if variant_prefixes
            else set()
        )
        split_exclusives = bool(exclusive_pids) and any(pid not in exclusive_pids for pid in pids_for_number)

        # Build subtypes dict with disambiguated keys when variants exist.
        # Base products (no parenthesized suffix) keep standard subtype names;
        # variant products get a prefix like "Poke Ball Holofoil".
        subtypes: dict[str, dict] = {}
        base_url: str = ""
        for p in price_objs:
            pid = p.get("productId")
            raw_subtype = p.get("subTypeName", "Unknown")

            store_prefix = _store_exclusive_prefix(product_to_name.get(pid, "")) if split_exclusives else None
            stamp_prefix = _stamp_prefix(product_to_name.get(pid, "")) if variant_prefixes else None
            variant_prefix = (
                _variant_prefix_for(product_to_name.get(pid, ""), mirror_is_pokeball) if variant_prefixes else None
            )
            if store_prefix:
                # Store-exclusive sibling: own subtype, never the headline url.
                subtype_key = f"{store_prefix} {raw_subtype}"
            elif stamp_prefix:
                # Prerelease / Prerelease Staff: always its own subtype, even when
                # every product for the number is a prerelease variant.
                subtype_key = f"{stamp_prefix} {raw_subtype}"
                if not has_variants:
                    base_url = product_to_url.get(pid, "")
            elif variant_prefix:
                subtype_key = f"{variant_prefix} {raw_subtype}"
                if not has_variants:
                    base_url = product_to_url.get(pid, "")
            else:
                subtype_key = raw_subtype
                if not _loses_to_base_sibling(subtype_key, pid, subtypes, product_to_name):
                    base_url = product_to_url.get(pid, "")

            # TCGPlayer sometimes carries a redundant duplicate product for a
            # finish the base product already sells ("Lotad - 055/100 (EX Crystal
            # Guardians Reverse Holofoil)" next to plain "Lotad", both listing a
            # "Reverse Holofoil" subtype). Both land on one key, so without a
            # deterministic rule the winner is whichever the price feed happened
            # to list last. The plain product wins.
            if _loses_to_base_sibling(subtype_key, pid, subtypes, product_to_name):
                continue

            subtypes[subtype_key] = {
                "market": p.get("marketPrice"),
                "low": p.get("lowPrice"),
                "mid": p.get("midPrice"),
                "high": p.get("highPrice"),
                "product_id": pid,
            }

        # Add variant products that exist on TCGPlayer but have no price data
        priced_pids = {p.get("productId") for p in price_objs}
        for pid in pids_for_number if variant_prefixes else ():
            if pid in priced_pids:
                continue
            store_prefix = _store_exclusive_prefix(product_to_name.get(pid, "")) if split_exclusives else None
            prefix = (
                store_prefix
                or _stamp_prefix(product_to_name.get(pid, ""))
                or _variant_prefix_for(product_to_name.get(pid, ""), mirror_is_pokeball)
            )
            if not prefix:
                continue
            subtype_key = f"{prefix} Holofoil"
            if subtype_key not in subtypes:
                subtypes[subtype_key] = {
                    "market": None,
                    "low": None,
                    "mid": None,
                    "high": None,
                    "product_id": pid,
                }

        if not base_url:
            # Never fall back to a store-exclusive product for the headline url.
            candidates = [pid for pid in pids_for_number if pid not in exclusive_pids] if split_exclusives else []
            candidates = candidates or pids_for_number
            first_pid = candidates[0] if candidates else None
            base_url = product_to_url.get(first_pid, "") if first_pid else ""

        best = _pick_best_price(subtypes)

        result[number] = {
            "market": best.get("market") if best else None,
            "low": best.get("low") if best else None,
            "mid": best.get("mid") if best else None,
            "high": best.get("high") if best else None,
            "url": base_url or None,
            "subtypes": subtypes,
        }
    return result


def _build_by_product(
    prices_by_pid: dict[int, list[dict]],
    product_to_number: dict[int, str],
    product_to_name: dict[int, str],
    product_to_url: dict[int, str],
    mirror_is_pokeball: bool = False,
    variant_prefixes: bool = True,
) -> dict[str, dict]:
    """Build one price entry per numbered product, keyed by str(productId).

    Each product keeps its own url and only its own subtypes, so distinct
    cards that happen to share a normalized number never contaminate each
    other (the bug that mis-assigned Rayquaza's URL to Meganium in ble/mcap).
    """
    result: dict[str, dict] = {}
    for pid in product_to_number:
        subtypes: dict[str, dict] = {}
        for p in prices_by_pid.get(pid, []):
            raw_subtype = p.get("subTypeName", "Unknown")
            variant_prefix = (
                _stamp_prefix(product_to_name.get(pid, ""))
                or _variant_prefix_for(product_to_name.get(pid, ""), mirror_is_pokeball)
                if variant_prefixes
                else None
            )
            subtype_key = f"{variant_prefix} {raw_subtype}" if variant_prefix else raw_subtype
            subtypes[subtype_key] = {
                "market": p.get("marketPrice"),
                "low": p.get("lowPrice"),
                "mid": p.get("midPrice"),
                "high": p.get("highPrice"),
                "product_id": pid,
            }
        best = _pick_best_price(subtypes)
        result[str(pid)] = {
            "market": best.get("market") if best else None,
            "low": best.get("low") if best else None,
            "mid": best.get("mid") if best else None,
            "high": best.get("high") if best else None,
            "url": product_to_url.get(pid, "") or None,
            "subtypes": subtypes,
        }
    return result


def _index_products_and_prices(products_data: dict, prices_data: dict, variant_prefixes: bool = True) -> SetPriceIndex:
    """Index a group's raw products + prices into a SetPriceIndex.

    ``variant_prefixes`` drives the Pokemon-specific product-name heuristics
    (Poke Ball / Master Ball patterns, prerelease stamps, store exclusives).
    Pass False for other games so their subtype keys stay verbatim — an MTG
    product named "Mirror Shield" must not acquire a Pokemon pattern prefix.
    """
    product_to_number, product_to_url, product_to_name, collision_numbers = _product_number_maps(products_data)

    number_to_prices: dict[str, list[dict]] = {}
    prices_by_pid: dict[int, list[dict]] = {}
    for price_obj in prices_data.get("results", []):
        product_id = price_obj.get("productId")
        if product_id not in product_to_number:
            continue
        number_to_prices.setdefault(product_to_number[product_id], []).append(price_obj)
        prices_by_pid.setdefault(product_id, []).append(price_obj)

    mirror_is_pokeball = variant_prefixes and _set_uses_mirror_foil_as_pokeball(list(product_to_name.values()))
    by_number = _build_by_number(
        number_to_prices, product_to_number, product_to_name, product_to_url, mirror_is_pokeball, variant_prefixes
    )
    by_product = _build_by_product(
        prices_by_pid, product_to_number, product_to_name, product_to_url, mirror_is_pokeball, variant_prefixes
    )
    return SetPriceIndex(by_number, by_product, collision_numbers)


def fetch_set_prices(group_id: int, category_id: int = POKEMON_CATEGORY_ID) -> dict[str, dict]:
    """
    Fetch all card prices for a TCGCSV group (set), keyed by card number.

    Returns a dict keyed by card number (e.g. "139") with price info:
        {
          "market": float | None,
          "low": float | None,
          "mid": float | None,
          "high": float | None,
          "url": str | None,
          "subtypes": {subTypeName: {market, low, mid, high}},
        }

    When multiple products share the same card number (e.g. Poke Ball and
    Master Ball pattern variants), their subtypes are disambiguated with a
    variant prefix so prices don't collide.  For collision-safe lookups in
    catch-all sets, use fetch_set_price_index().by_product instead.

    Products without a Number in extendedData (sealed products, code cards) are skipped.
    """
    return fetch_set_price_index(group_id, category_id).by_number


def fetch_set_price_index(
    group_id: int, category_id: int = POKEMON_CATEGORY_ID, variant_prefixes: bool = True
) -> SetPriceIndex:
    """Fetch a group's prices indexed by number, by productId, and collisions."""
    products_data = _get(f"{TCGCSV_BASE}/{category_id}/{group_id}/products")
    prices_data = _get(f"{TCGCSV_BASE}/{category_id}/{group_id}/prices")
    assert isinstance(products_data, dict)
    assert isinstance(prices_data, dict)
    idx = _index_products_and_prices(products_data, prices_data, variant_prefixes)
    logger.debug("Indexed prices for %d numbers in group %d", len(idx.by_number), group_id)
    return idx


def fetch_group_products(group_id: int, category_id: int = POKEMON_CATEGORY_ID) -> list[dict]:
    """Fetch all products for a TCGCSV group (set).

    Returns the raw product list from the API. Each product dict contains
    productId, name, url, imageUrl, and extendedData (with Number, Rarity,
    Card Type, etc.).
    """
    data = _get(f"{TCGCSV_BASE}/{category_id}/{group_id}/products")
    assert isinstance(data, dict)
    return data.get("results", [])
