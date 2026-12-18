import { API_BASE, authFetch, handleResponse } from "./client";

export interface ChannelListing {
  platform: string;
  platform_listing_id: string;
  status: "listed" | "pending" | "sold" | "ended";
  price: number | null;
  updated_at: string;
}

export interface RegistryCard {
  storage_location: string;
  platforms: ChannelListing[];
}

export interface RegistryResponse {
  cards: RegistryCard[];
  total: number;
  platforms: string[];
}

export interface OversellConflict {
  storage_location: string;
  sold_on: string | null;
  still_listed_on: string | null;
}

// Unified cross-channel registry: where each physical card is listed.
export async function getChannelRegistry(): Promise<RegistryResponse> {
  const resp = await authFetch(`${API_BASE}/channels/registry`);
  return handleResponse(resp);
}

// Cards sold on one channel but still listed on another (oversell alarms).
export async function getOversellConflicts(): Promise<{ conflicts: OversellConflict[]; total: number }> {
  const resp = await authFetch(`${API_BASE}/channels/conflicts`);
  return handleResponse(resp);
}

// Reconcile the registry from the per-platform tables, then report conflicts.
export async function runChannelAudit(): Promise<{ conflicts: OversellConflict[]; total: number }> {
  const resp = await authFetch(`${API_BASE}/channels/audit/run`, { method: "POST" });
  return handleResponse(resp);
}
