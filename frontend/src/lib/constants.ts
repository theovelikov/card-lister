/**
 * Shared constants for the frontend application.
 * Centralizes magic numbers and configuration values that were
 * previously scattered across multiple files.
 */

// App metadata — sourced from package.json at build time
export const APP_VERSION: string = __APP_VERSION__;

// --- Card games ---
// The identification backend partitions its DB and phash indexes by `game`.
export const GAME_OPTIONS = [
  { value: "pokemon", label: "Pokémon" },
  { value: "mtg", label: "Magic" },
] as const;

export type GameId = (typeof GAME_OPTIONS)[number]["value"];

// Language choices per game. Pokemon supports the three we scrape; MTG mirrors
// the Scryfall printed-language set (each is its own `mtg:{lang}` phash tree).
export const POKEMON_LANGUAGE_OPTIONS = [
  { value: "en", label: "English" },
  { value: "ja", label: "Japanese" },
  { value: "ch", label: "Chinese" },
] as const;

export const MTG_LANGUAGE_OPTIONS = [
  { value: "en", label: "English" },
  { value: "ja", label: "Japanese" },
  { value: "de", label: "German" },
  { value: "fr", label: "French" },
  { value: "it", label: "Italian" },
  { value: "es", label: "Spanish" },
  { value: "pt", label: "Portuguese" },
  { value: "ko", label: "Korean" },
  { value: "ru", label: "Russian" },
  { value: "zhs", label: "Chinese (Simp.)" },
  { value: "zht", label: "Chinese (Trad.)" },
] as const;

export function languageOptionsForGame(game: string): readonly { value: string; label: string }[] {
  return game === "mtg" ? MTG_LANGUAGE_OPTIONS : POKEMON_LANGUAGE_OPTIONS;
}

/**
 * Languages selectable per card in Review. Wider than the scan options above:
 * only en/ja/ch have card DB rows, but a stray German or Spanish card still has
 * to be listable. Mirrors SELECTABLE_LANGUAGES in backend/app/services/languages.py.
 */
export const REVIEW_LANGUAGE_OPTIONS = [
  { value: "en", label: "English" },
  { value: "ja", label: "Japanese" },
  { value: "ch", label: "Chinese" },
  { value: "fr", label: "French" },
  { value: "de", label: "German" },
  { value: "it", label: "Italian" },
  { value: "ko", label: "Korean" },
  { value: "pt", label: "Portuguese" },
  { value: "ru", label: "Russian" },
  { value: "es", label: "Spanish" },
] as const;

/**
 * Title tags per language code, mirroring LANGUAGES in
 * backend/app/services/languages.py. These MUST agree with the backend: the
 * frontend renders the title preview, the backend publishes the real one.
 */
export const LANGUAGE_TAGS: Record<string, string> = {
  en: "",
  ja: "JPN",
  ch: "CHN",
  ko: "KOR",
  de: "GER",
  fr: "FRE",
  it: "ITA",
  es: "SPA",
  pt: "POR",
  ru: "RUS",
  zhs: "CHS",
  zht: "CHT",
};

/** Languages with their own TCGplayer SKU catalog; everything else prices off English. */
export const PRICED_LANGUAGES = new Set(["en", "ja"]);

/** Falls back to the game's first language when the current one isn't valid for it. */
export function defaultLanguageForGame(game: string): string {
  return languageOptionsForGame(game)[0].value;
}

/** Human label for a language code across all games (falls back to the raw code). */
export function languageLabel(lang: string): string {
  const all = [...POKEMON_LANGUAGE_OPTIONS, ...MTG_LANGUAGE_OPTIONS];
  return all.find((o) => o.value === lang)?.label ?? lang;
}

/** Human label for a game id (falls back to the raw id). */
export function gameLabel(game: string): string {
  return GAME_OPTIONS.find((o) => o.value === game)?.label ?? game;
}

// Card identification concurrency
export const IDENTIFICATION_CONCURRENCY = 6;

// Price enrichment
export const ENRICH_BATCH_SIZE = 10;
export const ENRICH_DELAY_MS = 5000;

// Rotate debounce (ms) — time to wait after last rotation before re-identifying
export const ROTATE_DEBOUNCE_MS = 1500;

// API batch sizes (different operations, different optimal sizes)
export const EBAY_PUBLISH_BATCH_SIZE = 25;
export const PRICE_ENRICH_BATCH_SIZE = 500;

// eBay price fetching
export const EBAY_PRICE_CONCURRENCY = 5;
export const EBAY_PRICE_CACHE_TTL_MS = 30 * 60 * 1000; // 30 minutes

// Marketplace seller/site URLs — used for "jump to site" links. eBay and
// TCGplayer point at the open-orders / awaiting-shipment fulfillment views.
export const MARKETPLACE_SITES: Record<string, string> = {
  ebay: "https://www.ebay.com/sh/ord/?filter=status:AWAITING_SHIPMENT",
  tcgplayer:
    "https://sellerportal.tcgplayer.com/orders?orderStatuses=Processing&orderStatuses=ReadyToShip&orderStatuses=Received&orderStatuses=Pulling&orderStatuses=ReadyForPickup&fulfillmentTypes=Normal&fulfillmentTypes=InStore&searchRange=LastThreeMonths&page=1&size=25&sortBy=orderStatus,asc&sortBy=orderDate,asc&qfid=Open+Orders",
};
