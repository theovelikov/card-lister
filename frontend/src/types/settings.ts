import type { Card } from "./card";

export interface StorageAssignment {
  locationLabel: string;
  position: number;
}

export interface ChaosSortSettings {
  enabled: boolean;
}

export const DEFAULT_CHAOS_SORT_SETTINGS: ChaosSortSettings = {
  enabled: false,
};

export function parseLocationInput(input: string): { label: string; startNumber: number } | null {
  const match = input.match(/^(.+?)\s*-\s*(\d+)$/);
  if (!match) return null;
  return { label: match[1].trim(), startNumber: parseInt(match[2], 10) };
}

/**
 * The one way a chaos-sort location is written as text — the location input,
 * the eBay/TCG custom label, tooltips.
 *
 * No spaces around the dash, so a location round-trips through
 * `parseLocationInput` unchanged in shape ("MTG1-3-1" → "MTG1-3-2") and matches
 * the labels the scan watcher derives from a subfolder called "MTG1-3".
 * Formatting this inline is what let the two ingest flows drift apart.
 */
export function formatLocation(label: string, number: number): string {
  return `${label}-${number}`;
}

export type ConditionOption = {
  label: string;
  id: number;
};

export const CONDITIONS: ConditionOption[] = [
  { label: "NM", id: 3000 },
  { label: "LP", id: 4000 },
  { label: "MP", id: 5000 },
  { label: "HP", id: 6000 },
  { label: "DMG", id: 7000 },
];

// Condition-based price multipliers. TCGplayer publishes a single (~Near-Mint)
// market price per finish; played conditions are estimated by scaling it down.
// Single source of truth — mirrored by the backend's
// price_enrichment.CONDITION_MULTIPLIERS. Used both to compute listing prices
// (computePrice) and to show condition-adjusted TCG prices on the Review page.
export const CONDITION_MULTIPLIERS: Record<string, number> = {
  NM: 1.0,
  LP: 0.85,
  MP: 0.7,
  HP: 0.55,
  DMG: 0.4,
};

export function conditionMultiplier(condition?: string): number {
  return CONDITION_MULTIPLIERS[condition ?? "NM"] ?? 1.0;
}

export const BASE_FINISHES: string[] = ["Holo", "Reverse Holo", "Normal"];

// Magic: The Gathering finish vocabulary (Scryfall nonfoil / foil / etched).
export const MTG_FINISHES: string[] = ["Non-Foil", "Foil", "Etched"];

// The canonical finish vocabulary. Keys mirror the backend CardPrices field
// names (backend/app/models/card.py: _SUBTYPE_TO_FIELD); values are the
// user-facing finish names. This doubles as the allowlist of "genuine"
// finishes (VALID_FINISHES) — anything not reachable here collapses to its
// base finish in getAvailableFinishes.
const _VARIANT_TO_FINISH: Record<string, string> = {
  normal: "Normal",
  holofoil: "Holo",
  reverse_holofoil: "Reverse Holo",
  first_edition_holofoil: "1st Edition Holo",
  first_edition_normal: "1st Edition Normal",
  // Bare TCGPlayer edition subtypes (WOTC-era commons/uncommons split on
  // edition, not foil). "1st Edition" normalizes to a digit-leading key.
  "1st_edition": "1st Edition",
  unlimited: "Unlimited",
  unlimited_holofoil: "Unlimited Holo",
  unlimited_normal: "Unlimited Normal",
  poke_ball_holofoil: "Poke Ball Holo",
  poke_ball_reverse_holofoil: "Poke Ball Reverse Holo",
  master_ball_holofoil: "Master Ball Holo",
  master_ball_reverse_holofoil: "Master Ball Reverse Holo",
  love_ball_holofoil: "Love Ball Holo",
  love_ball_reverse_holofoil: "Love Ball Reverse Holo",
  friend_ball_holofoil: "Friend Ball Holo",
  friend_ball_reverse_holofoil: "Friend Ball Reverse Holo",
  quick_ball_holofoil: "Quick Ball Holo",
  quick_ball_reverse_holofoil: "Quick Ball Reverse Holo",
  dusk_ball_holofoil: "Dusk Ball Holo",
  dusk_ball_reverse_holofoil: "Dusk Ball Reverse Holo",
  team_rocket_holofoil: "Team Rocket Holo",
  team_rocket_reverse_holofoil: "Team Rocket Reverse Holo",
  energy_symbol_holofoil: "Energy Symbol Holo",
  energy_symbol_reverse_holofoil: "Energy Symbol Reverse Holo",
  cracked_ice_holofoil: "Cracked Ice Holo",
  cracked_ice_reverse_holofoil: "Cracked Ice Reverse Holo",
  mirror_holofoil: "Mirror Holo",
  mirror_reverse_holofoil: "Mirror Reverse Holo",
  shiny_holofoil: "Shiny Holo",
  shiny_reverse_holofoil: "Shiny Reverse Holo",
  reverse_cosmos_holofoil: "Reverse Cosmos Holo",
  reverse_cosmos_reverse_holofoil: "Reverse Cosmos Reverse Holo",
  // MTG finishes (Scryfall usd_foil / usd_etched). "normal" already maps to
  // Pokemon "Normal"; MTG "Non-Foil" is handled via the explicit reverse entry
  // below so it resolves back to the shared "normal" price field.
  foil: "Foil",
  etched: "Etched",
  // Pokémon Center store-exclusive printing (e.g. SVP Pecharunt 129); surfaced
  // as a selectable finish only when the card also has a normal printing.
  pokemon_center_holofoil: "Pokemon Center Holo",
  pokemon_center_reverse_holofoil: "Pokemon Center Reverse Holo",
  // Legacy key from before _extract_variant_prefix stripped " Holo" suffix
  cosmos_holo_holofoil: "Cosmos Holo",
  // Canonical Cosmos keys (must come after legacy so reverse map picks these)
  cosmos_holofoil: "Cosmos Holo",
  cosmos_reverse_holofoil: "Cosmos Reverse Holo",
  // SV-era prerelease promos: separate TCGPlayer products that share the base
  // card's number (mirrors backend _SUBTYPE_TO_FIELD).
  prerelease_holofoil: "Prerelease Holo",
  prerelease_staff_holofoil: "Prerelease Staff Holo",
};

const _FINISH_TO_VARIANT: Record<string, string> = {};
for (const [k, v] of Object.entries(_VARIANT_TO_FINISH)) {
  _FINISH_TO_VARIANT[v] = k;
}
// MTG "Non-Foil" reuses the shared "normal" price field.
_FINISH_TO_VARIANT["Non-Foil"] = "normal";

export function variantKeyToFinish(key: string): string {
  if (key in _VARIANT_TO_FINISH) return _VARIANT_TO_FINISH[key];
  return key
    .split("_")
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ")
    .replace("Holofoil", "Holo");
}

export function finishToVariantKey(finish: string): string {
  if (finish in _FINISH_TO_VARIANT) return _FINISH_TO_VARIANT[finish];
  return finish
    .replace(/\bHolo\b(?!foil)/gi, "Holofoil")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_|_$/g, "");
}

const _STANDARD_FINISH_ORDER = ["Holo", "Reverse Holo", "Normal", "1st Edition Holo", "1st Edition Normal"];

// The set of genuine, user-facing finishes. Any tcgplayer_prices key whose
// finish is not in here is treated as junk (Unown letters, Ancient Traits like
// Omega/Alpha, World Championship player names, languages, store promos, card
// numbers, rarities like Full Art/Secret, …) and collapsed to its base finish.
const VALID_FINISHES = new Set<string>([...BASE_FINISHES, ...Object.values(_VARIANT_TO_FINISH)]);

// Reduce an unrecognized variant key to the base finish it is a printing of,
// by inspecting its trailing token. Returns null when no base finish can be
// determined (e.g. a bare "promo"/"staff" subtype), so the caller drops it and
// falls back to rarity-allowed finishes.
function baseFinishOf(variantKey: string): string | null {
  if (variantKey.endsWith("reverse_holofoil")) return "Reverse Holo";
  if (variantKey.endsWith("holofoil")) return "Holo";
  if (variantKey.endsWith("normal")) return "Normal";
  return null;
}

// Map a tcgplayer_prices key to the finish it should surface as: the canonical
// finish if recognized, otherwise the base finish it collapses to, otherwise null.
function normalizeFinish(variantKey: string): string | null {
  const finish = variantKeyToFinish(variantKey);
  if (VALID_FINISHES.has(finish)) return finish;
  return baseFinishOf(variantKey);
}

/**
 * Determine which finishes are available for a card by inspecting its
 * TCGCSV price data.  Standard finishes are filtered by rarity heuristics
 * and listed first; variant finishes (Poke Ball, Master Ball, etc.) are
 * appended afterwards.
 */
// MTG finishes come from the card's actual printings (Scryfall `finishes`) or,
// failing that, its priced variants — mapped to Non-Foil / Foil / Etched.
function getMtgFinishes(card: Card): string[] {
  const out: string[] = [];
  const add = (f: string) => {
    if (!out.includes(f)) out.push(f);
  };
  const prices = card.tcgplayer_prices;
  if (prices) {
    if (prices.normal?.market != null) add("Non-Foil");
    if (prices.foil?.market != null) add("Foil");
    if (prices.etched?.market != null) add("Etched");
  }
  if (out.length === 0 && card.finishes) {
    for (const f of card.finishes) {
      if (f === "nonfoil") add("Non-Foil");
      else if (f === "foil") add("Foil");
      else if (f === "etched") add("Etched");
    }
  }
  const result = out.length > 0 ? out : ["Non-Foil"];
  // Honor a foil finish detected from the card's ★ collector marker (carried on
  // `variant`) by making it the default selection.
  if (card.variant && result.includes(card.variant)) {
    return [card.variant, ...result.filter((f) => f !== card.variant)];
  }
  return result;
}

export function getAvailableFinishes(card: Card | undefined | null): string[] {
  if (card?.game === "mtg") return getMtgFinishes(card);

  const allowed = _allowedByRarity(card?.rarity);

  if (!card?.tcgplayer_prices) return allowed;

  const prices = card.tcgplayer_prices;
  const standardSet = new Set(_STANDARD_FINISH_ORDER);
  const allFinishes = Object.keys(prices)
    .filter((key) => {
      // A null entry is a declared-but-absent variant (the backend model always
      // emits every optional finish field), not a printing this card comes in.
      const price = prices[key];
      if (price == null) return false;
      if (price.market != null) return true;
      // An unpriced key still counts when it is a genuine variant — only the
      // standard finishes need a price to be offered.
      return !standardSet.has(variantKeyToFinish(key));
    })
    .map((key) => normalizeFinish(key))
    .filter((f): f is string => f !== null);

  if (allFinishes.length === 0) return allowed;
  const standard = _STANDARD_FINISH_ORDER.filter((f) => allFinishes.includes(f));
  const variants = [...new Set(allFinishes.filter((f) => !standardSet.has(f)))];

  const filteredStandard = standard.filter((f) => allowed.includes(f));
  const result = [...(filteredStandard.length > 0 ? filteredStandard : standard), ...variants];

  if (card?.supertype === "Energy") {
    const merged = new Set(result);
    for (const f of allowed) merged.add(f);
    return [...merged];
  }

  return result.length > 0 ? result : allowed;
}

const _HOLO_ONLY_RARITIES = /ultra|illustration|special|double|hyper|secret|full art|amazing|radiant|vstar|vmax|shiny/i;

function _allowedByRarity(rarity: string | undefined): string[] {
  if (!rarity) return [...BASE_FINISHES];
  const r = rarity.toLowerCase();
  if (r === "common" || r === "uncommon") return ["Normal", "Reverse Holo"];
  if (_HOLO_ONLY_RARITIES.test(r)) return ["Holo"];
  if (r.includes("holo")) return ["Holo", "Reverse Holo"];
  return [...BASE_FINISHES];
}
