import { API_BASE, authFetch, handleResponse } from "./client";

export async function createCheckoutSession(): Promise<{ url: string }> {
  const resp = await authFetch(`${API_BASE}/billing/create-checkout`, { method: "POST" });
  return handleResponse(resp);
}

export async function createPortalSession(): Promise<{ url: string }> {
  const resp = await authFetch(`${API_BASE}/billing/portal`, { method: "POST" });
  return handleResponse(resp);
}

export async function getBillingStatus(): Promise<{ status: string; trial_end?: string; current_period_end?: string }> {
  const resp = await authFetch(`${API_BASE}/billing/status`);
  return handleResponse(resp);
}
