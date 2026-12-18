import { matchesQuery, textField } from "@/lib/fuzzySearch";
import type { Card, CardEntry, ExportPlatform } from "@/types";
import { conditionMultiplier, displayName, finishToVariantKey } from "@/types";

export { formatScheduledTime, toDatetimeLocalValue } from "@/lib/format";
export { buildEbaySearchQuery, buildListingTitle, TITLE_MAX_LENGTH } from "@/lib/listingUtils";

export type SortKey =
  | "name"
  | "condition"
  | "finish"
  | "market_price"
  | "price"
  | "confidence"
  | "scheduled"
  | "qty"
  | "location";

export type { SortDir } from "@/hooks/useListSort";

export interface DisplayRow {
  representative: CardEntry;
  cardIds: string[];
  quantity: number;
}

export type ExportMode = ExportPlatform | "ebay-direct";

export function getVariantMarketPrice(card: Card, finish?: string): number | null {
  const variantKey = finish ? finishToVariantKey(finish) : undefined;
  const variant = variantKey ? card.tcgplayer_prices?.[variantKey] : undefined;
  return variant?.market ?? card.tcgplayer_price_market ?? null;
}

// TCGplayer link for the selected finish. Variants like Mirror Holo are
// separate TCGplayer products, so prefer the variant's product_id over the
// card's base tcgplayer_url.
export function getVariantTcgplayerUrl(card: Card, finish?: string): string | null {
  const variantKey = finish ? finishToVariantKey(finish) : undefined;
  const variant = variantKey ? card.tcgplayer_prices?.[variantKey] : undefined;
  if (variant?.product_id != null) return `https://www.tcgplayer.com/product/${variant.product_id}`;
  return card.tcgplayer_url ?? null;
}

// The TCGplayer market price scaled to the card's condition. TCGplayer publishes
// only a ~Near-Mint market price; played conditions are estimated by the shared
// condition multiplier (NM=1.0). This is the raw condition-adjusted market value,
// not the final listing price (no pricing adjustment / round-to-.99).
export function getConditionAdjustedPrice(card: Card, finish?: string, condition?: string): number | null {
  const mkt = getVariantMarketPrice(card, finish);
  return mkt == null ? null : +(mkt * conditionMultiplier(condition)).toFixed(2);
}

export function getSortValue(card: CardEntry, key: SortKey): string | number {
  const match = card.result?.top_match;
  const listing = card.listing;
  switch (key) {
    case "name":
      return match ? displayName(match.card) : "";
    case "condition":
      return listing?.condition ?? "";
    case "finish":
      return listing?.finish ?? "";
    case "market_price":
      return match ? (getConditionAdjustedPrice(match.card, listing?.finish, listing?.condition) ?? 0) : 0;
    case "price":
      return listing?.price ?? 0;
    case "confidence":
      return match?.confidence ?? 0;
    case "qty":
      return listing?.quantity ?? 0;
    case "scheduled":
      return listing?.scheduled_upload_time ?? "zzz";
    case "location":
      return card.storage ? `${card.storage.locationLabel}-${String(card.storage.position).padStart(6, "0")}` : "zzz";
  }
}

export function getDisplayRowSortValue(row: DisplayRow, key: SortKey): string | number {
  if (key === "qty") return row.quantity;
  return getSortValue(row.representative, key);
}

export function buildDisplayRows(cards: CardEntry[]): DisplayRow[] {
  return cards
    .filter((c) => c.result?.top_match && c.listing)
    .map((c) => ({ representative: c, cardIds: [c.id], quantity: 1 }));
}

/**
 * Exchange a card's two scans, for a card that went through the scanner the
 * wrong way up.
 *
 * Both preview URLs move, and so do the files behind them and the ingest
 * indices a later server-side re-ingest pairs on — leaving any of those behind
 * would put the card's two halves back out of step. A card with only a front
 * has nothing to exchange and comes back untouched.
 */
export function flipCardSides(card: CardEntry): CardEntry {
  if (!card.backPreview) return card;
  return {
    ...card,
    preview: card.backPreview,
    backPreview: card.preview,
    file: card.backFile ?? card.file,
    backFile: card.file,
    ingestFront: card.ingestBack,
    ingestBack: card.ingestFront,
  };
}

export function matchesTableSearch(card: CardEntry, query: string): boolean {
  if (!query) return true;
  const match = card.result?.top_match;
  if (!match) return false;
  const c = match.card;
  return matchesQuery(query, [textField(c.name), textField(c.name_en), textField(c.set_name)]);
}
