/** Card Kingdom buy offers on cards we already have listed on eBay. */

/** How Card Kingdom answered for one physical copy. */
export type CardkingdomStatus = "available" | "partial" | "not_buying" | "ambiguous" | "unmatched" | "non_english";

export interface CardkingdomOffer {
  /** The physical copy's slot ("MTG1-2-9") — the key every action addresses. */
  storage_location: string;
  item_id: string | null;
  card_id: string;
  card_name: string;
  set_name: string;
  card_number: string;
  finish: string;
  condition: string;
  image_url: string | null;

  ck_status: CardkingdomStatus;
  ck_match_method: string | null;
  /** Card Kingdom's published Near Mint cash price, before our condition. */
  ck_nm_buy_price: number | null;
  /** What they'd pay for this copy, after the condition schedule. */
  ck_cash: number | null;
  /** Non-empty when the printing is a variation their CSV importer can't name. */
  ck_variation: string;
  ck_product_url: string | null;
  ck_edition: string | null;

  market_price: number | null;
  tcgplayer_url: string | null;
  ebay_price: number | null;
  days_listed: number | null;
  views: number | null;
  watchers: number | null;
  queued: boolean;
}

export interface CardkingdomOfferScan {
  total_scanned: number;
  total_buying: number;
  total_unmatched: number;
  total_queued: number;
  ck_cash_total: number;
  market_total: number;
  catalog_created_at: string | null;
  scan_duration_seconds: number;
  scanned_at: number;
  scanned_at_iso: string;
  items: CardkingdomOffer[];
}

export type CardkingdomSellStatus = "awaiting_confirmation" | "completed" | "cancelled";

export interface CardkingdomSellOrder {
  order_id: string;
  status: CardkingdomSellStatus;
  storage_locations: string[];
  accepted_locations: string[] | null;
  csv_content: string;
  card_count: number;
  line_count: number;
  estimated_cash: number | null;
  estimated_market: number | null;
  takedown_json: { storage_location: string; ok: boolean; detail: string }[] | null;
  error: string | null;
  created_at: string;
  confirmed_at: string | null;
}

/** One card's verdict when an order is staged. */
export interface CardkingdomSellLine {
  storage_location: string;
  card_name?: string;
  set_name?: string;
  finish?: string;
  condition?: string;
  ck_status: CardkingdomStatus | "unavailable";
  ck_cash: number | null;
  ck_variation?: string;
}

export interface CardkingdomSellDraft {
  order: CardkingdomSellOrder;
  accepted: CardkingdomSellLine[];
  rejected: CardkingdomSellLine[];
}

export interface CardkingdomSellConfirmation {
  order: CardkingdomSellOrder;
  ended: number;
  failed: string[];
  queue_removed: number;
}
