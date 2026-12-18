from __future__ import annotations

import json
import logging
import re

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)


class CardPrice(BaseModel):
    low: float | None = None
    mid: float | None = None
    high: float | None = None
    market: float | None = None
    direct_low: float | None = None
    product_id: int | None = None


class CardPrices(BaseModel):
    model_config = ConfigDict(extra="allow")

    normal: CardPrice | None = None
    holofoil: CardPrice | None = None
    reverse_holofoil: CardPrice | None = None
    first_edition_holofoil: CardPrice | None = None
    first_edition_normal: CardPrice | None = None
    # MTG finishes (Scryfall usd_foil / usd_etched).
    foil: CardPrice | None = None
    etched: CardPrice | None = None

    @classmethod
    def from_tcgcsv(cls, raw: dict) -> CardPrices:
        """Create CardPrices from either TCGCSV subtype names or field names."""
        mapped: dict[str, CardPrice] = {}
        deferred: list[tuple[str, CardPrice]] = []

        def _set(field: str, price: CardPrice) -> None:
            # Prefer an entry that actually carries a market price so a priced
            # "… - Japanese" variant beats an empty base-finish stub (and vice
            # versa), regardless of the order TCGCSV lists them in. The two
            # entries describe the same product, so whichever wins inherits the
            # other's product_id when it lacks its own — the "… - Japanese"
            # price rows never carry one.
            existing = mapped.get(field)
            if existing is None:
                mapped[field] = price
            elif existing.market is None and price.market is not None:
                if price.product_id is None:
                    price.product_id = existing.product_id
                mapped[field] = price
            elif existing.product_id is None and price.product_id is not None:
                existing.product_id = price.product_id

        for key, value in raw.items():
            if not isinstance(value, dict):
                continue
            price = CardPrice(**value)
            # TCGCSV tags Japanese-set subtypes with a " - Japanese" suffix
            # ("Master Ball Holofoil - Japanese"); the bare "- Japanese" is the
            # Japanese Normal. Strip it so these resolve to the same field as
            # their English counterparts instead of a separate, finish-less key.
            name = key
            if name.endswith("- Japanese"):
                name = name[: -len("- Japanese")].strip() or "Normal"
            field = _SUBTYPE_TO_FIELD.get(name)
            if field:
                _set(field, price)
            else:
                base = _extract_base_subtype(name)
                if base:
                    deferred.append((base, price))
                else:
                    _set(_normalize_subtype(name), price)
        for field, price in deferred:
            _set(field, price)
        return cls(**mapped)


_SUBTYPE_TO_FIELD: dict[str, str] = {
    "Normal": "normal",
    "Holofoil": "holofoil",
    "Reverse Holofoil": "reverse_holofoil",
    "1st Edition Holofoil": "first_edition_holofoil",
    "1st Edition Normal": "first_edition_normal",
    "Poke Ball Holofoil": "poke_ball_holofoil",
    "Poke Ball Reverse Holofoil": "poke_ball_reverse_holofoil",
    "Master Ball Holofoil": "master_ball_holofoil",
    "Master Ball Reverse Holofoil": "master_ball_reverse_holofoil",
    "Cosmos Holofoil": "cosmos_holofoil",
    "Cosmos Reverse Holofoil": "cosmos_reverse_holofoil",
    "Cosmo Holofoil": "cosmos_holofoil",  # TCGPlayer typo variant
    "Cosmo Reverse Holofoil": "cosmos_reverse_holofoil",  # TCGPlayer typo variant
    "Cracked Ice Holofoil": "cracked_ice_holofoil",
    "Energy Symbol Holofoil": "energy_symbol_holofoil",
    "Energy Symbol Reverse Holofoil": "energy_symbol_reverse_holofoil",
    "Love Ball Holofoil": "love_ball_holofoil",
    "Love Ball Reverse Holofoil": "love_ball_reverse_holofoil",
    "Friend Ball Holofoil": "friend_ball_holofoil",
    "Friend Ball Reverse Holofoil": "friend_ball_reverse_holofoil",
    "Quick Ball Holofoil": "quick_ball_holofoil",
    "Quick Ball Reverse Holofoil": "quick_ball_reverse_holofoil",
    "Dusk Ball Holofoil": "dusk_ball_holofoil",
    "Dusk Ball Reverse Holofoil": "dusk_ball_reverse_holofoil",
    "Team Rocket Holofoil": "team_rocket_holofoil",
    "Team Rocket Reverse Holofoil": "team_rocket_reverse_holofoil",
    "Cracked Ice Reverse Holofoil": "cracked_ice_reverse_holofoil",
    "Mirror Holofoil": "mirror_holofoil",
    "Mirror Reverse Holofoil": "mirror_reverse_holofoil",
    "Shiny Holofoil": "shiny_holofoil",
    "Shiny Reverse Holofoil": "shiny_reverse_holofoil",
    "Reverse Cosmos Holofoil": "reverse_cosmos_holofoil",
    "Reverse Cosmos Reverse Holofoil": "reverse_cosmos_reverse_holofoil",
    # Pokémon Center store-exclusive printing of a card that also has a normal
    # promo (e.g. SVP Pecharunt 129). Kept as its own finish so the normal price
    # stays the headline while the (pricier) exclusive remains selectable.
    "Pokemon Center Holofoil": "pokemon_center_holofoil",
    "Pokemon Center Reverse Holofoil": "pokemon_center_reverse_holofoil",
    # Pokemon GO's peel-off Ditto chase cards ("Numel (Peelable Ditto)") are
    # separate TCGPlayer products that share the base card's number and list a
    # plain "Reverse Holofoil" subtype. Without their own prefix they overwrite
    # the base card's real reverse-holo price — a $0.33 common read as $13.78.
    "Peelable Ditto Holofoil": "peelable_ditto_holofoil",
    "Peelable Ditto Reverse Holofoil": "peelable_ditto_reverse_holofoil",
    # SV-era promos (and other prerelease distributions) ship as separate
    # TCGPlayer products — "… (Prerelease)" and the pricier "… (Prerelease)
    # [Staff]" — that share the base card's number. tcgcsv_api._stamp_prefix
    # disambiguates them into these subtypes so they stay distinct finishes
    # instead of colliding onto the plain "Holofoil" key.
    "Prerelease Holofoil": "prerelease_holofoil",
    "Prerelease Staff Holofoil": "prerelease_staff_holofoil",
    # Magic: The Gathering finish vocabulary. Scryfall exposes three finishes —
    # nonfoil / foil / etched — stored under these subtype names by the MTG card
    # DB builder so CardPrices/select_priced_variant resolve them.
    "Foil": "foil",
    "Non-Foil": "normal",
    "Nonfoil": "normal",
    "Etched": "etched",
}

_NORMALIZE_RE = re.compile(r"[^a-z0-9]+")

_KNOWN_SUBTYPE_SUFFIXES = sorted(_SUBTYPE_TO_FIELD.keys(), key=len, reverse=True)


def _variant_prefixes() -> frozenset[str]:
    """Variant-family prefixes (e.g. "Poke Ball", "Cosmos", "Mirror") derived
    from the known subtype names. Used to validate parenthetical variant tags in
    TCGPlayer product names so non-finish parentheticals (Unown letters, Ancient
    Trait tags like Omega/Alpha, World Championship player names, languages,
    store promos, …) are not mistaken for finishes.
    """
    prefixes: set[str] = set()
    for subtype in _SUBTYPE_TO_FIELD:
        for suffix in (" Reverse Holofoil", " Holofoil"):
            if subtype.endswith(suffix):
                prefix = subtype[: -len(suffix)]
                # "Prerelease"/"Prerelease Staff" are handled by the dedicated
                # tcgcsv_api._stamp_prefix (it must read the "[Staff]" tag that
                # sits outside the parens), so keep them out of the generic
                # parenthetical-variant validator.
                if prefix and prefix not in ("1st Edition", "Reverse", "Prerelease", "Prerelease Staff"):
                    prefixes.add(prefix)
                break
    return frozenset(prefixes)


# Includes the TCGPlayer "Cosmo" typo (normalized to "Cosmos" by callers).
KNOWN_VARIANT_PREFIXES: frozenset[str] = _variant_prefixes()


def _extract_base_subtype(name: str) -> str | None:
    """Extract a known base-finish suffix from a compound TCGCSV subtype name.

    TCGCSV sometimes prefixes subtype names with card numbers
    (e.g. "32 Delta Normal", "100 Full Art Holofoil").  Strip the
    prefix only when it starts with a digit — alphabetic prefixes like
    "Friend Ball" or "Energy Symbol" are real variant names and must be
    preserved.
    """
    for suffix in _KNOWN_SUBTYPE_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix) and name[-len(suffix) - 1] == " " and name[0].isdigit():
            return _SUBTYPE_TO_FIELD[suffix]
    return None


def _normalize_subtype(name: str) -> str:
    """Convert an arbitrary TCGCSV subtype name to a snake_case field key.

    Falls back to a generic normalizer for any subtype not in the explicit map.
    """
    return _NORMALIZE_RE.sub("_", name.lower()).strip("_")


_FINISH_TO_VARIANT: dict[str, str] = {
    "Normal": "normal",
    "Holo": "holofoil",
    "Reverse Holo": "reverse_holofoil",
    "1st Edition Holo": "first_edition_holofoil",
    "1st Edition Normal": "first_edition_normal",
    "Poke Ball Holo": "poke_ball_holofoil",
    "Poke Ball Reverse Holo": "poke_ball_reverse_holofoil",
    "Master Ball Holo": "master_ball_holofoil",
    "Master Ball Reverse Holo": "master_ball_reverse_holofoil",
    "Cosmos Holo": "cosmos_holofoil",
    "Cosmos Reverse Holo": "cosmos_reverse_holofoil",
    "Cracked Ice Holo": "cracked_ice_holofoil",
    "Energy Symbol Holo": "energy_symbol_holofoil",
    "Energy Symbol Reverse Holo": "energy_symbol_reverse_holofoil",
    "Love Ball Holo": "love_ball_holofoil",
    "Love Ball Reverse Holo": "love_ball_reverse_holofoil",
    "Friend Ball Holo": "friend_ball_holofoil",
    "Friend Ball Reverse Holo": "friend_ball_reverse_holofoil",
    "Quick Ball Holo": "quick_ball_holofoil",
    "Quick Ball Reverse Holo": "quick_ball_reverse_holofoil",
    "Dusk Ball Holo": "dusk_ball_holofoil",
    "Dusk Ball Reverse Holo": "dusk_ball_reverse_holofoil",
    "Team Rocket Holo": "team_rocket_holofoil",
    "Team Rocket Reverse Holo": "team_rocket_reverse_holofoil",
    "Cracked Ice Reverse Holo": "cracked_ice_reverse_holofoil",
    "Mirror Holo": "mirror_holofoil",
    "Mirror Reverse Holo": "mirror_reverse_holofoil",
    "Shiny Holo": "shiny_holofoil",
    "Shiny Reverse Holo": "shiny_reverse_holofoil",
    "Reverse Cosmos Holo": "reverse_cosmos_holofoil",
    "Reverse Cosmos Reverse Holo": "reverse_cosmos_reverse_holofoil",
    "Pokemon Center Holo": "pokemon_center_holofoil",
    "Pokemon Center Reverse Holo": "pokemon_center_reverse_holofoil",
    "Peelable Ditto Holo": "peelable_ditto_holofoil",
    "Peelable Ditto Reverse Holo": "peelable_ditto_reverse_holofoil",
    "Prerelease Holo": "prerelease_holofoil",
    "Prerelease Staff Holo": "prerelease_staff_holofoil",
    # MTG finishes (user-facing) → CardPrices field keys.
    "Foil": "foil",
    "Non-Foil": "normal",
    "Etched": "etched",
}


# eBay titles (and our own generated titles) sometimes use the concatenated
# spellings "Pokeball"/"Masterball"; normalize to the spaced TCGplayer form so
# they resolve to the poke_ball_/master_ball_ price fields instead of falling
# back to the cheap base-variant price.
_FINISH_NAME_ALIASES: dict[str, str] = {"pokeball": "Poke Ball", "masterball": "Master Ball"}


def finish_to_variant_key(finish: str) -> str:
    """Map a user-facing finish name to a CardPrices field key."""
    # Some eBay "Finish" item-specifics prepend the card number
    # ("036 Reverse Holo"); strip that stray leading number so the finish maps
    # to its base variant. "1st Edition …" is unaffected (no trailing space).
    finish = re.sub(r"^\d+\s+", "", finish)
    for one_word, spaced in _FINISH_NAME_ALIASES.items():
        finish = re.sub(rf"\b{one_word}\b", spaced, finish, flags=re.IGNORECASE)
    # TCGplayer's "Cosmo" typo (missing trailing 's'), incl. "Cosmo(s) Foil".
    finish = re.sub(r"\bCosmo\b", "Cosmos", finish)
    finish = re.sub(r"\bCosmos Foil\b", "Cosmos", finish)
    # Collapse a doubled finish word ("Cracked Ice Holo Holo" -> "Cracked Ice Holo").
    finish = re.sub(r"\b(Holo|Holofoil)(\s+\1\b)+", r"\1", finish)
    if finish in _FINISH_TO_VARIANT:
        return _FINISH_TO_VARIANT[finish]
    normalized = re.sub(r"\bHolo\b(?!foil)", "Holofoil", finish)
    return _normalize_subtype(normalized)


def finish_to_variant_keys(finish: str) -> list[str]:
    """Ordered candidate price-field keys for a finish: the exact variant first,
    then sensible fallbacks for foil-pattern names that TCGplayer does not price
    as a distinct product.

    - Cosmos / Cracked Ice / Mirror are whole-card "reverse holo" foil patterns;
      when the card has no distinct product for them the price lives on the
      reverse holofoil (commons/uncommons) or the main holofoil (rares).
    - A specific "{Type} Energy" reverse/holo is priced under the generic
      "Energy Symbol" subtype (the reverse-holo energy-symbol pattern).
    """
    primary = finish_to_variant_key(finish)
    keys = [primary]

    pattern = re.match(r"(cosmos|cosmo|cracked_ice|mirror)_(reverse_)?holofoil$", primary)
    if pattern:
        keys += ["reverse_holofoil"] if pattern.group(2) else ["reverse_holofoil", "holofoil"]

    energy = re.match(r".+_energy_(reverse_)?holofoil$", primary)
    if energy and not primary.startswith("energy_symbol"):
        rev = "reverse_" if energy.group(1) else ""
        keys += [f"energy_symbol_{rev}holofoil", f"{rev}holofoil"]

    seen: set[str] = set()
    return [k for k in keys if not (k in seen or seen.add(k))]


def select_priced_variant(prices: CardPrices | None, finish: str) -> CardPrice | None:
    """First candidate variant (exact, then foil-pattern fallbacks) that carries
    a market price. Used by price lookups so foil-pattern finishes resolve to the
    variant TCGplayer actually prices instead of the cheap base price."""
    if not finish or prices is None:
        return None
    for variant_key in finish_to_variant_keys(finish):
        variant = getattr(prices, variant_key, None)
        if variant is not None and variant.market is not None:
            return variant
    return None


class Card(BaseModel):
    id: str
    name: str
    number: str
    set_id: str
    set_name: str
    set_series: str | None = None
    set_printed_total: int | None = None
    rarity: str | None = None
    supertype: str | None = None
    subtypes: list[str] | None = None
    hp: str | None = None
    types: list[str] | None = None
    artist: str | None = None
    flavor_text: str | None = None
    evolves_from: str | None = None
    image_url_small: str | None = None
    image_url_large: str | None = None
    phash: str | None = None
    tcgplayer_url: str | None = None
    tcgplayer_price_market: float | None = None
    tcgplayer_price_low: float | None = None
    tcgplayer_price_mid: float | None = None
    tcgplayer_price_high: float | None = None
    tcgplayer_prices: CardPrices | None = None
    set_ptcgo_code: str | None = None
    national_pokedex_numbers: list[int] | None = None
    language: str = "en"
    name_en: str | None = None
    set_symbol_url: str | None = None
    variant: str | None = None
    set_release_date: str | None = None
    # Game partition ('pokemon' | 'mtg'). Defaults to 'pokemon' so existing
    # Pokemon rows and callers are unaffected.
    game: str = "pokemon"
    # MTG-specific fields (None for Pokemon cards).
    finishes: list[str] | None = None
    collector_number_raw: str | None = None
    frame: str | None = None
    border_color: str | None = None
    promo_types: list[str] | None = None
    layout: str | None = None
    illustration_id: str | None = None
    oracle_id: str | None = None
    scryfall_id: str | None = None
    type_line: str | None = None
    physical_name: str | None = None
    physical_collector_number: str | None = None
    face_names: list[str] | None = None
    face_type_lines: list[str] | None = None
    face_collector_numbers: list[str] | None = None
    paired_card_id: str | None = None
    token_products: list[dict] | None = None
    tcgplayer_product_id: int | None = None
    tcgplayer_etched_product_id: int | None = None

    @property
    def display_name(self) -> str:
        """English-preferred name for external listings (eBay, etc.)."""
        return self.physical_name or self.name_en or self.name or f"#{self.number}"

    @property
    def buylist_name(self) -> str:
        """Front-face name, for buylists that catalog a DFC by its front only.

        Card Kingdom carries double-faced cards but names them "Delver of
        Secrets", never "Delver of Secrets // Insectile Aberration" -- sending
        the combined name misses the entry for a card they do buy.
        """
        if self.layout in ("transform", "modal_dfc") and self.face_names:
            return self.face_names[0]
        return self.display_name

    @property
    def display_number(self) -> str:
        """Physical product number, retaining the scanned face number for OCR."""
        return self.physical_collector_number or self.number

    @property
    def display_set_name(self) -> str:
        """English-preferred set name for external listings."""
        return self.set_name

    @property
    def card_number(self) -> str:
        if self.set_printed_total:
            return f"{self.number}/{self.set_printed_total}"
        return self.number

    @property
    def set_code(self) -> str:
        return self.set_ptcgo_code or self.set_id

    @property
    def set_year(self) -> str:
        """4-digit release year from set_release_date (format "YYYY/MM/DD"), or "".

        A strong eBay search keyword for Pokemon singles ("1999 Charizard").
        """
        if not self.set_release_date:
            return ""
        m = re.search(r"\b(\d{4})\b", self.set_release_date)
        return m.group(1) if m else ""

    @classmethod
    def from_row(cls, row: dict) -> Card:
        subtypes = json.loads(row["subtypes"]) if row.get("subtypes") else None
        types = json.loads(row["types"]) if row.get("types") else None
        pokedex = json.loads(row["national_pokedex_numbers"]) if row.get("national_pokedex_numbers") else None
        finishes = json.loads(row["finishes_json"]) if row.get("finishes_json") else None
        promo_types = json.loads(row["promo_types_json"]) if row.get("promo_types_json") else None
        face_names = json.loads(row["face_names_json"]) if row.get("face_names_json") else None
        face_type_lines = json.loads(row["face_type_lines_json"]) if row.get("face_type_lines_json") else None
        face_numbers = (
            json.loads(row["face_collector_numbers_json"]) if row.get("face_collector_numbers_json") else None
        )
        token_products = json.loads(row["token_products_json"]) if row.get("token_products_json") else None
        prices = None
        if row.get("tcgplayer_prices_json"):
            try:
                prices = CardPrices.from_tcgcsv(json.loads(row["tcgplayer_prices_json"]))
            except Exception:
                logger.debug("Failed to parse tcgplayer_prices_json", exc_info=True)
                prices = None

        return cls(
            id=row["id"],
            name=row["name"],
            number=row["number"],
            set_id=row["set_id"],
            set_name=row["set_name"],
            set_series=row.get("set_series"),
            set_printed_total=row.get("set_printed_total"),
            set_ptcgo_code=row.get("set_ptcgo_code"),
            rarity=row.get("rarity"),
            supertype=row.get("supertype"),
            subtypes=subtypes,
            hp=row.get("hp"),
            types=types,
            artist=row.get("artist"),
            flavor_text=row.get("flavor_text"),
            evolves_from=row.get("evolves_from"),
            image_url_small=row.get("image_url_small"),
            image_url_large=row.get("image_url_large"),
            phash=row.get("phash"),
            tcgplayer_url=row.get("tcgplayer_url"),
            tcgplayer_price_market=row.get("tcgplayer_price_market"),
            tcgplayer_price_low=row.get("tcgplayer_price_low"),
            tcgplayer_price_mid=row.get("tcgplayer_price_mid"),
            tcgplayer_price_high=row.get("tcgplayer_price_high"),
            tcgplayer_prices=prices,
            national_pokedex_numbers=pokedex,
            language=row.get("language") or "en",
            name_en=row.get("name_en"),
            set_symbol_url=row.get("set_symbol_url"),
            variant=row.get("variant"),
            set_release_date=row.get("set_release_date"),
            game=row.get("game") or "pokemon",
            finishes=finishes,
            collector_number_raw=row.get("collector_number_raw"),
            frame=row.get("frame"),
            border_color=row.get("border_color"),
            promo_types=promo_types,
            layout=row.get("layout"),
            illustration_id=row.get("illustration_id"),
            oracle_id=row.get("oracle_id"),
            scryfall_id=row.get("scryfall_id"),
            type_line=row.get("type_line"),
            physical_name=row.get("physical_name"),
            physical_collector_number=row.get("physical_collector_number"),
            face_names=face_names,
            face_type_lines=face_type_lines,
            face_collector_numbers=face_numbers,
            paired_card_id=row.get("paired_card_id"),
            token_products=token_products,
            tcgplayer_product_id=row.get("tcgplayer_product_id"),
            tcgplayer_etched_product_id=row.get("tcgplayer_etched_product_id"),
        )


def get_tcgplayer_product_id(card: Card, finish: str) -> int | None:
    """Look up the TCGplayer product ID for a card's finish variant.

    Returns the product_id from the matching variant in tcgplayer_prices,
    or falls back to extracting it from tcgplayer_url.
    Returns None if neither source is available.
    """
    # Primary: variant-specific product_id from prices data
    if card.tcgplayer_prices and finish:
        variant_key = finish_to_variant_key(finish)
        variant: CardPrice | None = getattr(card.tcgplayer_prices, variant_key, None)
        if variant and variant.product_id is not None:
            return variant.product_id

    # MTG: dedicated TCGPlayer product-id columns (etched is a separate product).
    if card.game == "mtg":
        if finish and finish_to_variant_key(finish) == "etched" and card.tcgplayer_etched_product_id is not None:
            return card.tcgplayer_etched_product_id
        if card.tcgplayer_product_id is not None:
            return card.tcgplayer_product_id

    # Fallback: extract from tcgplayer_url (e.g. ".../product/12345/...")
    if card.tcgplayer_url:
        match = re.search(r"/product/(\d+)", card.tcgplayer_url)
        if match:
            return int(match.group(1))

    return None


class SetVerification(BaseModel):
    ocr_number: str | None = None
    ocr_total: str | None = None
    expected_number: str = ""
    expected_total: int | None = None
    number_matches: bool | None = None
    total_matches: bool | None = None
    verified: bool = True


class IdentificationResult(BaseModel):
    card: Card
    confidence: float = Field(ge=0.0, le=100.0)
    phash_distance: int
    method: str = "phash"
    set_verification: SetVerification | None = None


class ConditionMetrics(BaseModel):
    edge_whitening: dict[str, float] = {}  # {"top","right","bottom","left"} -> whitened ratio 0-1
    corner_whitening: dict[str, float] = {}  # {"tl","tr","br","bl"} -> largest-blob area ratio 0-1
    corners_worn: int = 0
    crease_score: float | None = None  # interior whitening-line elongation score; None when clean
    corner_notch: dict[str, float] | None = None  # {"tl",...} -> missing-blue blob thickness px vs 3-corner consensus
    border_scuff: dict[str, float] | None = None  # {"top",...} -> mottled-blue bright fraction within the border band
    border_lstd: float | None = (
        None  # mean L standard deviation of the border band (brightness mottling); higher = more wear
    )
    back_wear_prob: float | None = None  # learned back-wear model P(worn); None when the model file is absent


class ConditionEstimate(BaseModel):
    condition: str  # NM | LP | MP | HP | DMG
    score: float  # composite wear score 0-100, higher = worse
    metrics: ConditionMetrics
    flags: list[str] = []  # "extraction_fallback", "sleeve_suspected", "possible_crease", "low_quality"
    version: int = 1


class FinishMetrics(BaseModel):
    body_foil: float  # foil score 0-1 of the text/attack body probe (below the artwork)
    artwork_foil: float  # foil score 0-1 of the artwork/illustration window
    body_hue_dispersion: float  # saturation-weighted within-tile circular hue variance, body
    artwork_hue_dispersion: float  # saturation-weighted within-tile circular hue variance, artwork
    specular_frac: float  # fraction of tiles carrying a local specular glint (max over regions)


class FinishEstimate(BaseModel):
    finish: str  # "Normal" | "Reverse Holo" | "Holo"
    confidence: float  # 0-100, scaled winner-over-runner-up signature margin
    candidates: list[str]  # the finishes we chose among (from getAvailableFinishes)
    scores: dict[str, float]  # per-candidate signature score
    metrics: FinishMetrics
    flags: list[str] = []  # "reverse_family", "low_quality", "extraction_fallback", "pattern_undecided"
    version: int = 1


class IdentificationResponse(BaseModel):
    top_match: IdentificationResult
    alternatives: list[IdentificationResult] = []
    needs_review: bool = False
    condition_estimate: ConditionEstimate | None = None
    finish_estimate: FinishEstimate | None = None
    # Degrees the identifier rotated the input to land the match (0 or 180).
    # Ingest-time OCR orientation misses this on low-contrast reverse holos;
    # callers use it to re-orient the stored preview + front-derived estimates.
    orientation_correction: int = 0


class BatchIdentificationResponse(BaseModel):
    results: list[IdentificationResponse]


class StorageAssignment(BaseModel):
    locationLabel: str
    position: int
    locationId: str | None = None


class EbayListingItem(BaseModel):
    card: Card
    condition: str = "NM"
    condition_id: int = 4000
    finish: str = "Normal"
    price: float | None = None
    quantity: int = 1
    custom_title: str | None = None
    custom_label: str | None = None
    image_urls: list[str] = []
    front_image_b64: str | None = None
    back_image_b64: str | None = None
    storage: StorageAssignment | None = None
    scheduled_upload_time: str | None = None
    source_session_id: str | None = None
    # Per-card language override set in Review, for when a card of another
    # language ends up in a scan (or is a printing we don't have DB rows for at
    # all, e.g. German). None = inherit the session/DB language. Resolved through
    # ebay_export._effective_language, which gives this precedence over both.
    language: str | None = None
    # Per-card "publish the catalog art, not my scans" override set in Review —
    # for a glare-blown holo whose scan is worse than the stock picture. ORs with
    # the batch-wide flag passed to bulk_publish; applied by _with_catalog_images.
    use_catalog_images: bool = False


class EbayListing(BaseModel):
    """An individual eBay listing returned from the Browse/Finding API."""

    title: str
    price: float
    shipping_cost: float | None = None
    condition: str = ""
    image_url: str | None = None
    item_url: str = ""
    seller_name: str | None = None
    sold_date: str | None = None
    listing_date: str | None = None


class EbayExportSettings(BaseModel):
    shipping_type: str = "Flat"
    shipping_service: str = "USPSFirstClass"
    shipping_cost: float = 1.00
    returns_accepted: bool = True
    returns_within_days: int = 30
    default_condition: str = "NM"
    default_condition_id: int = 4000
    pricing_rule: str = "market"
    pricing_adjustment: float = 0.0
    floor_price: float = 0.99
    round_to_99: bool = True
    title_template: str = "{name} {card_number} {finish} {set_name} {year} {rarity} {condition} {brand} TCG"
    fulfillment_policy_id: str | None = None
    payment_policy_id: str | None = None
    return_policy_id: str | None = None
    merchant_location_key: str | None = None
