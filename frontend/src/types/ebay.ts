import type { Card } from "./card";
import type { StorageAssignment } from "./settings";

export interface ExistingListingMatch {
  ebay_item_id: string;
  price: number | null;
  title: string;
  quantity: number;
  finish?: string;
  condition?: string;
}

export interface EbayListingItem {
  card: Card;
  condition: string;
  condition_id: number;
  finish: string;
  price?: number;
  quantity: number;
  custom_title?: string;
  custom_label?: string;
  image_urls: string[];
  front_image_b64?: string;
  back_image_b64?: string;
  storage?: StorageAssignment;
  scheduled_upload_time?: string;
  ebay_published?: boolean;
  ebay_listing_id?: string;
  price_manually_set?: boolean;
  /** User explicitly set/accepted the condition — a trusted training label, not a scan-estimate echo */
  condition_manually_set?: boolean;
  /** User explicitly set/accepted the finish — a trusted training label, not a scan-estimate echo */
  finish_manually_set?: boolean;
  /**
   * Per-card language override set in Review. Undefined = inherit the session
   * language / matched card row. Wins over both (see effectiveLanguage).
   */
  language?: string;
  /** User explicitly set the language — distinguishes a real override from an inherited default */
  language_manually_set?: boolean;
  /**
   * Publish this card with the matched card's catalog art instead of its own
   * scans — for a glare-blown holo whose scan is worse than the stock picture.
   * ORs with the batch-wide "Catalog images" checkbox.
   */
  use_catalog_images?: boolean;
  existing_listing?: ExistingListingMatch;
  related_listings?: ExistingListingMatch[];
  /** Internal CardEntry IDs represented by this listing (for tracking which entries were published) */
  entryIds: string[];
  source_session_id?: string;
}

export interface EbayExportSettings {
  shipping_type: string;
  shipping_service: string;
  shipping_cost: number;
  returns_accepted: boolean;
  returns_within_days: number;
  default_condition: string;
  default_condition_id: number;
  default_finish: string;
  pricing_rule: string;
  pricing_adjustment: number;
  floor_price: number;
  round_to_99: boolean;
  title_template: string;
  fulfillment_policy_id?: string;
  payment_policy_id?: string;
  return_policy_id?: string;
  merchant_location_key?: string;
  item_location?: string;
  item_postal_code?: string;
}

export interface EbayPolicyItem {
  id: string;
  name: string;
  description: string;
}

export interface EbayBusinessPolicies {
  fulfillment_policies: EbayPolicyItem[];
  payment_policies: EbayPolicyItem[];
  return_policies: EbayPolicyItem[];
  inventory_locations: EbayPolicyItem[];
  fetched_at: number | null;
}

export interface EbayPriceResult {
  q: string;
  active_listings: number;
  active_low: number | null;
  active_median: number | null;
  active_high: number | null;
  sold_count: number;
  sold_low: number | null;
  sold_median: number | null;
  sold_avg: number | null;
  search_url: string;
  sold_url: string;
}

export interface EbayListing {
  title: string;
  price: number;
  shipping_cost: number | null;
  condition: string;
  image_url: string | null;
  item_url: string;
  seller_name: string | null;
  sold_date: string | null;
  listing_date: string | null;
}

export interface EbayListingsResult {
  listings: EbayListing[];
  api_available: boolean;
  search_url: string;
}

export interface EbayAuthStatus {
  connected: boolean;
  username?: string;
  expires_at?: string;
  token_lifetime?: number;
  expires_in_seconds?: number;
  has_refresh_token?: boolean;
  refresh_token_expires_at?: string;
  refresh_token_expires_in_seconds?: number;
  needs_sign_in?: boolean;
  message?: string;
  sandbox: boolean;
}

export const DEFAULT_SETTINGS: EbayExportSettings = {
  shipping_type: "Flat",
  shipping_service: "USPSFirstClass",
  shipping_cost: 1.0,
  returns_accepted: true,
  returns_within_days: 30,
  default_condition: "NM",
  default_condition_id: 3000,
  default_finish: "auto",
  pricing_rule: "market",
  pricing_adjustment: 0,
  floor_price: 0.99,
  round_to_99: true,
  title_template: "{brand} {name} {card_number} {set_name} {rarity} {finish} {condition} TCG",
};

const LEGACY_DEFAULT_TITLE_TEMPLATE = "Pokemon {name} {card_number} {set_name} {rarity} {finish} {condition} TCG";

export function withSettingsDefaults(saved: Partial<EbayExportSettings>): EbayExportSettings {
  const settings = { ...DEFAULT_SETTINGS, ...saved };
  if (settings.title_template === LEGACY_DEFAULT_TITLE_TEMPLATE) {
    settings.title_template = DEFAULT_SETTINGS.title_template;
  }
  settings.title_template = settings.title_template.replace(/\{number\}/g, "{card_number}");
  return settings;
}
