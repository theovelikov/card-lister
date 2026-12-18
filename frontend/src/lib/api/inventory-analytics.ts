import type {
  AnalyticsAuthStatus,
  AnalyticsSyncResult,
  CoverageScope,
  HealthApplyResult,
  ListingTrendPoint,
  MarketBackfillResult,
  OfferResult,
  PerformanceDashboard,
  SetCoverageData,
  SetCoverageDetail,
} from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

// --- Performance dashboard ---

export async function getPerformanceAnalytics(rangeDays = 90): Promise<PerformanceDashboard> {
  const resp = await authFetch(`${API_BASE}/inventory/analytics?days=${rangeDays}`);
  return handleResponse(resp);
}

export async function getCachedPerformanceAnalytics(): Promise<PerformanceDashboard | null> {
  try {
    const resp = await authFetch(`${API_BASE}/inventory/analytics/cached`);
    const data: PerformanceDashboard = await handleResponse(resp);
    if (!data.computed_at) return null;
    return data;
  } catch {
    return null;
  }
}

export async function getListingTrend(
  itemId: string,
  days = 90
): Promise<{ item_id: string; series: ListingTrendPoint[] }> {
  const resp = await authFetch(
    `${API_BASE}/inventory/analytics/listing/${encodeURIComponent(itemId)}/trend?days=${days}`
  );
  return handleResponse(resp);
}

// --- Set coverage ---

export async function getSetCoverage(scope: CoverageScope = "reverse_holo", language = "en"): Promise<SetCoverageData> {
  const resp = await authFetch(`${API_BASE}/inventory/set-coverage?scope=${scope}&language=${language}`);
  return handleResponse(resp);
}

export async function getCachedSetCoverage(
  scope: CoverageScope = "reverse_holo",
  language = "en"
): Promise<SetCoverageData | null> {
  try {
    const resp = await authFetch(`${API_BASE}/inventory/set-coverage/cached?scope=${scope}&language=${language}`);
    return await handleResponse(resp);
  } catch {
    return null;
  }
}

export async function getSetCoverageDetail(
  setId: string,
  scope: CoverageScope = "reverse_holo",
  language = "en"
): Promise<SetCoverageDetail> {
  const resp = await authFetch(
    `${API_BASE}/inventory/set-coverage/${encodeURIComponent(setId)}?scope=${scope}&language=${language}`
  );
  return handleResponse(resp);
}

// --- Sync / auth ---

export async function checkAnalyticsAuth(): Promise<AnalyticsAuthStatus> {
  const resp = await authFetch(`${API_BASE}/inventory/analytics/auth-check`);
  return handleResponse(resp);
}

export async function syncAnalytics(backfill = false): Promise<AnalyticsSyncResult> {
  const resp = await authFetch(`${API_BASE}/inventory/analytics/sync`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ backfill }),
  });
  return handleResponse(resp);
}

export async function syncFinances(days = 365): Promise<{ transactions: number; orders_updated: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/analytics/finances/sync`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days }),
  });
  return handleResponse(resp);
}

export async function runMarketBackfill(): Promise<MarketBackfillResult> {
  const resp = await authFetch(`${API_BASE}/inventory/analytics/market-backfill`, { method: "POST" });
  return handleResponse(resp);
}

// --- Actions ---

export async function dropPrices(drops: { item_id: string; new_price: number }[]): Promise<HealthApplyResult> {
  const resp = await authFetch(`${API_BASE}/inventory/analytics/price-drop`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ drops }),
  });
  return handleResponse(resp);
}

export async function sendOfferToWatchers(itemIds: string[], discountPct = 10, message = ""): Promise<OfferResult> {
  const resp = await authFetch(`${API_BASE}/inventory/analytics/send-offer`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ item_ids: itemIds, discount_pct: discountPct, message }),
  });
  return handleResponse(resp);
}
