import type {
  RefresherLastRun,
  RefresherRunResult,
  RefresherSettingsData,
  RefreshListingsResult,
  StaleListingItem,
} from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

// --- Listing Refresher ---

export async function getStaleListings(
  thresholdDays = 90,
  skipWithSales = false,
  skipViewsOver: number | null = null,
  skipWatchersOver: number | null = null
): Promise<{
  total: number;
  listings: StaleListingItem[];
  skipped_by_traffic: number;
  threshold_days: number;
  cache_fetched_at: number;
  cache_age_seconds: number | null;
}> {
  const params = new URLSearchParams({
    threshold_days: String(thresholdDays),
    skip_with_sales: String(skipWithSales),
  });
  if (skipViewsOver != null) params.set("skip_views_over", String(skipViewsOver));
  if (skipWatchersOver != null) params.set("skip_watchers_over", String(skipWatchersOver));
  const resp = await authFetch(`${API_BASE}/inventory/stale-listings?${params}`);
  return handleResponse(resp);
}

export async function overrideListingMetrics(
  itemId: string,
  patch: { views?: number; watchers?: number }
): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/inventory/listing-metrics/${itemId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  return handleResponse(resp);
}

export async function refreshListings(itemIds: string[]): Promise<RefreshListingsResult> {
  const resp = await authFetch(`${API_BASE}/inventory/refresh-listings`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ item_ids: itemIds }),
  });
  return handleResponse(resp);
}

export async function getRefresherSettings(): Promise<{ settings: RefresherSettingsData }> {
  const resp = await authFetch(`${API_BASE}/inventory/refresher-settings`);
  return handleResponse(resp);
}

export async function saveRefresherSettings(settings: RefresherSettingsData): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/inventory/refresher-settings`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(settings),
  });
  return handleResponse(resp);
}

export async function getRefresherStatus(): Promise<{ last_run: RefresherLastRun | null }> {
  const resp = await authFetch(`${API_BASE}/inventory/refresher-status`);
  return handleResponse(resp);
}

/** Run the tiered auto re-indexer now. ``dryRun`` previews counts without touching eBay. */
export async function runRefresherNow(dryRun = false): Promise<RefresherRunResult> {
  const resp = await authFetch(`${API_BASE}/inventory/refresher/run-now?dry_run=${dryRun}`, {
    method: "POST",
  });
  return handleResponse(resp);
}
