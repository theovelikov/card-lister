import type {
  InventoryStats,
  PullSheetImportResult,
  PullSheetUpload,
  TcgplayerExport,
  TcgplayerExportItem,
  TcgplayerInventoryListing,
  TcgplayerSectionChurnResponse,
} from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

export async function getTcgplayerInventory(locationPrefixes?: string[]): Promise<{
  listings: TcgplayerInventoryListing[];
  total: number;
}> {
  const params = new URLSearchParams({ view: "by_sku" });
  for (const prefix of locationPrefixes ?? []) {
    if (prefix) params.append("location_prefix", prefix);
  }
  const resp = await authFetch(`${API_BASE}/tcgplayer/inventory?${params}`);
  return handleResponse(resp);
}

export async function getTcgplayerInventoryStats(): Promise<InventoryStats> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/inventory/stats`);
  return handleResponse(resp);
}

export async function getTcgplayerLocationSections(): Promise<{ sections: string[] }> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/inventory/sections`);
  return handleResponse(resp);
}

export async function getTcgplayerSectionStats(threshold: number): Promise<TcgplayerSectionChurnResponse> {
  const params = new URLSearchParams({ threshold: String(threshold) });
  const resp = await authFetch(`${API_BASE}/tcgplayer/inventory/section-stats?${params}`);
  return handleResponse(resp);
}

export async function getTcgplayerExports(): Promise<{
  exports: TcgplayerExport[];
  total: number;
}> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/exports`);
  return handleResponse(resp);
}

export async function getTcgplayerExportItems(
  exportId: number
): Promise<{ items: TcgplayerExportItem[]; total: number }> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/exports/${exportId}/items`);
  return handleResponse(resp);
}

export async function importTcgplayerPullSheet(file: File): Promise<PullSheetImportResult> {
  const formData = new FormData();
  formData.append("file", file);
  const resp = await authFetch(`${API_BASE}/tcgplayer/import-pullsheet`, {
    method: "POST",
    body: formData,
  });
  return handleResponse(resp);
}

export async function markTcgplayerSold(inventoryId: number, orderId: string): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/orders/mark-sold`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ inventory_id: inventoryId, order_id: orderId }),
  });
  return handleResponse(resp);
}

export async function getTcgplayerPullSheetUploads(): Promise<PullSheetUpload[]> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/pullsheet-uploads`);
  const data = await handleResponse<{ uploads: PullSheetUpload[] }>(resp);
  return data.uploads;
}

export async function getTcgplayerPullSheetResult(uploadId: number): Promise<PullSheetImportResult> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/pullsheet-uploads/${uploadId}/result`);
  return handleResponse(resp);
}

export async function markTcgplayerShipped(orderIds: string[]): Promise<{ status: string; updated: number }> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/orders/mark-shipped`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ order_ids: orderIds }),
  });
  return handleResponse(resp);
}

export async function getTcgplayerAvailableFinishes(
  setName: string,
  cardNumber: string,
  condition: string
): Promise<{ finishes: string[] }> {
  const params = new URLSearchParams({ set_name: setName, card_number: cardNumber, condition });
  const resp = await authFetch(`${API_BASE}/tcgplayer/inventory/available-finishes?${params}`);
  return handleResponse(resp);
}

export async function reassignTcgplayerFinish(
  locationIds: number[],
  newFinish: string
): Promise<{
  status: string;
  updated: number;
  skipped_same_finish: number;
  corrections: unknown[];
  correction_csv: string;
}> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/inventory/reassign-finish`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ location_ids: locationIds, new_finish: newFinish }),
  });
  return handleResponse(resp);
}

export async function markTcgplayerAvailable(inventoryIds: number[]): Promise<{ status: string; updated: number }> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/orders/mark-available`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ inventory_ids: inventoryIds }),
  });
  return handleResponse(resp);
}

export interface TcgplayerOrder {
  order_id: string;
  status: "pulled" | "shipped";
  card_count: number;
  pullsheet_upload_id: number;
  imported_at: string;
  shipped_at: string | null;
}

export interface ShippingRun {
  run_id: string;
  order_ids: string[];
  status: "armed" | "running" | "done" | "error";
  error: string | null;
  /** Orders the extension never found on the portal page, so never shipped. */
  unconfirmed: string[];
}

export async function getTcgplayerOrders(): Promise<{ orders: TcgplayerOrder[]; total: number }> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/orders`);
  return handleResponse(resp);
}

export async function armTcgplayerShipping(orderIds: string[]): Promise<{ run_id: string }> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/shipping-run/arm`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ order_ids: orderIds }),
  });
  return handleResponse(resp);
}

export async function getTcgplayerShippingRun(runId: string): Promise<ShippingRun> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/shipping-run/${encodeURIComponent(runId)}`);
  return handleResponse(resp);
}

// ── One-button order fulfillment ────────────────────────────────────────────
//
// The app arms a fulfillment run and opens the TCGplayer Orders tab; the Chrome
// extension drives the portal, pushes the pull-sheet CSV back for import, and
// marks the run complete. The app polls getFulfillmentRun() to show progress.
export type FulfillmentRunStatus = "armed" | "running" | "imported" | "done" | "error";

export interface FulfillmentRun {
  run_id: string;
  status: FulfillmentRunStatus;
  orders_count: number | null;
  imported_count: number | null;
  slips_printed: boolean | null;
  pull_sheet_printed: boolean | null;
  error: string | null;
  updated_at: string | null;
  result: import("@/types").PullSheetImportResult | null;
}

export async function armFulfillmentRun(): Promise<{ run_id: string }> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/fulfillment-run/arm`, { method: "POST" });
  return handleResponse(resp);
}

export async function getFulfillmentRun(runId: string): Promise<FulfillmentRun> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/fulfillment-run/${encodeURIComponent(runId)}`);
  return handleResponse(resp);
}

/** The most recent run of any status, for reconciling a missed print on mount. */
export async function getLatestFulfillmentRun(): Promise<FulfillmentRun | null> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/fulfillment-run/latest`);
  const data = await handleResponse<{ run: FulfillmentRun | null }>(resp);
  return data.run;
}

/** Atomically claim the right to print a run's pull sheet (once, across tabs). */
export async function claimPullSheetPrint(runId: string): Promise<boolean> {
  const resp = await authFetch(
    `${API_BASE}/tcgplayer/fulfillment-run/${encodeURIComponent(runId)}/claim-pull-sheet-print`,
    { method: "POST" }
  );
  const data = await handleResponse<{ claimed: boolean }>(resp);
  return data.claimed;
}

/** Release a claim so a failed pull-sheet print can be retried. */
export async function releasePullSheetPrint(runId: string): Promise<void> {
  const resp = await authFetch(
    `${API_BASE}/tcgplayer/fulfillment-run/${encodeURIComponent(runId)}/release-pull-sheet-print`,
    { method: "POST" }
  );
  await handleResponse(resp);
}

export async function bulkRemoveTcgplayerInventory(
  locationIds: number[]
): Promise<{ status: string; deleted: number; removal_csv: string }> {
  const resp = await authFetch(`${API_BASE}/tcgplayer/inventory/bulk-remove`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ location_ids: locationIds }),
  });
  return handleResponse(resp);
}
