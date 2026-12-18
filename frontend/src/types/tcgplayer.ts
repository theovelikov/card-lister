export interface TcgplayerInventoryLocation {
  id: number;
  storage_location: string;
  status: "available" | "sold" | "shipped" | "pending_move";
  sold_at: string | null;
  order_id: string | null;
  // True when an original scanned photo exists for this slot (joined by the
  // SKU/storage-location convention). Served via /api/inventory/scan-preview.
  has_scan?: boolean;
}

export interface TcgplayerInventoryListing {
  tcgplayer_sku_id: string;
  card_name: string;
  set_name: string;
  card_number: string;
  condition: string;
  finish: string;
  locations: TcgplayerInventoryLocation[];
  available_count: number;
  sold_count: number;
  pending_count?: number;
}

export interface TcgplayerSectionChurnComponents {
  cheap: number;
  value: number;
  stale: number;
  sell_through: number;
}

export interface TcgplayerSectionChurn {
  section: string;
  total_cards: number;
  available: number;
  sold: number;
  pending: number;
  sell_through_pct: number;
  total_value: number;
  avg_price: number | null;
  median_price: number | null;
  cheap_count: number;
  cheap_pct: number | null;
  unpriced_count: number;
  oldest_created_at: string | null;
  newest_created_at: string | null;
  age_days: number;
  last_sold_at: string | null;
  days_since_last_sale: number | null;
  churn_score: number;
  score_components: TcgplayerSectionChurnComponents;
}

export interface TcgplayerSectionChurnResponse {
  threshold: number;
  generated_at: string;
  weights: TcgplayerSectionChurnComponents;
  summary: {
    section_count: number;
    total_available: number;
    total_value: number;
    cheap_available: number;
    unpriced_available: number;
  };
  sections: TcgplayerSectionChurn[];
}

export interface TcgplayerExport {
  id: number;
  session_id: string;
  exported_at: string;
  card_count: number;
  language: string;
}

export interface TcgplayerExportItem {
  id: number;
  export_id: number;
  inventory_id: number | null;
  tcgplayer_sku_id: string;
  card_name: string;
  set_name: string;
  card_number: string;
  condition: string;
  finish: string;
  quantity: number;
  price: number | null;
  storage_location: string;
}

export interface PullSheetOrder {
  order_id: string;
  qty: number;
}

export interface PullSheetItem {
  product_name: string;
  sku_id: string;
  condition: string;
  card_number: string;
  set_name: string;
  quantity: number;
  storage_locations: string[];
  matched_count: number;
  sold_count: number;
  orders: PullSheetOrder[];
  status: "matched" | "unmatched";
}

export interface PullSheetImportResult {
  orders_processed: number;
  items: PullSheetItem[];
  total_matched: number;
  total_unmatched: number;
  duplicate?: boolean;
  already_imported_order_ids?: string[];
  original_upload_id?: number;
}

export interface PullSheetUpload {
  id: number;
  imported_at: string;
  filename: string;
  card_count: number;
  total_matched: number;
  total_unmatched: number;
  order_ids: string[];
}
