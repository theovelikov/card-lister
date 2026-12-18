import { decodeJobs } from "@/lib/labelPrinter";
import type {
  Card,
  CombinableGroupsResponse,
  CombineResult,
  ExistingListingMatch,
  HiddenCombineResponse,
  ImportResult,
  InventoryCacheResponse,
  InventoryDuplicatesResponse,
  InventoryListing,
  InventoryStats,
  OrdersResponse,
  StatusResponse,
} from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

// --- eBay Inventory Cache ---

export async function refreshInventoryCache(): Promise<InventoryCacheResponse> {
  const resp = await authFetch(`${API_BASE}/export/ebay-api/inventory/refresh`, {
    method: "POST",
  });
  return handleResponse(resp);
}

// Live progress for an in-flight eBay sync (inventory cache + analytics share
// one server-side state; only one sync runs at a time). Polled while syncing.
export interface SyncStatus {
  active: boolean;
  phase: string;
  label: string;
  current: number;
  total: number;
}

export async function getSyncStatus(): Promise<SyncStatus> {
  const resp = await authFetch(`${API_BASE}/inventory/sync/status`);
  return handleResponse(resp);
}

export async function getInventoryCache(includeItems = false): Promise<InventoryCacheResponse> {
  const params = includeItems ? "?include_items=true" : "";
  const resp = await authFetch(`${API_BASE}/export/ebay-api/inventory/cache${params}`);
  return handleResponse(resp);
}

export async function getInventoryDuplicates(): Promise<InventoryDuplicatesResponse> {
  const resp = await authFetch(`${API_BASE}/export/ebay-api/inventory/duplicates`);
  return handleResponse(resp);
}

// --- Local Inventory ---

export async function getLocalInventory(): Promise<{ listings: InventoryListing[]; total: number }> {
  const resp = await authFetch(`${API_BASE}/inventory?view=by_listing`);
  return handleResponse(resp);
}

export interface InventorySearchResult {
  key: string;
  channel: "ebay" | "tcgplayer";
  ebay_item_id: string;
  tcgplayer_sku_id?: string;
  title: string;
  card_name: string;
  set_name: string;
  card_number: string;
  condition: string;
  finish: string;
  available_count: number;
  storage_locations: string[];
  listed?: boolean;
  price?: number | null;
  image_url?: string;
}

/**
 * Server-side card lookup. Deliberately not `getLocalInventory` + filter:
 * that payload is ~7.6 MB, which is not something to pull over cellular to
 * answer "which box is this card in".
 */
export async function searchInventory(
  q: string,
  { limit = 40, availableOnly = true }: { limit?: number; availableOnly?: boolean } = {}
): Promise<{ results: InventorySearchResult[]; total: number; query: string }> {
  const params = new URLSearchParams({ q, limit: String(limit), available_only: String(availableOnly) });
  const resp = await authFetch(`${API_BASE}/inventory/search?${params}`);
  return handleResponse(resp);
}

export async function getInventoryStats(): Promise<InventoryStats> {
  const resp = await authFetch(`${API_BASE}/inventory/stats`);
  return handleResponse(resp);
}

export async function getInventoryScanLocations(): Promise<string[]> {
  const resp = await authFetch(`${API_BASE}/inventory/scan-locations`);
  const data = await handleResponse<{ locations: string[] }>(resp);
  return data.locations;
}

export async function checkExistingListings(
  cards: {
    card_name: string;
    set_name: string;
    card_number: string;
    condition: string;
    finish: string;
    language: string;
  }[]
): Promise<Record<string, { exact_match?: ExistingListingMatch; related: ExistingListingMatch[] }>> {
  const resp = await authFetch(`${API_BASE}/inventory/check-existing`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cards }),
  });
  const data = await handleResponse<{
    matches: Record<string, { exact_match?: ExistingListingMatch; related: ExistingListingMatch[] }>;
  }>(resp);
  return data.matches;
}

export async function importInventoryFromCache(): Promise<ImportResult> {
  const resp = await authFetch(`${API_BASE}/inventory/import`, { method: "POST" });
  return handleResponse(resp);
}

export async function updateStorageLocation(locationId: number, storageLocation: string): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/inventory/${locationId}/location`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ storage_location: storageLocation }),
  });
  return handleResponse(resp);
}

export async function getCombinableGroups(): Promise<CombinableGroupsResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/combinable`);
  return handleResponse(resp);
}

export async function hideCombineItems(items: { item_id: string; title: string }[]): Promise<{ hidden: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/combinable/hide`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items }),
  });
  return handleResponse(resp);
}

export async function unhideCombineItems(item_ids: string[]): Promise<{ unhidden: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/combinable/unhide`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ item_ids }),
  });
  return handleResponse(resp);
}

export async function getHiddenCombineItems(): Promise<HiddenCombineResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/combinable/hidden`);
  return handleResponse(resp);
}

export async function combineDuplicateListings(
  primaryItemId: string,
  duplicateItemIds: string[]
): Promise<CombineResult> {
  const resp = await authFetch(`${API_BASE}/inventory/combine`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ primary_item_id: primaryItemId, duplicate_item_ids: duplicateItemIds }),
  });
  return handleResponse(resp);
}

export async function previewOrphanRepairs(): Promise<{
  total: number;
  proposals: unknown[];
  unmatched: unknown[];
  total_unmatched: number;
  available_mismatches?: unknown[];
  false_ended?: unknown[];
  duplicate_slots?: unknown[];
  oversold_orders?: unknown[];
  sync_gaps?: unknown[];
  mixed_identity?: unknown[];
  summary?: unknown;
}> {
  const resp = await authFetch(`${API_BASE}/inventory/repair-orphans/preview`);
  return handleResponse(resp);
}

export async function repairOrphanedInventory(types?: string[]): Promise<{
  status: string;
  repaired: number;
  rows_updated: number;
  ebay_revised: number;
  false_ended_fixed: number;
  details: unknown[];
  unmatched: unknown[];
  available_fixes?: unknown[];
  summary?: unknown;
  reconciliation: unknown;
}> {
  const params = types?.length ? `?types=${types.join(",")}` : "";
  const resp = await authFetch(`${API_BASE}/inventory/repair-orphans${params}`, { method: "POST" });
  return handleResponse(resp);
}

export async function markListingsEnded(
  ebayItemIds: string[]
): Promise<{ status: string; total_marked: number; total_rows_updated: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/mark-ended`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ebay_item_ids: ebayItemIds }),
  });
  return handleResponse(resp);
}

// --- Nightly repair audit alert ---

export interface RepairAlert {
  has_issues: boolean;
  last_run_at: string | null;
  counts: {
    unmatched_orphans: number;
    oversold_orders: number;
    duplicate_slots: number;
    mixed_identity?: number;
    errors: number;
  };
  dismissed: boolean;
}

/** The persisted result of the nightly inventory repair audit. */
export async function getRepairAlert(): Promise<RepairAlert> {
  const resp = await authFetch(`${API_BASE}/inventory/repair-alert`);
  return handleResponse(resp);
}

/** Dismiss the current repair alert until the next nightly run changes it. */
export async function dismissRepairAlert(): Promise<{ ok: true }> {
  const resp = await authFetch(`${API_BASE}/inventory/repair-alert/dismiss`, { method: "POST" });
  return handleResponse(resp);
}

export async function getEndedListings(days = 60): Promise<{
  total: number;
  listings: { item_id: string; title: string; sku: string; end_time: string; quantity: number }[];
}> {
  const resp = await authFetch(`${API_BASE}/inventory/ended-listings?days=${days}`);
  return handleResponse(resp);
}

export async function relistRepair(body: {
  items: { db_row_id: number; ended_item_id: string; new_title?: string }[];
  source_item_id?: string;
}): Promise<{ status: string; results: unknown[]; source: unknown }> {
  const resp = await authFetch(`${API_BASE}/inventory/relist-repair`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return handleResponse(resp);
}

export async function getOrders(days = 30, force = false): Promise<OrdersResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/orders?days=${days}&force=${force}`);
  return handleResponse(resp);
}

export async function markOrderSold(inventoryId: number, orderId: string): Promise<StatusResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/orders/mark-sold`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ inventory_id: inventoryId, order_id: orderId }),
  });
  return handleResponse(resp);
}

export interface BulkMarkSoldResponse {
  status: string;
  marked?: number;
  reverted?: number;
  skipped: number;
  ebay_updated: number;
  ebay_errors: number;
}

export async function bulkMarkLocationsSold(locationIds: number[]): Promise<BulkMarkSoldResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/locations/bulk-mark-sold`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ location_ids: locationIds }),
  });
  return handleResponse(resp);
}

export async function bulkMarkLocationsAvailable(locationIds: number[]): Promise<BulkMarkSoldResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/locations/bulk-mark-available`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ location_ids: locationIds }),
  });
  return handleResponse(resp);
}

export interface BulkMoveResponse {
  status: string;
  moved: number;
  skipped: number;
  conflicts: { id: number; storage_location: string; reason: string }[];
  source_updates: { item_id: string; new_quantity: number; ebay: string; error?: string }[];
  target_update: { item_id: string; new_quantity: number; ebay: string; error?: string };
}

export async function bulkMoveLocations(locationIds: number[], targetItemId: string): Promise<BulkMoveResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/locations/bulk-move`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ location_ids: locationIds, target_item_id: targetItemId }),
  });
  return handleResponse(resp);
}

// --- Create new listing from local-inventory copies ---

/** An existing listing that matches the resolved card. `is_source` flags a
 * listing the selected copies are currently attached to (never a duplicate). */
export interface NewListingPreviewMatch extends ExistingListingMatch {
  is_source?: boolean;
}

export interface NewListingPreviewRow {
  id: number;
  storage_location: string;
  status?: string;
}

/** A selected row dropped from the create (non-available, mixed identity, …). */
export interface NewListingPreviewSkipped {
  id: number;
  storage_location?: string;
  status?: string;
  reason?: string;
}

/** Response of POST /inventory/locations/new-listing-preview. */
export interface NewListingPreview {
  resolved: boolean;
  card_id: string | null;
  card: Card | null;
  resolution_source: "scan" | "identity" | "none";
  finish: string;
  condition: string;
  language: string;
  finish_options: string[];
  title: string;
  price: number | null;
  image_candidates: string[];
  /** Where the listing photo comes from — "catalog" means stock art, not this copy. */
  image_source: "scan" | "listing" | "catalog";
  existing: {
    exact_match?: NewListingPreviewMatch | null;
    related: NewListingPreviewMatch[];
  };
  rows: NewListingPreviewRow[];
  skipped: NewListingPreviewSkipped[];
  warnings: string[];
}

/** Response of POST /inventory/locations/create-listing (superset of BulkMoveResponse). */
export interface CreateListingResponse {
  status: string;
  created: boolean;
  new_item_id: string;
  title: string;
  price: number;
  moved?: number;
  skipped: number;
  conflicts: { id: number; storage_location: string; reason: string }[];
  source_updates: { item_id: string; new_quantity: number; ebay: string; error?: string }[];
  target_update: { item_id: string; new_quantity: number; ebay: string; error?: string };
}

export async function previewNewListing(
  locationIds: number[],
  overrides?: { finish?: string; condition?: string }
): Promise<NewListingPreview> {
  const resp = await authFetch(`${API_BASE}/inventory/locations/new-listing-preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      location_ids: locationIds,
      finish: overrides?.finish,
      condition: overrides?.condition,
    }),
  });
  return handleResponse(resp);
}

export async function createListingFromLocations(body: {
  location_ids: number[];
  finish: string;
  condition: string;
  price: number;
  custom_title?: string;
}): Promise<CreateListingResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/locations/create-listing`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return handleResponse(resp);
}

export async function shipOrder(orderId: string, trackingNumber = "", carrier = "USPS"): Promise<StatusResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/orders/${orderId}/ship`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tracking_number: trackingNumber, carrier }),
  });
  return handleResponse(resp);
}

// --- In-app shipping labels (eBay Logistics; gated behind white-listing) ---

export interface LabelAccess {
  available: boolean;
  reason: string;
}

export interface ShippingLabel {
  tracking_number: string;
  carrier: string;
  label_pdf_base64: string;
  label_url: string;
}

/** Thrown when the backend replies 409 because eBay hasn't granted Logistics
 * (label) access. Callers should fall back to the manual tracking flow. */
export class LogisticsAccessError extends Error {
  reason = "logistics_access_required";
  constructor(message = "In-app labels need eBay Logistics access") {
    super(message);
    this.name = "LogisticsAccessError";
  }
}

/** Whether in-app label purchase is available for this seller. */
export async function getLabelAccess(): Promise<LabelAccess> {
  const resp = await authFetch(`${API_BASE}/inventory/orders/label-access`);
  return handleResponse(resp);
}

/** Buy + fetch a shipping label for one or more orders. Throws
 * {@link LogisticsAccessError} on a 409 `logistics_access_required`. */
export async function buyShippingLabel(orderIds: string[]): Promise<ShippingLabel> {
  const resp = await authFetch(`${API_BASE}/inventory/orders/label`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ order_ids: orderIds }),
  });
  if (resp.status === 409) {
    let reason = "logistics_access_required";
    let detail = "";
    try {
      const data = await resp.json();
      reason = data?.reason ?? reason;
      detail = data?.detail ?? "";
    } catch {
      /* non-JSON body — keep defaults */
    }
    if (reason === "logistics_access_required") {
      throw new LogisticsAccessError(detail || undefined);
    }
    throw new Error(detail || reason);
  }
  return handleResponse(resp);
}

export class LabelNotSaved extends Error {}

/** Turn a label PDF or image into one printer job per label, ready to send over Bluetooth. */
export async function getLabelJobs(labelBase64: string): Promise<Uint8Array[]> {
  const resp = await authFetch(`${API_BASE}/inventory/orders/label-jobs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ label_pdf_base64: labelBase64 }),
  });
  const data: { jobs: string[] } = await handleResponse(resp);
  return decodeJobs(data.jobs);
}

/** One order's label page from a saved label PDF, or from the PDF passed in. */
export async function getOrderLabelJob(
  shipToName: string,
  shipToPostalCode: string,
  labelPdfBase64?: string
): Promise<{ job: Uint8Array; page: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/orders/order-label-job`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ship_to_name: shipToName,
      ship_to_postal_code: shipToPostalCode,
      label_pdf_base64: labelPdfBase64 ?? null,
    }),
  });
  if (resp.status === 404) {
    const data = await resp.json().catch(() => null);
    throw new LabelNotSaved(data?.detail || "No saved label for this order.");
  }
  const data: { job: string; page: number } = await handleResponse(resp);
  const [job] = decodeJobs([data.job]);
  return { job, page: data.page };
}

export async function uploadListingImages(files: File[]): Promise<{ urls: string[] }> {
  const formData = new FormData();
  for (const file of files) {
    formData.append("files", file);
  }
  const resp = await authFetch(`${API_BASE}/inventory/listing/upload-images`, {
    method: "POST",
    body: formData,
  });
  return handleResponse(resp);
}

export async function getListingImages(itemId: string): Promise<{ picture_urls: string[] }> {
  const resp = await authFetch(`${API_BASE}/inventory/listing/${itemId}/images`);
  return handleResponse(resp);
}

export async function reviseEbayListing(
  itemId: string,
  updates: { title?: string; price?: number; quantity?: number; condition?: string; picture_urls?: string[] }
): Promise<{ item_id: string; status: string }> {
  const resp = await authFetch(`${API_BASE}/inventory/listing/${itemId}/revise`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(updates),
  });
  return handleResponse(resp);
}

export async function endEbayListing(itemId: string): Promise<{ item_id: string; status: string }> {
  const resp = await authFetch(`${API_BASE}/inventory/listing/${itemId}/end`, {
    method: "POST",
  });
  return handleResponse(resp);
}
