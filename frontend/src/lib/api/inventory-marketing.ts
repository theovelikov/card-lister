import type { AdBoostResult, AdCampaign, AdSyncResult, MarkdownPromotion } from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

// --- Promoted Listings + markdown sales (eBay Marketing API) ---

export async function getAdCampaigns(): Promise<{ campaigns: AdCampaign[]; total: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/marketing/campaigns`);
  return handleResponse(resp);
}

export async function syncAdMetrics(days = 30): Promise<AdSyncResult> {
  const resp = await authFetch(`${API_BASE}/inventory/marketing/sync`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days }),
  });
  return handleResponse(resp);
}

export async function boostAdRates(itemIds: string[], boostPts = 3): Promise<AdBoostResult> {
  const resp = await authFetch(`${API_BASE}/inventory/marketing/ad-boost`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ item_ids: itemIds, boost_pts: boostPts }),
  });
  return handleResponse(resp);
}

export async function revertAdBoosts(): Promise<{ reverted: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/marketing/ad-boost/revert`, { method: "POST" });
  return handleResponse(resp);
}

export async function createMarkdownSale(params: {
  item_ids: string[];
  pct: number;
  start_date: string;
  end_date: string;
  name?: string;
}): Promise<{ promotion_id: string; name: string; items: number; pct: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/marketing/markdown`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  return handleResponse(resp);
}

export async function listMarkdownSales(): Promise<{ markdowns: MarkdownPromotion[]; total: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/marketing/markdowns`);
  return handleResponse(resp);
}

export async function deleteMarkdownSale(promotionId: string): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/inventory/marketing/markdown/${encodeURIComponent(promotionId)}`, {
    method: "DELETE",
  });
  return handleResponse(resp);
}
