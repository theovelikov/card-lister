import { PRICE_ENRICH_BATCH_SIZE } from "@/lib/constants";
import type { EbayListingsResult, EbayPriceResult } from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

export async function getEbayPrices(q: string): Promise<EbayPriceResult> {
  const params = new URLSearchParams({ q });
  const resp = await authFetch(`${API_BASE}/pricing/ebay?${params}`);
  return handleResponse(resp);
}

// --- eBay Listings ---

export async function searchEbayListings(q: string, sold = false, limit = 20): Promise<EbayListingsResult> {
  const params = new URLSearchParams({
    q,
    sold: String(sold),
    limit: String(limit),
  });
  const resp = await authFetch(`${API_BASE}/pricing/ebay/listings?${params}`);
  return handleResponse(resp);
}

// --- TCGPlayer Pricing ---

export interface PriceData {
  market?: number | null;
  low?: number | null;
  mid?: number | null;
  high?: number | null;
  url?: string | null;
  prices?: Record<string, Record<string, number>> | null;
  updated_at?: string | null;
}

export async function enrichPrices(cardIds: string[], force = false): Promise<Record<string, PriceData>> {
  if (cardIds.length <= PRICE_ENRICH_BATCH_SIZE) {
    const resp = await authFetch(`${API_BASE}/pricing/tcgplayer/enrich`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ card_ids: cardIds, force }),
    });
    const data = await handleResponse<{ prices: Record<string, PriceData> }>(resp);
    return data.prices;
  }

  const batches: string[][] = [];
  for (let i = 0; i < cardIds.length; i += PRICE_ENRICH_BATCH_SIZE) {
    batches.push(cardIds.slice(i, i + PRICE_ENRICH_BATCH_SIZE));
  }
  const results = await Promise.all(
    batches.map(async (batch) => {
      const resp = await authFetch(`${API_BASE}/pricing/tcgplayer/enrich`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ card_ids: batch, force }),
      });
      const data = await handleResponse<{ prices: Record<string, PriceData> }>(resp);
      return data.prices;
    })
  );
  return Object.assign({}, ...results);
}
