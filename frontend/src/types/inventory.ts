// --- eBay Inventory Cache ---

export interface InventoryCacheItem {
  item_id: string;
  sku: string;
  title: string;
  price?: number;
  quantity: number;
  quantity_sold?: number;
  image_url?: string;
  image_urls?: string[];
  condition?: string;
  // Denormalized card facts present in the production cache JSON — used to show
  // condition/finish badges on move targets.
  resolved_condition?: string;
  aspects?: Record<string, string>;
}

export interface InventoryCacheMetadata {
  fetched_at: number;
  fetched_at_iso: string;
  total_items: number;
  total_from_api: number;
  total_pages: number;
  environment: string;
  fetch_duration_seconds: number;
}

export interface InventoryCacheResponse {
  metadata: InventoryCacheMetadata;
  total_items: number;
  is_stale: boolean;
  age_seconds: number;
  items?: InventoryCacheItem[];
}

export interface InventoryDuplicateGroup {
  title: string;
  count: number;
  items: { sku: string; item_id: string; quantity: number; price: number }[];
}

export interface InventoryDuplicatesResponse {
  total_duplicates: number;
  total_affected_items: number;
  is_stale: boolean;
  cache_fetched_at: string;
  groups: InventoryDuplicateGroup[];
}

// --- Local Inventory ---

export interface InventoryLocation {
  id: number;
  storage_location: string;
  status: "available" | "sold" | "shipped" | "ended";
  sold_at: string | null;
  shipped_at: string | null;
  order_id: string | null;
  // True when an original scanned photo exists for this slot (joined by the
  // SKU/storage-location convention). Served lazily via /api/inventory/scan-preview.
  has_scan?: boolean;
}

export interface InventoryListing {
  ebay_item_id: string | null;
  card_name: string;
  set_name: string;
  card_number: string;
  condition: string;
  finish: string;
  title?: string;
  price?: number;
  image_url?: string;
  image_urls?: string[];
  sku?: string;
  locations: InventoryLocation[];
  available_count: number;
  sold_count: number;
  shipped_count: number;
  sold_at?: string | null;
  supertype?: string | null;
  /** False when the listing is missing from the eBay cache, so price/title here are local. */
  active?: boolean;
  /**
   * The listing is missing from our cache but eBay's ActiveList still reports it
   * live — our sync lost it, the listing is fine. Distinct from an ended listing,
   * which the two used to be indistinguishable from.
   */
  sync_gap?: boolean;
  /** Price came from the last metrics/order snapshot, not from the current cache. */
  price_is_last_known?: boolean;
}

export interface InventoryStats {
  total: number;
  available: number;
  sold: number;
  shipped: number;
  ended?: number;
}

export interface ImportResult {
  status: string;
  imported: number;
  skipped: number;
  filtered: number;
  total_in_db: number;
}

// --- Combinable groups ---

export interface CombinableItem {
  item_id: string;
  sku: string;
  price: number;
  quantity: number;
  image_url?: string;
  title?: string;
  condition?: string;
}

export interface CombinableGroup {
  title: string;
  total_quantity: number;
  primary: CombinableItem;
  duplicates: CombinableItem[];
}

export interface FuzzyCombinableGroup {
  match_type: "internal" | "aspects" | "title_fuzzy";
  confidence?: "high" | "medium";
  titles: string[];
  total_quantity: number;
  primary: CombinableItem;
  duplicates: CombinableItem[];
}

export interface CombinableGroupsResponse {
  total_groups?: number;
  groups?: CombinableGroup[];
  total_fuzzy_groups?: number;
  fuzzy_groups?: FuzzyCombinableGroup[];
  hidden_count?: number;
}

export interface HiddenCombineItem {
  item_id: string;
  title: string;
  hidden_at: string;
}

export interface HiddenCombineResponse {
  items: HiddenCombineItem[];
  total: number;
}

export interface CombineResult {
  new_quantity: number;
  ended: number;
  already_sold?: string[];
}

// --- Listing Refresher ---

export interface StaleListingItem {
  item_id: string;
  sku: string;
  title: string;
  price?: number;
  quantity: number;
  quantity_sold: number;
  image_url?: string;
  start_time: string;
  age_days: number;
  aspects?: Record<string, string>;
  condition?: string;
  views?: number | null;
  watchers?: number | null;
}

export interface RefreshListingResult {
  item_id: string;
  // "skipped" = blocked by the dead-stock relist guard (has sales/traffic); the
  // reason is in `error`.
  status: "refreshed" | "skipped" | "error";
  new_item_id?: string;
  error?: string;
  phase?: "end" | "relist";
  ended_but_not_relisted?: boolean;
  unmigrated_rows?: number;
}

export interface RefreshListingsResult {
  total: number;
  refreshed: number;
  /** Blocked by the dead-stock relist guard (sales/traffic). */
  skipped: number;
  errors: number;
  ended_not_relisted: number;
  migration_warnings?: number;
  results: RefreshListingResult[];
}

export interface RefresherSettingsData {
  threshold_days: number;
  skip_with_sales: boolean;
  auto_refresh_enabled: boolean;
  /** Skip listings with more views than this (null disables the gate). */
  skip_views_over: number | null;
  /** Skip listings with more watchers than this (null disables the gate). */
  skip_watchers_over: number | null;
  /** @deprecated Retained for back-compat; the daily job now uses threshold_days. */
  reindex_threshold_days: number;
  /** @deprecated Retained for back-compat; the daily job now uses threshold_days. */
  refresh_threshold_days: number;
  /** Days a listing is skipped after being acted on. */
  cooldown_days: number;
}

/** Summary of the last automatic re-index run (from /refresher-status). */
export interface RefresherLastRun {
  ran_at: string;
  candidates: number;
  soft_reindexed: number;
  hard_refreshed: number;
  soft_errors: number;
  hard_errors: number;
  skipped_cooldown: number;
}

/** Result of POST /refresher/run-now (shape differs for dry-run vs live). */
export interface RefresherRunResult {
  dry_run: boolean;
  candidates: number;
  // dry-run fields
  soft?: number;
  hard?: number;
  // live fields
  soft_reindexed?: number;
  hard_refreshed?: number;
  soft_errors?: number;
  hard_errors?: number;
  skipped_cooldown: number;
}

// --- Price Audit ---

export interface PriceAuditItem {
  item_id: string;
  sku: string;
  title: string;
  image_url?: string;
  ebay_price: number;
  market_price: number | null;
  target_price: number | null;
  difference: number | null;
  needs_update: boolean;
  direction: "overpriced" | "underpriced" | "correct" | "unknown" | "graded_unpriced";
  card_id: string | null;
  card_name: string | null;
  set_name: string | null;
  tcgplayer_url: string | null;
  finish: string;
  condition: string;
  match_method: "sku" | "aspects" | "inventory" | "title_name_set" | "title" | "title_alias" | "fallback" | "unmatched";
  /** True for graded slabs (PSA/BGS/CGC), priced from eBay sold comps, not TCGplayer. */
  is_graded?: boolean;
  grading?: { company: string | null; grade: string | null } | null;
  price_source?: "tcgplayer" | "ebay_graded" | null;
}

export interface PriceAuditResponse {
  total_checked: number;
  total_flagged: number;
  total_overpriced: number;
  total_underpriced: number;
  total_correct: number;
  total_unmatched: number;
  total_graded?: number;
  total_graded_unpriced?: number;
  total_difference: number;
  /** Pricing adjustment ($ added to market) used for the target, from Settings. */
  pricing_adjustment?: number;
  /** Whether target prices were rounded up to .99, from Settings. */
  round_to_99?: boolean;
  scanned_at: number;
  scanned_at_iso: string;
  items: PriceAuditItem[];
}

export interface PriceAuditUpdateResult {
  total: number;
  updated: number;
  errors: number;
  results: { item_id: string; status: string; error?: string }[];
}

export interface HiddenAuditItem {
  item_id: string;
  title: string;
  hidden_at: string;
}

export interface HiddenAuditResponse {
  items: HiddenAuditItem[];
  total: number;
}

// --- Price Audit: automatic daily updates ---

/** Settings for the daily job that auto-applies the audit's flagged price gaps. */
export interface PriceAuditAutoSettings {
  /** Master switch for the daily ticker. */
  auto_update_enabled: boolean;
  /** Raise listings priced below target. */
  update_underpriced: boolean;
  /** Lower listings priced above target. */
  update_overpriced: boolean;
  /** Whether the change window is measured in dollars or percent of eBay price. */
  change_unit: "$" | "%";
  /** Only apply moves at/above this magnitude (null = open lower bound). */
  min_change: number | null;
  /** Only apply moves at/below this magnitude (null = open upper bound). */
  max_change: number | null;
}

/** A single listing the auto job would (or did) reprice. */
export interface PriceAuditAutoPlannedItem {
  item_id: string;
  title: string;
  ebay_price: number;
  target_price: number;
  /** difference = ebay - target; negative means the price is raised. */
  difference: number;
  direction: "underpriced" | "overpriced";
}

/** Result of POST /price-audit/auto/run-now (dry-run preview or live run). */
export interface PriceAuditAutoRunResult {
  dry_run: boolean;
  checked: number;
  underpriced: number;
  overpriced: number;
  /** Items passing the direction + magnitude filters. */
  planned: number;
  skipped_by_filter: number;
  /** sum(target - ebay) over planned items, in $ (can be negative). */
  net_change: number;
  items: PriceAuditAutoPlannedItem[];
  /** Present only on live runs (dry_run=false). */
  updated?: number;
  errors?: number;
}

/** Summary of the last automatic price-update run (from /price-audit/auto-status). */
export interface PriceAuditAutoLastRun {
  ran_at: string;
  checked: number;
  underpriced: number;
  overpriced: number;
  planned: number;
  skipped_by_filter: number;
  updated: number;
  errors: number;
  net_change: number;
}

// --- Listing Health ---

export interface HealthIssue {
  type:
    | "title_short"
    | "title_broken"
    | "title_weak"
    | "missing_specifics"
    | "single_photo"
    | "stale"
    | "aging"
    | "condition_mismatch";
  detail: string;
  severity: "low" | "medium" | "high";
}

export interface ListingHealthItem {
  item_id: string;
  sku: string;
  title: string;
  price?: number;
  quantity: number;
  image_url?: string;
  start_time: string;
  age_days: number;
  health_score: number;
  issues: HealthIssue[];
  card_id: string | null;
  card_name: string | null;
  set_name: string | null;
  match_method: string;
  finish: string;
  aspects_filled: number;
  aspects_expected: number;
  photo_count: number;
  has_fix_available: boolean;
}

export interface HealthAuditResponse {
  total_checked: number;
  avg_score: number;
  score_distribution: { excellent: number; good: number; fair: number; poor: number };
  total_fixable: number;
  scanned_at: number | null;
  items: ListingHealthItem[];
}

export interface HealthFixPreview {
  item_id: string;
  title_before: string;
  title_after: string | null;
  specifics_to_add: Record<string, string>;
  score_before: number;
  score_after: number;
  error?: string;
  // Accuracy-guard explanations ("Kept finish: Reverse Holo", "Condition unknown — omitted").
  notes?: string[];
}

export interface HealthApplyResult {
  total: number;
  applied: number;
  errors: number;
  results: { item_id: string; status: string; error?: string }[];
}

export interface HealthReindexResult {
  total: number;
  reindexed: number;
  /** Inventory-managed listings that can't be soft-reindexed (relist instead). */
  skipped: number;
  errors: number;
  results: { item_id: string; status: string; error?: string }[];
}

// --- Aspect Audit ---

export interface AspectMismatch {
  item_id: string;
  title: string;
  image_url: string | null;
  image_urls: string[];
  current_aspects: Record<string, string>;
  title_name: string | null;
  title_num: string | null;
  title_condition: string | null;
  suggested_card_id: string | null;
  suggested_card_name: string | null;
  suggested_set_name: string | null;
  suggested_aspects: Record<string, string> | null;
  suggested_title: string | null;
  inverted_title: string | null;
  mismatch_type: "name" | "number" | "both" | "condition" | "set" | "finish" | "language";
  db_verdict?: "title" | "aspects" | null;
}

export interface AspectAuditResponse {
  total_checked: number;
  total_mismatched: number;
  scanned_at: number | null;
  items: AspectMismatch[];
}

export interface AspectApplyResult {
  total: number;
  applied: number;
  errors: number;
  results: { item_id: string; status: string; error?: string }[];
}

export interface HealthSettingsData {
  optimize_threshold_days: number;
  reindex_threshold_days: number;
  refresh_threshold_days: number;
  min_score_threshold: number;
}

// --- Performance analytics ---

export type DiagnosisCode =
  | "VISIBILITY_PROBLEM"
  | "CLICK_PROBLEM"
  | "CONVERSION_PROBLEM"
  | "WATCHER_NO_BUY"
  | "STALE" // dead stock (Store Insights aging panel) — not a funnel diagnosis
  | "HEALTHY"
  | "NO_DATA";

export type RecommendedAction = "reindex" | "optimize" | "drop_price" | "send_offer" | "none";
// Row-level action the UI can dispatch — the recommended ones plus "relist",
// which the row substitutes for "reindex" on inventory-managed dead stock.
export type RowAction = RecommendedAction | "relist";

export interface PortfolioKpis {
  total_sales: number;
  revenue: number;
  avg_sell_through: number; // 0..1, monthly-normalized so 30d/90d/1y compare
  avg_days_to_sell: number | null; // null when no sales in window
  portfolio_ctr: number; // percent
  portfolio_conversion: number; // percent
  days: number;
}

export interface SalesTimePoint {
  date: string;
  revenue: number;
  units: number;
  orders: number;
}

export interface ConversionFunnel {
  impressions: number;
  views: number;
  sales: number;
  ctr: number;
  conversion: number;
  has_data: boolean;
  days: number;
}

export interface DistributionBucket {
  label: string;
  count: number;
}

export interface DaysToSellData {
  distribution: DistributionBucket[];
  median: number | null;
  mean: number | null;
  sample: number;
}

export interface SellThroughData {
  sold: number;
  active: number;
  sell_through_rate: number;
  days: number;
}

export interface SegmentRow {
  key: string;
  active: number;
  units_sold: number;
  revenue: number;
  sell_through: number;
}

export interface BestTimeCell {
  dow: number;
  hour: number;
  sales: number;
}

export interface ListingDiagnosis {
  item_id: string;
  card_name: string | null;
  title?: string | null; // eBay listing title — fallback label for unmatched listings (lots/sealed/graded)
  set_name: string | null;
  image_url?: string | null;
  price?: number | null;
  health_score?: number;
  performance_score?: number | null;
  impressions?: number | null;
  views?: number | null;
  ctr?: number | null;
  conversion?: number | null;
  watchers?: number | null;
  diagnosis: DiagnosisCode;
  severity?: number; // money-at-stake × evidence strength — server-side ranking key
  age_days?: number | null;
  recommended_action: RecommendedAction;
  action_detail?: string | null;
  suggested_price?: number | null;
  suggested_discount_pct?: number | null;
  price_target?: number | null;
  pct_vs_market?: number | null; // asking price vs market target, percent (+over / -under)
  missing_specifics?: number | null;
  // Refresh disposition (from the listing-channel + dead-stock relist guard):
  // inventory-managed listings can't be soft-reindexed → relist; a relist is
  // only allowed for dead stock, else `relist_block_reason` says why.
  inventory_managed?: boolean;
  relist_eligible?: boolean;
  relist_block_reason?: string | null;
}

export interface FeesSummary {
  has_data: boolean;
  orders_total?: number;
  orders_covered?: number;
  gross_revenue?: number;
  total_fees?: number;
  shipping_cost?: number;
  refunds?: number;
  net_proceeds?: number;
  net_margin?: number | null;
  breakdown?: { fee_type: string; amount: number }[];
}

/** Window-dependent slice, precomputed per range (30/90/365) so the range
 * selector switches instantly client-side with no refetch. */
export interface WindowMetrics {
  kpis: PortfolioKpis;
  funnel: ConversionFunnel;
  sell_through: SellThroughData;
  timeseries: SalesTimePoint[];
  segments: { set: SegmentRow[]; condition: SegmentRow[]; price_band: SegmentRow[] };
  fees?: FeesSummary;
  slow_day?: SlowDayInsights;
  ads?: AdPerformance;
}

// --- Store Insights (slow days, aging, pricing, action effectiveness) ---

export interface SlowDayDow {
  dow: number; // 0=Monday … 6=Sunday
  name: string;
  revenue: number;
  units: number;
  rev_per_day: number; // revenue / occurrences of this weekday in the window
  index: number; // rev_per_day / all-day average; < 0.75 = slow day
}

export interface SlowDayInsights {
  days: number;
  timezone: string;
  by_dow: SlowDayDow[];
  weekday_avg: number;
  weekend_avg: number;
  slow_days: number[];
  weekly: { week: string; weekday_revenue: number; weekend_revenue: number }[];
  has_data: boolean;
}

export interface WowDeltas {
  current: Record<string, number | null>;
  previous: Record<string, number | null>;
  delta_pct: Record<string, number | null>;
  has_data: boolean;
}

export interface SalesCadenceDay {
  date: string; // YYYY-MM-DD
  dow: number; // 0=Monday … 6=Sunday
  name: string; // short weekday name (e.g. "Tue")
  orders: number;
  revenue: number;
  prev_orders: number; // same weekday, one week earlier
  delta_pct: number | null; // vs prev_orders (null when prev was 0)
  partial: boolean; // true for today (incomplete day)
}

export interface SalesCadenceWeek {
  week: string; // ISO week label, e.g. "2026-W26"
  week_start: string; // Monday, YYYY-MM-DD
  orders: number;
  units: number;
  revenue: number;
  prev_orders: number; // prior week, same elapsed-days window when partial
  delta_pct: number | null;
  partial: boolean; // current (in-progress) week
  days: number; // elapsed days counted (7 for full weeks)
}

// Short-horizon momentum: same-weekday-vs-last-week and week-over-week order
// totals — the swings the long-window charts smooth away.
export interface SalesCadence {
  timezone: string;
  today: string;
  daily: SalesCadenceDay[];
  weekly: SalesCadenceWeek[];
  has_data: boolean;
}

// Relist-exoneration figure: how many reindexed listings ever sold (a low share
// clears relisting as a cause of a sales drop).
export interface RelistCheck {
  reindexed: number;
  sold: number;
  sold_pct: number;
  has_data: boolean;
}

export interface AgingBucket {
  label: string;
  count: number;
  value: number; // $ tied up (price × qty)
}

export interface AgingData {
  buckets: AgingBucket[];
  dead_stock: ListingDiagnosis[];
  dead_stock_count: number;
  dead_stock_value: number;
  unknown_age_count: number;
  has_data: boolean;
}

export interface PricingRollup {
  available: boolean;
  overpriced_count?: number;
  underpriced_count?: number;
  total_over_market?: number;
  avg_pct_over?: number;
  overlap_with_stale?: number;
  scanned_at?: number | null;
  stale?: boolean;
}

export interface SoldVsMarketSegment {
  dimension: "set" | "graded" | "price_band";
  key: string;
  n: number;
  n_exact: number; // sales backed by an at-sale (non-proxy) market snapshot
  median_premium_pct: number; // from exact rows; falls back to proxy only when estimated
  proxy_share: number; // 0..1 — share backfilled from today's market, not at-sale
  estimated: boolean; // true when the median rests entirely on proxy snapshots
  signal: "sells_above_market" | "sells_below_market" | null;
}

export interface SoldVsMarketData {
  days: number;
  segments: SoldVsMarketSegment[];
  overall_median_premium_pct: number; // from exact rows when available
  overall_estimated: boolean; // true when no exact snapshots back the headline
  median_vs_target_pct?: number | null; // realized vs the app's own target price (all cards)
  covered: number;
  exact_covered?: number; // sales with an at-sale snapshot
  floor_excluded?: number; // sub-$1-market cards excluded (eBay floor distorts premium)
  proxy_share: number;
  has_data: boolean;
}

export interface ActionEffectivenessRow {
  action: string;
  attempts: number;
  wins: number;
  win_rate: number; // 0..1
  baseline: number; // 0..1 — chance the listing sells in-window anyway
  lift: number;
  revenue_recovered: number;
  median_days_to_sale: number | null;
  avg_discount_pct: number | null;
  window_days: number;
  small_sample: boolean;
}

export interface ActionEffectivenessData {
  actions: ActionEffectivenessRow[];
  coverage_start: string | null;
  baseline_daily_rate: number;
  has_data: boolean;
}

export type SlowDayLever = Exclude<RecommendedAction, "none"> | "ad_boost" | "markdown";

export interface SlowDayRecommendation {
  id: string;
  title: string;
  detail: string;
  action: SlowDayLever | null; // null = informational
  enabled: boolean;
  count: number;
  items: ListingDiagnosis[];
}

export interface MarketBackfillResult {
  stamped: number;
  from_audit: number;
  from_card_match: number;
  unresolved: number;
}

// --- Promoted Listings / markdown sales (Marketing API) ---

export interface AdCampaign {
  campaign_id: string;
  name: string;
  status: string;
  funding_model: string | null;
  bid_percentage: string | null;
  supports_listing_rates: boolean;
}

export interface AdSyncResult {
  rows: number;
  from: string;
  to: string;
}

export interface AdBoostResult {
  campaign_id: string;
  boosted: number;
  errors: Record<string, string>;
}

export interface MarkdownPromotion {
  promotion_id: string;
  name: string;
  status: string;
  start_date: string;
  end_date: string;
}

export interface AdPerformance {
  has_data: boolean;
  days: number;
  spend?: number;
  clicks?: number;
  impressions?: number;
  ad_sales?: number;
  ad_revenue?: number;
  roas?: number | null;
  ad_share_of_revenue?: number | null;
  daily?: { date: string; spend: number; sale_amount: number }[];
  latest_date?: string | null;
}

export interface AdListingRow {
  item_id: string;
  title?: string | null;
  card_name?: string | null;
  image_url?: string | null;
  price?: number | null;
  spend: number;
  ad_revenue: number;
  ad_sales: number;
  clicks: number;
  impressions: number;
  roas: number | null;
  ad_fee_pct_of_sale: number | null;
}

export interface AdListingRoi {
  has_data: boolean;
  listings: AdListingRow[];
  as_of?: string | null;
}

/** One day of account-wide organic traffic (the __ACCOUNT__ series). */
export interface AccountTrendPoint {
  date: string;
  impressions: number; // organic search/total impressions
  impressions_search: number;
  views: number;
  ctr: number | null; // percent
  conversion: number | null; // percent
  sold: number;
}

/** One day of promoted (paid) impressions, from ad_metrics_daily. */
export interface PromotedTrendPoint {
  date: string;
  impressions: number;
  clicks?: number; // promoted views (older cached payloads predate it)
}

// --- Events / alerts / ad health (chart annotations + slump attribution) ---

export type PerformanceEventType =
  | "ad_rate_change" // Promoted Listings rate changed (campaign_watch or user-confirmed)
  | "campaign_status" // campaign RUNNING/PAUSED/ENDED transition
  | "campaign_added"
  | "campaign_removed"
  | "mass_action" // bulk reindex/relist/optimize day
  | "price_drop_wave" // bulk price-drop day
  | "ad_boost" // app-made per-listing rate boosts
  | "ad_sync_gap" // hole in the promoted daily series (span event)
  | "sync_gap"; // hole in the traffic daily series (span event)

export type EventSeverity = "info" | "warning" | "critical";

export interface PerformanceEvent {
  id: string; // stable key, e.g. "ad_rate_change:150000000001:2026-06-09"
  date: string; // YYYY-MM-DD (start date for spans)
  end_date?: string | null; // set for span events; null = ongoing
  type: PerformanceEventType;
  label: string; // short marker text: "Ad rate → 3%", "1,778 re-indexed"
  detail?: Record<string, unknown> | null;
  severity: EventSeverity;
  source?: string;
}

export interface AdRateChange {
  date: string;
  campaign_id: string | null;
  campaign_name?: string | null;
  from_rate: number | null; // percent; null = first observation
  to_rate: number | null;
}

export interface AdHealthCampaign {
  campaign_id: string;
  name: string | null;
  status: string | null; // RUNNING | PAUSED | ENDED ...
  funding_model: string | null;
  ad_rate: number | null; // current campaign bid percentage
}

export interface AdHealth {
  has_data: boolean;
  last_sync_at: number | null; // unix seconds (matches computed_at)
  last_sync_status: "ok" | "error" | "never";
  last_error?: string | null;
  ads_through?: string | null; // latest account-series ad date
  stale_days?: number | null;
  campaigns: AdHealthCampaign[];
  rate_history: AdRateChange[]; // newest first
}

export interface SlumpAlertCause {
  event_id: string; // ref into PerformanceDashboard.events
  label: string;
  confidence: "likely" | "possible";
}

export interface SlumpAlert {
  id: string;
  metric: "views" | "impressions" | "ctr" | "conversion" | "orders" | "sales" | "revenue";
  change_pct: number; // e.g. -46
  started: string | null; // YYYY-MM-DD
  methodology: "same_weekday" | "wow" | "baseline";
  summary: string; // backend-composed sentence
  likely_causes: SlumpAlertCause[];
  suggested_action?: string | null;
  severity: EventSeverity;
  sustained_days?: number;
}

export interface FinancesGap {
  orders_missing: number;
  oldest_missing?: string | null;
  newest_missing?: string | null;
}

/** Account-wide daily traffic for the impressions/views trend chart. */
export interface AccountTimeseries {
  organic: AccountTrendPoint[];
  promoted: PromotedTrendPoint[];
  dropped_outliers: number; // corrupt-spike days removed before charting
}

export interface PerformanceDashboard {
  computed_at: number | null;
  // Keyed by range days as a string: "30" | "90" | "365".
  windows: Record<string, WindowMetrics>;
  // Account-wide daily traffic for the trend chart (optional: older cached
  // payloads predate it).
  account_timeseries?: AccountTimeseries;
  // Freshness of the underlying eBay metrics (data-freshness banner).
  metrics_through?: string | null; // latest captured day (YYYY-MM-DD)
  ads_through?: string | null;
  metrics_stale_days?: number | null;
  ads_stale_days?: number | null;
  days_to_sell: DaysToSellData;
  score_dist: { excellent: number; good: number; fair: number; poor: number };
  diagnosis_breakdown: Partial<Record<DiagnosisCode, number>>;
  best_time: {
    by_weekday: { dow: number; sales: number }[];
    by_hour: { hour: number; sales: number }[];
    grid: BestTimeCell[];
  };
  diagnoses: ListingDiagnosis[];
  // Store Insights sections — optional so older cached payloads still render.
  slow_day?: SlowDayInsights;
  wow?: WowDeltas;
  sales_cadence?: SalesCadence;
  relist_check?: RelistCheck;
  aging?: AgingData;
  pricing_rollup?: PricingRollup;
  sold_vs_market?: SoldVsMarketData;
  action_effectiveness?: ActionEffectivenessData;
  ads?: AdPerformance;
  ad_listings?: AdListingRoi;
  slow_day_recs?: SlowDayRecommendation[];
  // Ad-sync health, chart-annotation events, slump alerts, fee-data gap —
  // optional so older cached payloads still render.
  ad_health?: AdHealth;
  events?: PerformanceEvent[];
  alerts?: SlumpAlert[];
  finances_gap?: FinancesGap;
}

export interface ListingTrendPoint {
  date: string;
  impressions?: number | null;
  views?: number | null;
  watchers?: number | null;
  ctr?: number | null;
  conversion?: number | null;
  price?: number | null;
}

export interface AnalyticsAuthStatus {
  connected: boolean;
  needs_reconsent: boolean;
  warning?: string;
}

export interface AnalyticsSyncResult {
  backfilled: boolean;
  account_days: number;
  listings: number;
  watchers: number;
  pruned: number;
  report_date: string;
}

export interface OfferResult {
  total: number;
  sent: number;
  errors: number;
  results: { item_id: string; status: string; offer_id?: string; error?: string }[];
}

// ---------------------------------------------------------------------------
// Local-inventory view & repair types (merged from components/inventory/inventoryTypes.ts)
// ---------------------------------------------------------------------------

export type LocalSortKey = "title" | "price" | "available" | "sold" | "shipped" | "sold_at";
export type LocalFilter = "available" | "sold" | "shipped" | "ended" | "all";

export interface RepairProposal {
  old_item_id: string;
  new_item_id: string;
  old_title: string;
  new_title: string;
  target_title: string;
  similarity: number;
  available_rows: number;
  target_ebay_qty: number;
  /** eBay qty after the relink, deduped for slots already on the target (backend-computed). */
  predicted_ebay_qty: number;
}

export interface RepairDetail {
  old_item_id: string;
  new_item_id: string;
  old_title: string;
  new_title: string;
  similarity: number;
  rows_updated: number;
  ebay_revised: boolean;
  ebay_qty_before: number;
  ebay_qty_after: number;
}

export interface QtyMismatch {
  ebay_item_id: string;
  title: string;
  sku: string;
  ebay_qty: number;
  local_qty: number;
  gap: number;
}

export interface UnmatchedOrphan {
  ebay_item_id: string;
  title: string;
  available_rows: number;
  db_row_ids?: number[];
}

export interface NotInCacheItem {
  ebay_item_id: string;
  title: string;
  local_qty: number;
}

export interface AvailableMismatch {
  ebay_item_id: string;
  title: string;
  sku: string;
  ebay_available: number;
  local_available: number;
  direction: "ebay_over" | "ebay_under";
  // Only set when direction === "ebay_over". "oversell" = copies already sold
  // that eBay still advertises (safe to auto-revise down). "under_recorded" =
  // eBay lists copies never tracked locally (manual-only, never auto-delisted).
  subtype?: "oversell" | "under_recorded";
  gap: number;
}

export interface FalseEnded {
  ebay_item_id: string;
  title: string;
  ended_rows: number;
}

export interface DuplicateSlotRow {
  id: number;
  ebay_item_id: string;
  title: string;
  card_name: string;
  set_name: string;
  card_number: string;
  finish: string;
}

export interface DuplicateSlot {
  storage_location: string;
  rows: DuplicateSlotRow[];
}

/**
 * One eBay listing holding physically different cards — the slots disagree on
 * finish or collector number, so whichever copy ships is a coin flip.
 * Detection only: splitting one off creates a new eBay listing.
 */
export interface MixedIdentityVariant {
  finish: string;
  card_number: string;
  rows: { id: number; storage_location: string; title: string }[];
}

export interface MixedIdentityListing {
  ebay_item_id: string;
  title: string;
  variants: MixedIdentityVariant[];
}

/**
 * A listing our cache lost but eBay's ActiveList still reports live. Not an
 * orphan — the sync is what's broken.
 */
export interface SyncGap {
  ebay_item_id: string;
  title: string;
  available_rows: number;
}

// A paid eBay order with no physical copy left to fulfill — the true oversell
// signal. Detection-only: the seller refunds or sources the card on eBay.
export interface OversoldOrder {
  ebay_order_id: string;
  status: string;
  creation_date: string;
  buyer_name: string;
  ship_to_name: string;
  ship_to_city: string;
  ship_to_state: string;
  ebay_item_id: string;
  title: string;
  sku: string;
  quantity: number;
}

export interface DiscrepancySummary {
  total_checked: number;
  orphan_count: number;
  available_mismatch_count: number;
  false_ended_count: number;
  duplicate_slot_count?: number;
  oversold_order_count?: number;
  sync_gap_count?: number;
  mixed_identity_count?: number;
  matched_count: number;
}

export interface AvailableFix extends AvailableMismatch {
  status: "revised" | "ended" | "flagged" | "already_matched" | "error";
  new_ebay_qty?: number;
  verified_live: boolean;
  error?: string;
}

export interface RepairResult {
  repaired: number;
  rows_updated: number;
  false_ended_fixed: number;
  details: RepairDetail[];
  unmatched?: UnmatchedOrphan[];
  available_fixes?: AvailableFix[];
  summary?: DiscrepancySummary;
  reconciliation?: {
    matched: number;
    ebay_over: QtyMismatch[];
    ebay_under: QtyMismatch[];
    total_over_gap: number;
    total_under_gap: number;
    not_in_cache?: NotInCacheItem[];
    total_not_in_cache?: number;
  };
}

// --- Set coverage audit (listed-vs-total per set) ---

export type CoverageScope = "reverse_holo" | "holo" | "normal" | "all";

export interface SetCoverageRow {
  set_id: string;
  set_name: string;
  set_series: string | null;
  release_date: string | null;
  set_symbol_url: string | null;
  listed_count: number;
  total_in_set: number;
  missing_count: number;
  completion_pct: number;
  physical_copies: number;
}

export interface SetCoverageSummary {
  sets_total: number;
  sets_started: number;
  listed_cards: number;
  total_cards: number;
  completion_pct: number;
  unmatched_listings: number;
}

export interface SetCoverageData {
  computed_at: number | null;
  scope: CoverageScope;
  language: string;
  summary: SetCoverageSummary;
  sets: SetCoverageRow[];
}

export interface SetCoverageCard {
  number: string;
  name: string;
  rarity: string | null;
  image_url_small: string | null;
  image_url_large: string | null;
  listed: boolean;
  ebay_item_id: string | null;
  listing_count: number;
}

export interface SetCoverageDetail {
  set_id: string;
  set_name: string;
  set_series: string | null;
  release_date: string | null;
  set_symbol_url: string | null;
  scope: CoverageScope;
  language: string;
  summary: {
    listed_count: number;
    total_in_set: number;
    missing_count: number;
    completion_pct: number;
  };
  cards: SetCoverageCard[];
}

// --- eBay listing credits ---
// The store's free-listing allotment is spent by publishes, relists and — mostly
// — GTC auto-renewals, which fall on each listing's start day-of-month (eBay's
// docs say every 30 days; its own EndTime says otherwise). eBay reports no
// remaining count, so these mirror the locally reconstructed picture in
// app/services/listing_credits.

export type CreditKind = "publish" | "relist" | "create" | "renewal";

export interface CreditBurnDownPoint {
  date: string;
  /** Recorded spend; null for days still in the future. */
  actual: number | null;
  /** Projected renewals; null for days already past. */
  forecast: number | null;
  cumulative: number;
}

export interface CreditReconcileAnchor {
  reported: number;
  as_of: string;
  note: string | null;
}

export interface CreditStatus {
  cycle: string;
  cycle_start: string;
  cycle_end: string;
  cycle_days: number;
  day_of_cycle: number;
  days_remaining: number;
  cap: number;
  reserve: number;
  hard_margin: number;
  overage_allowance: number;
  hard_ceiling: number;
  used: number;
  recorded_by_kind: Record<CreditKind, number>;
  reconcile_anchor: CreditReconcileAnchor | null;
  active_listings: number;
  projected_renewals_total: number;
  projected_renewals_remaining: number;
  /** Listings that renew twice this cycle — where a long month's overage lives. */
  double_renewers: number;
  refresher_spent: number;
  refresher_budget: number;
  projected_total: number;
  headroom: number;
  headroom_after_reserve: number;
  over_by: number;
  projected_overage_cost: number;
  /** Largest active set that never breaches on renewals alone. */
  sustainable_active_max: number;
  excess_active: number;
  burn_down: CreditBurnDownPoint[];
  /** Pacific date the free allotment runs out; null when the cycle stays under cap. */
  fee_line_date: string | null;
  fee_line_days_away: number | null;
  /** Renewals landing on or after the fee line — the pool the guard can still shed. */
  renewals_after_fee_line: number;
  /** Date the guard starts shedding — the fee line less `guard_fee_line_lead_days`. */
  guard_shed_from: string | null;
  pending_relist: Record<string, number>;
  pending_relist_sources: PendingRelistSource[];
  snapshot_age_hours: number | null;
}

/** Who queued the listings currently waiting in the relist queue. */
export interface PendingRelistSource {
  ended_by: string;
  count: number;
  latest_ended_at: string | null;
}

export interface CreditForecastCycle {
  cycle: string;
  cycle_days: number;
  renewals: number;
  double_renewers: number;
  cap: number;
  headroom: number;
  over_by: number;
  overage_cost: number;
  sustainable_active_max: number;
}

export interface CreditSettingsData {
  cap: number;
  reserve: number;
  hard_margin: number;
  overage_allowance: number;
  enforcement_enabled: boolean;
  cycle_start_day: number;
  refresher_credit_budget: number;
  only_relist_at_boundary: boolean;
  guard_enabled: boolean;
  max_ends_per_run: number;
  max_ends_per_cycle: number;
  relist_enabled: boolean;
  relist_start_day: number;
  relist_order: "value" | "fifo";
  max_relists_per_run: number;
  max_relists_per_cycle: number;
}

export interface CreditGuardTarget {
  item_id: string;
  title: string | null;
  price: number | null;
  start_time: string | null;
  end_time: string | null;
  age_days: number;
  renewals_saved: number;
  /** Lifetime views over the retained metrics window — the primary shed ranking. */
  views: number;
  /** Peak watchers over that window. Anything above 0 is shed last, after all dead stock. */
  watchers: number;
  quantity_sold: number;
}

/**
 * The guard refuses to plan on a stale inventory snapshot, and returns this
 * instead of a plan — none of the plan's counters exist on it.
 */
export interface CreditGuardSkipped {
  dry_run: boolean;
  status: "skipped";
  reason: string;
  snapshot_age_hours: number | null;
}

export interface CreditGuardPlan {
  dry_run: boolean;
  cycle: string;
  /** Set when a precondition failed after planning (e.g. the order sync). */
  status?: "aborted";
  reason?: string;
  deficit: number;
  targets: number | CreditGuardTarget[];
  sample?: CreditGuardTarget[];
  credits_saved: number;
  projected_after: number;
  /** Credits still projected over that the safety valves blocked — never swallow this. */
  shortfall: number;
  /** Credits over that no listing in the horizon can address yet; not a failure. */
  deferred?: number;
  skipped: { protected: number; no_renewal_left: number; over_valve: number };
  /** What the plan is about to end, by live interest. Everything but `untouched` should be 0. */
  target_engagement: { untouched: number; viewed: number; watched: number; sold: number };
  candidates_in_horizon?: number;
  ended?: number;
  errors?: number;
}

/** A planned round, or the skip returned when the snapshot is too old to trust. */
export type CreditGuardRun = CreditGuardPlan | CreditGuardSkipped;

export interface CreditRelistRun {
  dry_run: boolean;
  cycle: string;
  targets: number;
  cost_each: number;
  budget: number;
  /** Why nothing was planned — "relisted 0" is often the correct answer. */
  reason: string | null;
  queue_size?: number;
  /** True when the plan front-loaded past the projection instead of pacing. */
  ignore_budget?: boolean;
  expired: number;
  relisted?: number;
  errors?: number;
}

/** Live counters for a detached front-load, polled while it runs. */
export interface CreditRelistProgress {
  active: boolean;
  done: number;
  total: number;
  relisted: number;
  errors: number;
  /** Left untouched because eBay's daily call budget ran out — not a failure. */
  deferred: number;
  finished_at: string | null;
  reason: string | null;
}

export interface PendingRelistRow {
  item_id: string;
  ended_at: string;
  ended_by: string;
  reason: string | null;
  title: string | null;
  price: number | null;
  row_ids: number[];
  relist_deadline: string | null;
  status: string;
  attempts: number;
  last_error: string | null;
}
