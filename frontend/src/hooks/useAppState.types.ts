import type { PriceData } from "@/lib/api";
import type {
  Card,
  CardEntry,
  CardPrices,
  ChaosSortSettings,
  EbayExportSettings,
  EbayListingItem,
  ExistingListingMatch,
  IdentificationResponse,
  SessionStatus,
  StorageAssignment,
  UploadMode,
  UploadSession,
} from "@/types";
import { CONDITION_MULTIPLIERS, CONDITIONS, finishToVariantKey, getAvailableFinishes } from "@/types";

export interface AppState {
  cards: CardEntry[];
  sessions: UploadSession[];
  uploadMode: UploadMode;
  settings: EbayExportSettings;
  selectedCardIds: Set<string>;
  activeSessionId: string | null;
  activeSessionName: string | null;
  activeSessionLanguage: string;
  activeSessionGame: string;
  /** Server ingest lifecycle of the active session; "ready" for everything else. */
  activeSessionStatus: SessionStatus;
  chaosSort: ChaosSortSettings;
}

export type Action =
  | { type: "ADD_CARDS"; cards: CardEntry[] }
  | { type: "UPDATE_CARD"; id: string; updates: Partial<CardEntry> }
  | { type: "REMOVE_CARD"; id: string }
  | { type: "CLEAR_CARDS" }
  | {
      type: "SET_IDENTIFICATION";
      id: string;
      result: IdentificationResponse;
    }
  | { type: "UPDATE_LISTING"; id: string; listing: Partial<EbayListingItem> }
  | { type: "UPDATE_SETTINGS"; settings: Partial<EbayExportSettings> }
  | { type: "TOGGLE_SELECT"; id: string }
  | { type: "SELECT_IDS"; ids: string[] }
  | { type: "DESELECT_IDS"; ids: string[] }
  | { type: "SELECT_ALL"; ids: string[] }
  | { type: "DESELECT_ALL" }
  | { type: "BULK_UPDATE_CONDITION"; condition: string; conditionId: number }
  | { type: "BULK_UPDATE_FINISH"; finish: string }
  | { type: "BULK_UPDATE_LANGUAGE"; language: string }
  | { type: "BULK_UPDATE_PRICE"; price: number; floor?: boolean }
  | { type: "SET_UPLOAD_MODE"; mode: UploadMode }
  | { type: "ADD_SESSION"; session: UploadSession }
  | { type: "UPDATE_SESSION"; sessionId: string; updates: Partial<UploadSession> }
  | { type: "RENAME_SESSION"; sessionId: string; name: string }
  | { type: "REMOVE_SESSION"; sessionId: string }
  | { type: "SELECT_SESSION"; sessionId: string }
  | { type: "DESELECT_SESSION"; sessionId: string }
  | {
      type: "LOAD_SESSION";
      sessionId: string;
      sessionName: string;
      cards: CardEntry[];
      sessions: UploadSession[];
      language?: string;
      status?: SessionStatus;
    }
  | { type: "MERGE_SESSION_CARDS"; sessionId: string; cards: CardEntry[]; status: SessionStatus }
  | { type: "SET_SESSION_ID"; sessionId: string }
  | { type: "ASSIGN_STORAGE"; id: string; storage: StorageAssignment }
  | { type: "SET_CHAOS_SORT_MODE"; enabled: boolean }
  | { type: "ENRICH_PRICES"; prices: Record<string, PriceData> }
  | { type: "BULK_UPDATE_SCHEDULE"; scheduledTime: string | undefined }
  | { type: "SET_SCHEDULE_INCREMENTAL"; startTime: string; intervalMinutes: number; cardIds: string[] }
  | { type: "MARK_PUBLISHED"; results: { entry_id: string; listing_id?: string }[] }
  | { type: "BULK_DELETE" }
  | { type: "BULK_CLEAR_SCHEDULE" }
  | { type: "BULK_RESET_PRICE" }
  | { type: "BULK_ADJUST_PRICE"; amount: number }
  | { type: "BULK_MARK_PUBLISHED"; published: boolean }
  | { type: "BULK_SET_CATALOG_IMAGES"; enabled: boolean }
  | { type: "BULK_ACCEPT_ESTIMATES" }
  | {
      type: "APPLY_EXISTING_LISTINGS";
      matches: Record<string, { exact_match?: ExistingListingMatch; related: ExistingListingMatch[] }>;
    };

// Map TCGCSV subtype names to snake_case variant keys (mirrors backend _SUBTYPE_TO_FIELD)
const _SUBTYPE_TO_VARIANT_KEY: Record<string, string> = {
  Normal: "normal",
  Holofoil: "holofoil",
  "Reverse Holofoil": "reverse_holofoil",
  "1st Edition Holofoil": "first_edition_holofoil",
  "1st Edition Normal": "first_edition_normal",
  "Poke Ball Holofoil": "poke_ball_holofoil",
  "Poke Ball Reverse Holofoil": "poke_ball_reverse_holofoil",
  "Master Ball Holofoil": "master_ball_holofoil",
  "Master Ball Reverse Holofoil": "master_ball_reverse_holofoil",
  "Cosmos Holofoil": "cosmos_holofoil",
  "Cosmos Reverse Holofoil": "cosmos_reverse_holofoil",
  "Prerelease Holofoil": "prerelease_holofoil",
  "Prerelease Staff Holofoil": "prerelease_staff_holofoil",
  // MTG finish subtypes (mirrors backend card.py _SUBTYPE_TO_FIELD). Without
  // these, "Non-Foil" snake-cased to a "non_foil" key that no finish resolves
  // to, so enrichment stripped Non-Foil from the row-level Finish dropdown.
  Foil: "foil",
  "Non-Foil": "normal",
  Nonfoil: "normal",
  Etched: "etched",
};

const _KNOWN_SUBTYPE_SUFFIXES = Object.keys(_SUBTYPE_TO_VARIANT_KEY).sort((a, b) => b.length - a.length);

const _JAPANESE_SUFFIX = "- Japanese";

// TCGCSV tags Japanese-set subtypes with a " - Japanese" suffix
// ("Master Ball Holofoil - Japanese"); the bare "- Japanese" is the Japanese
// Normal. Strip it so these resolve to the same variant key as their English
// counterparts instead of a separate, finish-less key (mirrors backend
// CardPrices.from_tcgcsv).
function _stripJapaneseSuffix(key: string): string {
  if (key.endsWith(_JAPANESE_SUFFIX)) {
    return key.slice(0, -_JAPANESE_SUFFIX.length).trim() || "Normal";
  }
  return key;
}

// Resolve a TCGCSV subtype name to a snake_case variant key. `known` is true when
// the name maps to a recognized finish; recognized names take precedence over
// snake_cased fall-through keys that resolve to the same field.
function _resolveSubtypeKey(rawKey: string): { field: string; known: boolean } {
  const key = _stripJapaneseSuffix(rawKey);
  if (key in _SUBTYPE_TO_VARIANT_KEY) return { field: _SUBTYPE_TO_VARIANT_KEY[key], known: true };
  for (const suffix of _KNOWN_SUBTYPE_SUFFIXES) {
    if (
      key.endsWith(suffix) &&
      key.length > suffix.length &&
      key[key.length - suffix.length - 1] === " " &&
      /^\d/.test(key)
    ) {
      return { field: _SUBTYPE_TO_VARIANT_KEY[suffix], known: true };
    }
  }
  return {
    field: key
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_|_$/g, ""),
    known: false,
  };
}

// Prefer an entry that actually carries a market price so a priced "… - Japanese"
// variant beats an empty base-finish stub, regardless of TCGCSV ordering (mirrors
// backend CardPrices._set). Both entries describe the same product, so the winner
// inherits the other's product_id when it lacks its own — the "… - Japanese"
// price rows never carry one.
function _setVariantPrice(result: CardPrices, field: string, price: CardPrice): void {
  const existing = result[field];
  if (existing == null) {
    result[field] = price;
  } else if (existing.market == null && price.market != null) {
    result[field] = { ...price, product_id: price.product_id ?? existing.product_id };
  } else if (existing.product_id == null && price.product_id != null) {
    result[field] = { ...existing, product_id: price.product_id };
  }
}

function buildCardPricesFromSubtypes(
  subtypes: Record<string, Record<string, number>> | null | undefined
): CardPrices | undefined {
  if (!subtypes) return undefined;
  const result: CardPrices = {};
  const known: [string, CardPrice][] = [];
  const deferred: [string, CardPrice][] = [];
  for (const [key, sub] of Object.entries(subtypes)) {
    if (!sub || typeof sub !== "object") continue;
    const price: CardPrice = {
      market: sub["market"],
      low: sub["low"],
      mid: sub["mid"],
      high: sub["high"],
      product_id: sub["product_id"],
    };
    const { field, known: isKnown } = _resolveSubtypeKey(key);
    (isKnown ? known : deferred).push([field, price]);
  }
  for (const [field, price] of known) _setVariantPrice(result, field, price);
  for (const [field, price] of deferred) _setVariantPrice(result, field, price);
  return Object.keys(result).length > 0 ? result : undefined;
}

function roundTo99(price: number): number {
  return +(Math.floor(price) + 0.99).toFixed(2);
}

export function computePrice(
  card: {
    tcgplayer_price_market?: number;
    tcgplayer_price_low?: number;
    tcgplayer_price_mid?: number;
    tcgplayer_price_high?: number;
    tcgplayer_prices?: CardPrices;
  },
  settings: EbayExportSettings,
  finish?: string,
  condition?: string
): number | null {
  const variantKey = finish ? finishToVariantKey(finish) : undefined;
  const variant = variantKey ? card.tcgplayer_prices?.[variantKey] : undefined;

  let base: number | null;

  if (settings.pricing_rule === "market") {
    base = variant?.market ?? card.tcgplayer_price_market ?? null;
  } else if (settings.pricing_rule === "low") {
    base = variant?.low ?? card.tcgplayer_price_low ?? null;
  } else if (settings.pricing_rule === "mid") {
    base = variant?.mid ?? card.tcgplayer_price_mid ?? null;
  } else if (settings.pricing_rule === "high") {
    base = variant?.high ?? card.tcgplayer_price_high ?? null;
  } else {
    base =
      variant?.market ??
      card.tcgplayer_price_market ??
      variant?.low ??
      card.tcgplayer_price_low ??
      variant?.mid ??
      card.tcgplayer_price_mid ??
      null;
  }

  if (base === null) return null;

  const multiplier = CONDITION_MULTIPLIERS[condition ?? "NM"] ?? 1.0;
  const adjusted = +(base * multiplier + settings.pricing_adjustment).toFixed(2);
  const floor = Math.max(0.01, settings.floor_price ?? 0);

  const result = base > floor ? adjusted : Math.max(floor, adjusted);
  return settings.round_to_99 ? roundTo99(result) : result;
}

export function applyPriceToCard(card: Card, price: PriceData): Card {
  return {
    ...card,
    tcgplayer_url: price.url ?? card.tcgplayer_url,
    tcgplayer_price_market: price.market ?? card.tcgplayer_price_market,
    tcgplayer_price_low: price.low ?? card.tcgplayer_price_low,
    tcgplayer_price_mid: price.mid ?? card.tcgplayer_price_mid,
    tcgplayer_price_high: price.high ?? card.tcgplayer_price_high,
    tcgplayer_prices: buildCardPricesFromSubtypes(price.prices) ?? card.tcgplayer_prices,
  };
}

export function guessFinish(card: Card): string {
  const available = getAvailableFinishes(card);

  const rarity = (card.rarity ?? "").toLowerCase();
  let preferred: string;
  if (rarity.includes("holo") && !rarity.includes("reverse")) {
    preferred = "Holo";
  } else if (rarity.includes("reverse")) {
    preferred = "Reverse Holo";
  } else if (rarity.includes("rare") || rarity.includes("ultra") || rarity.includes("secret")) {
    preferred = "Holo";
  } else {
    preferred = "Normal";
  }

  if (available.includes(preferred)) return preferred;
  return available[0] ?? "Normal";
}

export function createListingFromResult(result: IdentificationResponse, settings: EbayExportSettings): EbayListingItem {
  const card = result.top_match.card;
  const available = getAvailableFinishes(card);

  // Resolve the pre-filled finish. An explicit user default always wins. When the
  // default is "auto", prefer the suggest-only front-scan finish estimate if it
  // resolves to a finish this card actually offers; otherwise fall back to the
  // rarity-based guess.
  const isAutoFinish = !settings.default_finish || settings.default_finish === "auto";
  let preferred: string;
  if (!isAutoFinish) {
    preferred = settings.default_finish;
  } else if (result.finish_estimate && available.includes(result.finish_estimate.finish)) {
    preferred = result.finish_estimate.finish;
  } else {
    preferred = guessFinish(card);
  }
  const finish = available.includes(preferred) ? preferred : (available[0] ?? preferred);

  // Prefer the back-scan condition estimate (suggest-only) when it resolves to a
  // known condition; otherwise fall back to the user's default. The price must be
  // computed with the same condition that gets pre-filled so its multiplier applies.
  const estimated = result.condition_estimate
    ? CONDITIONS.find((c) => c.label === result.condition_estimate?.condition)
    : undefined;
  const condition = estimated?.label ?? settings.default_condition;
  const conditionId = estimated?.id ?? settings.default_condition_id;
  const price = computePrice(card, settings, finish, condition);

  return {
    card,
    condition,
    condition_id: conditionId,
    finish,
    price: price ?? undefined,
    quantity: 1,
    image_urls: [],
    entryIds: [],
  };
}

// CardPrice type used in buildCardPricesFromSubtypes — mirrors the pre-existing
// (untyped) usage that produced the TS2552 error in the original file.
type CardPrice = {
  market: number;
  low: number;
  mid: number;
  high: number;
  product_id?: number | null;
};
