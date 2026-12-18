export interface CardPrice {
  low?: number;
  mid?: number;
  high?: number;
  market?: number;
  direct_low?: number;
  product_id?: number | null;
}

// A null value is a declared-but-absent variant: the backend's Pydantic
// CardPrices carries every optional finish field, so Pokemon cards serialize
// `foil`/`etched` as null (and vice versa for MTG). Treat null as "no such
// printing", never as a finish the card comes in.
export type CardPrices = Record<string, CardPrice | null>;

export interface Card {
  id: string;
  name: string;
  number: string;
  set_id: string;
  set_name: string;
  set_series?: string;
  set_printed_total?: number;
  set_ptcgo_code?: string;
  rarity?: string;
  supertype?: string;
  subtypes?: string[];
  hp?: string;
  types?: string[];
  artist?: string;
  flavor_text?: string;
  evolves_from?: string;
  image_url_small?: string;
  image_url_large?: string;
  phash?: string;
  tcgplayer_url?: string;
  tcgplayer_price_market?: number;
  tcgplayer_price_low?: number;
  tcgplayer_price_mid?: number;
  tcgplayer_price_high?: number;
  tcgplayer_prices?: CardPrices;
  national_pokedex_numbers?: number[];
  language?: string;
  name_en?: string;
  variant?: string;
  game?: string;
  finishes?: string[];
  collector_number_raw?: string;
  scryfall_id?: string;
  type_line?: string;
  physical_name?: string;
  physical_collector_number?: string;
  face_names?: string[];
  face_type_lines?: string[];
  face_collector_numbers?: string[];
  paired_card_id?: string;
  tcgplayer_product_id?: number;
  token_products?: Array<{
    product_id: number;
    physical_name: string;
    physical_collector_number: string;
    face_names: string[];
    face_type_lines: string[];
    face_collector_numbers: string[];
    paired_card_id: string;
    tcgplayer_url: string;
  }>;
}

export function displayName(c: Card): string {
  return c.physical_name || c.name_en || c.name;
}

export function cardNumber(c: Card): string {
  if (c.physical_collector_number) return c.physical_collector_number;
  return c.set_printed_total ? `${c.number}/${c.set_printed_total}` : c.number;
}

export function setCode(c: Card): string {
  return c.set_ptcgo_code || c.set_id;
}

export interface SetVerification {
  ocr_number: string | null;
  ocr_total: string | null;
  expected_number: string;
  expected_total: number | null;
  number_matches: boolean | null;
  total_matches: boolean | null;
  verified: boolean;
}

export interface IdentificationResult {
  card: Card;
  confidence: number;
  phash_distance: number;
  method: string;
  set_verification?: SetVerification;
}

// Card-condition grade codes (best → worst). Mirrors the backend condition
// estimator and CONDITIONS in types/settings.ts.
export type ConditionCode = "NM" | "LP" | "MP" | "HP" | "DMG";

export interface ConditionMetrics {
  edge_whitening: { top: number; right: number; bottom: number; left: number };
  corner_whitening: { tl: number; tr: number; br: number; bl: number };
  corners_worn: number;
  crease_score: number | null;
}

// Suggest-only condition estimate derived from the card's back scan. `score` is
// 0-100 (higher = worse). `flags` may include "sleeve_suspected",
// "extraction_fallback", "possible_crease", "low_quality".
export interface ConditionEstimate {
  condition: ConditionCode;
  score: number;
  metrics: ConditionMetrics;
  flags: string[];
  version: number;
}

// Foil/finish codes the front-scan estimator distinguishes. Mirrors the backend
// finish estimator; a strict subset of the finish vocabulary in types/settings.ts.
export type FinishCode = "Normal" | "Reverse Holo" | "Holo";

export interface FinishMetrics {
  body_foil: number;
  artwork_foil: number;
  body_hue_dispersion: number;
  artwork_hue_dispersion: number;
  specular_frac: number;
}

// Suggest-only finish estimate derived from the card's front scan. `confidence`
// is 0-100. `flags` may include "pattern_undecided", "reverse_family",
// "low_quality", "extraction_fallback".
export interface FinishEstimate {
  finish: FinishCode;
  confidence: number;
  candidates: string[];
  scores: Record<string, number>;
  metrics: FinishMetrics;
  flags: string[];
  version: number;
}

/**
 * `top_match.method` when the scan showed the back of a card rather than its
 * face. The backend refuses to identify these (a back matches whatever
 * reference image happens to look like one), so the row keeps its place in the
 * table and waits for the user to flip it.
 */
export const CARD_BACK_METHOD = "card_back";

/** Whether this identification was refused because the scan is a card back. */
export function isCardBack(result: IdentificationResponse | undefined): boolean {
  return result?.top_match?.method === CARD_BACK_METHOD;
}

export interface IdentificationResponse {
  top_match: IdentificationResult;
  alternatives: IdentificationResult[];
  needs_review: boolean;
  /** Clockwise correction required to make the submitted scan upright. */
  orientation_correction?: 0 | 90 | 180 | 270;
  condition_estimate?: ConditionEstimate;
  finish_estimate?: FinishEstimate;
}

export interface BatchIdentificationResponse {
  results: IdentificationResponse[];
}
