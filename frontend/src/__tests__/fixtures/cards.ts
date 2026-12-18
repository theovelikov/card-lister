import type {
  Card,
  CardEntry,
  EbayExportSettings,
  EbayListingItem,
  FinishEstimate,
  IdentificationResponse,
  IdentificationResult,
  UploadSession,
} from "@/types";
import { DEFAULT_SETTINGS } from "@/types";

export function makeCard(overrides?: Partial<Card>): Card {
  return {
    id: "base1-25",
    name: "Pikachu",
    number: "25",
    set_id: "base1",
    set_name: "Base Set",
    set_series: "Base",
    set_printed_total: 102,
    rarity: "Common",
    supertype: "Pokemon",
    subtypes: ["Basic"],
    hp: "60",
    types: ["Lightning"],
    artist: "Mitsuhiro Arita",
    image_url_small: "https://images.pokemontcg.io/base1/25.png",
    image_url_large: "https://images.pokemontcg.io/base1/25_hires.png",
    language: "en",
    ...overrides,
  };
}

export function makeIdentificationResult(overrides?: Partial<IdentificationResult>): IdentificationResult {
  return {
    card: makeCard(),
    confidence: 95.0,
    phash_distance: 3,
    method: "phash",
    ...overrides,
  };
}

export function makeIdentificationResponse(overrides?: Partial<IdentificationResponse>): IdentificationResponse {
  return {
    top_match: makeIdentificationResult(),
    alternatives: [],
    needs_review: false,
    ...overrides,
  };
}

export function makeFinishEstimate(overrides?: Partial<FinishEstimate>): FinishEstimate {
  return {
    finish: "Normal",
    confidence: 87.5,
    candidates: ["Normal", "Reverse Holo"],
    scores: { Normal: 0.12, "Reverse Holo": 0.81 },
    metrics: {
      body_foil: 0.81,
      artwork_foil: 0.2,
      body_hue_dispersion: 0.7,
      artwork_hue_dispersion: 0.3,
      specular_frac: 0.04,
    },
    flags: [],
    version: 1,
    ...overrides,
  };
}

export function makeCardEntry(overrides?: Partial<CardEntry>): CardEntry {
  const file = new File([""], "test.jpg", { type: "image/jpeg" });
  return {
    id: "entry-1",
    file,
    preview: "data:image/jpeg;base64,mock",
    sessionId: "session-1",
    status: "identified",
    result: makeIdentificationResponse(),
    listing: makeListingItem(),
    ...overrides,
  };
}

export function makeListingItem(overrides?: Partial<EbayListingItem>): EbayListingItem {
  return {
    card: makeCard(),
    condition: "NM",
    condition_id: 3000,
    finish: "Normal",
    price: 1.99,
    quantity: 1,
    image_urls: [],
    entryIds: [],
    ...overrides,
  };
}

export function makeSettings(overrides?: Partial<EbayExportSettings>): EbayExportSettings {
  return {
    ...DEFAULT_SETTINGS,
    ...overrides,
  };
}

export function makeUploadSession(overrides?: Partial<UploadSession>): UploadSession {
  return {
    id: "session-1",
    name: "Test Session",
    createdAt: new Date().toISOString(),
    cardIds: ["entry-1"],
    mode: "front-only",
    ...overrides,
  };
}
