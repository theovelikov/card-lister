import type {
  HiddenAuditResponse,
  PriceAuditAutoLastRun,
  PriceAuditAutoRunResult,
  PriceAuditAutoSettings,
  PriceAuditResponse,
  PriceAuditUpdateResult,
} from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

// --- Price Audit ---

// A scan re-fetches stale TCG set prices + grade-specific eBay active comps; it
// normally finishes in seconds but can run a minute or two when many sets are
// stale. Bound it so a stalled request / dropped connection can't leave the UI
// stuck on "Scanning..." forever (the fetch otherwise never settles).
const PRICE_AUDIT_TIMEOUT_MS = 180_000;

export async function runPriceAudit(forceEnrich = false): Promise<PriceAuditResponse> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), PRICE_AUDIT_TIMEOUT_MS);
  try {
    const resp = await authFetch(`${API_BASE}/inventory/price-audit?force_enrich=${forceEnrich}`, {
      signal: controller.signal,
    });
    return handleResponse(resp);
  } finally {
    clearTimeout(timer);
  }
}

export async function getCachedPriceAudit(): Promise<PriceAuditResponse | null> {
  try {
    const resp = await authFetch(`${API_BASE}/inventory/price-audit/cached`);
    if (resp.status === 404) return null;
    return handleResponse(resp);
  } catch {
    return null;
  }
}

export async function updateAuditedPrices(
  updates: { item_id: string; price: number }[]
): Promise<PriceAuditUpdateResult> {
  const resp = await authFetch(`${API_BASE}/inventory/price-audit/update`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ updates }),
  });
  return handleResponse(resp);
}

export async function hideAuditItems(items: { item_id: string; title: string }[]): Promise<{ hidden: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/price-audit/hide`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items }),
  });
  return handleResponse(resp);
}

export async function unhideAuditItems(item_ids: string[]): Promise<{ unhidden: number }> {
  const resp = await authFetch(`${API_BASE}/inventory/price-audit/unhide`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ item_ids }),
  });
  return handleResponse(resp);
}

export async function getHiddenAuditItems(): Promise<HiddenAuditResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/price-audit/hidden`);
  return handleResponse(resp);
}

// --- Price Audit: automatic daily updates ---

export async function getPriceAuditAutoSettings(): Promise<{ settings: PriceAuditAutoSettings }> {
  const resp = await authFetch(`${API_BASE}/inventory/price-audit/auto-settings`);
  return handleResponse(resp);
}

export async function savePriceAuditAutoSettings(settings: PriceAuditAutoSettings): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/inventory/price-audit/auto-settings`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(settings),
  });
  return handleResponse(resp);
}

export async function getPriceAuditAutoStatus(): Promise<{ last_run: PriceAuditAutoLastRun | null }> {
  const resp = await authFetch(`${API_BASE}/inventory/price-audit/auto-status`);
  return handleResponse(resp);
}

/** Run the daily auto price-update now. ``dryRun`` previews the plan without touching eBay. */
export async function runPriceAuditAutoNow(dryRun = false): Promise<PriceAuditAutoRunResult> {
  const resp = await authFetch(`${API_BASE}/inventory/price-audit/auto/run-now?dry_run=${dryRun}`, {
    method: "POST",
  });
  return handleResponse(resp);
}
