import type {
  AspectApplyResult,
  AspectAuditResponse,
  HealthApplyResult,
  HealthAuditResponse,
  HealthFixPreview,
  HealthReindexResult,
  HealthSettingsData,
} from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

// --- Listing Metrics ---

export interface ListingMetricsResponse {
  metrics: Record<string, { views: number | null; watchers: number | null; date: string | null }>;
  latest_date: string | null;
}

export async function getListingMetrics(): Promise<ListingMetricsResponse | null> {
  try {
    const resp = await authFetch(`${API_BASE}/inventory/listing-metrics`);
    return await handleResponse(resp);
  } catch {
    return null;
  }
}

// --- Listing Health ---

export async function runListingHealth(): Promise<HealthAuditResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/listing-health`);
  return handleResponse(resp);
}

export async function getCachedListingHealth(): Promise<HealthAuditResponse | null> {
  try {
    const resp = await authFetch(`${API_BASE}/inventory/listing-health/cached`);
    const data: HealthAuditResponse = await handleResponse(resp);
    if (!data.scanned_at) return null;
    return data;
  } catch {
    return null;
  }
}

export async function getHealthFixPreviews(itemIds: string[]): Promise<{ previews: HealthFixPreview[] }> {
  const resp = await authFetch(`${API_BASE}/inventory/listing-health/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ item_ids: itemIds }),
  });
  return handleResponse(resp);
}

export async function applyHealthFixes(
  fixes: { item_id: string; title?: string | null; specifics?: Record<string, string> | null }[]
): Promise<HealthApplyResult> {
  const resp = await authFetch(`${API_BASE}/inventory/listing-health/apply`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ fixes }),
  });
  return handleResponse(resp);
}

export async function reindexListings(itemIds: string[]): Promise<HealthReindexResult> {
  const resp = await authFetch(`${API_BASE}/inventory/listing-health/reindex`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ item_ids: itemIds }),
  });
  return handleResponse(resp);
}

// --- Aspect Audit ---

export async function runAspectAudit(): Promise<AspectAuditResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/aspect-audit`);
  return handleResponse(resp);
}

export async function getCachedAspectAudit(): Promise<AspectAuditResponse | null> {
  try {
    const resp = await authFetch(`${API_BASE}/inventory/aspect-audit/cached`);
    const data: AspectAuditResponse = await handleResponse(resp);
    if (!data.scanned_at) return null;
    return data;
  } catch {
    return null;
  }
}

export async function applyAspectFixes(
  fixes: { item_id: string; specifics?: Record<string, string> | null; condition?: string; title?: string }[]
): Promise<AspectApplyResult> {
  const resp = await authFetch(`${API_BASE}/inventory/aspect-audit/apply`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ fixes }),
  });
  return handleResponse(resp);
}

export async function getHealthSettings(): Promise<{ settings: HealthSettingsData | null }> {
  const resp = await authFetch(`${API_BASE}/inventory/health-settings`);
  return handleResponse(resp);
}

export async function saveHealthSettings(settings: HealthSettingsData): Promise<void> {
  const resp = await authFetch(`${API_BASE}/inventory/health-settings`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(settings),
  });
  return handleResponse(resp);
}
