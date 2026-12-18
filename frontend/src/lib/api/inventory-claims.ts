import { API_BASE, authFetch, handleResponse } from "./client";

// --- Shipping-insurance claims (lost or damaged packages) ---

/** What went wrong — drives the filing window and the portal's Loss/Damage radio. */
export type ClaimReason = "loss" | "damage";

export interface ShipcoverClaim {
  order_id: string;
  ship_date: string | null;
  est_delivery: string | null;
  window_open: string | null;
  deadline: string | null;
  tracking_number: string | null;
  carrier: string | null;
  delivery_status: string | null;
  recoverable_value: number | null;
  refund_total: number | null;
  label_cost: number | null;
  /** ese | usps | unknown — routes which portal files the claim */
  claim_path: string | null;
  reason: ClaimReason;
  buyer_name: string | null;
  /** eligible | too_early | expired | filed | paid | denied | dismissed */
  status: string;
  filed_at: string | null;
  payout_amount: number | null;
  notes: string | null;
  items: string | null;
  item_count: number;
  days_left: number | null;
  closing_soon: boolean;
  order_url: string;
  claim_url: string;
  coverage_cap: number | null;
  claimable: number;
  path_label: string;
}

export interface ShipcoverClaimsResponse {
  claims: ShipcoverClaim[];
  total: number;
  closing_soon: number;
}

export interface ShipcoverSyncResult {
  detected: number;
  written: number;
  eligible: number;
  skipped_no_ebay_label: number;
  skipped_not_shipped: number;
  days: number;
}

export interface ShipcoverPacketItem {
  title?: string;
  card_name?: string;
  set_name?: string;
  card_number?: string;
  price?: number;
  sku?: string;
  storage_location?: string | null;
}

export interface ShipcoverPacket {
  order_id: string;
  buyer_name: string;
  ship_date: string | null;
  tracking_number: string | null;
  carrier: string | null;
  deadline: string | null;
  days_left: number | null;
  recoverable_value: number | null;
  refund_total: number | null;
  label_cost: number | null;
  claim_path: string;
  reason: ClaimReason;
  path_label: string;
  coverage_cap: number | null;
  claimable: number;
  items: ShipcoverPacketItem[];
  order_url: string;
  claim_url: string;
  seller_hub_url: string;
  summary: string;
}

export async function getShipcoverClaims(): Promise<ShipcoverClaimsResponse> {
  const resp = await authFetch(`${API_BASE}/inventory/claims/shipcover`);
  return handleResponse(resp);
}

export async function syncShipcoverClaims(days = 120): Promise<ShipcoverSyncResult> {
  const resp = await authFetch(`${API_BASE}/inventory/claims/shipcover/sync?days=${days}`, {
    method: "POST",
  });
  return handleResponse(resp);
}

export async function getShipcoverPacket(orderId: string): Promise<ShipcoverPacket> {
  const resp = await authFetch(`${API_BASE}/inventory/claims/shipcover/${orderId}/packet`);
  return handleResponse(resp);
}

export async function setShipcoverStatus(
  orderId: string,
  body: { status: string; payout_amount?: number | null; notes?: string | null }
): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/inventory/claims/shipcover/${orderId}/status`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return handleResponse(resp);
}

/** Record loss vs damage; the backend recomputes the filing window from it. */
export async function setClaimReason(orderId: string, reason: ClaimReason): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/inventory/claims/shipcover/${orderId}/reason`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason }),
  });
  return handleResponse(resp);
}

export interface Claimant {
  first_name: string;
  last_name: string;
  paypal_email: string;
  ebay_username: string;
}

export async function getClaimant(): Promise<Claimant> {
  const resp = await authFetch(`${API_BASE}/inventory/claims/claimant`);
  return handleResponse(resp);
}

export async function saveClaimant(body: Claimant): Promise<Claimant> {
  const resp = await authFetch(`${API_BASE}/inventory/claims/claimant`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return handleResponse(resp);
}

/** Queue a claim for the browser-extension autofill (fills on the portal page). */
export async function armAutofill(orderId: string): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/inventory/claims/shipcover/${orderId}/arm-autofill`, {
    method: "POST",
  });
  return handleResponse(resp);
}
