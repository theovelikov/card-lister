import type {
  CardkingdomOfferScan,
  CardkingdomSellConfirmation,
  CardkingdomSellDraft,
  CardkingdomSellOrder,
} from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

/** Scanning a full shelf re-prices thousands of cards; give it room. */
const SCAN_TIMEOUT_MS = 180_000;

async function postJson<T>(path: string, body?: unknown): Promise<T> {
  const resp = await authFetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return handleResponse<T>(resp);
}

/** Re-price every eBay-listed English Magic card against the live buylist. */
export async function scanCardkingdomOffers(forceEnrich = false): Promise<CardkingdomOfferScan> {
  const resp = await authFetch(`${API_BASE}/export/cardkingdom/offers/scan?force_enrich=${forceEnrich}`, {
    method: "POST",
    signal: AbortSignal.timeout(SCAN_TIMEOUT_MS),
  });
  return handleResponse<CardkingdomOfferScan>(resp);
}

/** The last scan, or null when none has run yet. */
export async function getCachedCardkingdomOffers(): Promise<CardkingdomOfferScan | null> {
  const resp = await authFetch(`${API_BASE}/export/cardkingdom/offers/cached`);
  if (resp.status === 404) return null;
  return handleResponse<CardkingdomOfferScan>(resp);
}

/**
 * Queue eBay-listed copies by storage slot. The backend rebuilds the listing
 * items, so a shelf-wide selection doesn't round-trip through the browser.
 */
export async function queueCardkingdomSlots(
  storageLocations: string[]
): Promise<{ added: number; updated: number; total: number }> {
  return postJson("/export/cardkingdom/queue/from-slots", { storage_locations: storageLocations });
}

export async function getOpenCardkingdomSellOrders(): Promise<{
  orders: CardkingdomSellOrder[];
  count: number;
}> {
  return handleResponse(await authFetch(`${API_BASE}/export/cardkingdom/sell/open`));
}

/** Stage an order and get its CSV back. Deliberately does not touch eBay. */
export async function initiateCardkingdomSell(storageLocations: string[]): Promise<CardkingdomSellDraft> {
  return postJson("/export/cardkingdom/sell/initiate", { storage_locations: storageLocations });
}

/**
 * Take the sold copies off eBay, once the order really was submitted. Pass the
 * slots Card Kingdom actually accepted to leave anything they refused listed.
 */
export async function confirmCardkingdomSell(
  orderId: string,
  acceptedLocations?: string[]
): Promise<CardkingdomSellConfirmation> {
  return postJson(`/export/cardkingdom/sell/${orderId}/confirm`, {
    accepted_locations: acceptedLocations ?? null,
  });
}

export async function cancelCardkingdomSell(orderId: string): Promise<{ order: CardkingdomSellOrder }> {
  return postJson(`/export/cardkingdom/sell/${orderId}/cancel`);
}
