import { getEbayPrices } from "@/lib/api";
import { EBAY_PRICE_CACHE_TTL_MS, EBAY_PRICE_CONCURRENCY } from "@/lib/constants";
import { buildEbaySearchQuery } from "@/lib/listingUtils";
import type { CardEntry, EbayPriceResult } from "@/types";
import { useCallback, useEffect, useState } from "react";

// ---------------------------------------------------------------------------
// Module-scoped request deduplication
// ---------------------------------------------------------------------------
const inflightRequests = new Map<string, Promise<EbayPriceResult>>();

// ---------------------------------------------------------------------------
// sessionStorage cache helpers
// ---------------------------------------------------------------------------
const CACHE_PREFIX = "ebay-price:";

function readCached(cardId: string): EbayPriceResult | null {
  try {
    const raw = sessionStorage.getItem(CACHE_PREFIX + cardId);
    if (!raw) return null;
    const { data, ts } = JSON.parse(raw) as { data: EbayPriceResult; ts: number };
    if (Date.now() - ts > EBAY_PRICE_CACHE_TTL_MS) {
      sessionStorage.removeItem(CACHE_PREFIX + cardId);
      return null;
    }
    return data;
  } catch {
    return null;
  }
}

function writeCached(cardId: string, data: EbayPriceResult): void {
  try {
    sessionStorage.setItem(CACHE_PREFIX + cardId, JSON.stringify({ data, ts: Date.now() }));
  } catch {
    /* quota exceeded — ignore */
  }
}

function hydrateFromSessionStorage(): Record<string, EbayPriceResult> {
  const result: Record<string, EbayPriceResult> = {};
  try {
    for (let i = 0; i < sessionStorage.length; i++) {
      const key = sessionStorage.key(i);
      if (!key?.startsWith(CACHE_PREFIX)) continue;
      const cardId = key.slice(CACHE_PREFIX.length);
      const cached = readCached(cardId);
      if (cached) result[cardId] = cached;
    }
  } catch {
    /* ignore */
  }
  return result;
}

export function useEbayPrices({
  identifiedCards,
  selectedCards,
}: {
  identifiedCards: CardEntry[];
  selectedCards: CardEntry[];
}) {
  const [ebayPrices, setEbayPrices] = useState<Record<string, EbayPriceResult>>(() => hydrateFromSessionStorage());
  const [fetchingEbay, setFetchingEbay] = useState<Set<string>>(new Set());

  // Hydrate prices into state when cards change (picks up cached data for new cards)
  useEffect(() => {
    const hydrated = hydrateFromSessionStorage();
    if (Object.keys(hydrated).length > 0) {
      setEbayPrices((prev) => ({ ...hydrated, ...prev }));
    }
  }, [identifiedCards]);

  const fetchEbayPrice = useCallback(async (card: CardEntry) => {
    const match = card.result?.top_match;
    if (!match) return;

    // Check sessionStorage cache first
    const cached = readCached(card.id);
    if (cached) {
      setEbayPrices((prev) => ({ ...prev, [card.id]: cached }));
      return;
    }

    // Deduplicate: if a request is already in-flight for this card, await it
    const existing = inflightRequests.get(card.id);
    if (existing) {
      try {
        const result = await existing;
        setEbayPrices((prev) => ({ ...prev, [card.id]: result }));
      } catch {
        /* silently fail */
      }
      return;
    }

    setFetchingEbay((prev) => new Set(prev).add(card.id));

    const promise = getEbayPrices(buildEbaySearchQuery(card));
    inflightRequests.set(card.id, promise);

    try {
      const result = await promise;
      writeCached(card.id, result);
      setEbayPrices((prev) => ({ ...prev, [card.id]: result }));
    } catch (err) {
      console.warn("eBay price fetch failed for card", card.id, err);
    } finally {
      inflightRequests.delete(card.id);
      setFetchingEbay((prev) => {
        const next = new Set(prev);
        next.delete(card.id);
        return next;
      });
    }
  }, []);

  const fetchAllEbayPrices = async () => {
    const cards = selectedCards.length > 0 ? selectedCards : identifiedCards;
    const queue = cards.filter((c) => !ebayPrices[c.id]);
    if (queue.length === 0) return;

    const workers = Array.from({ length: Math.min(EBAY_PRICE_CONCURRENCY, queue.length) }, async () => {
      while (queue.length > 0) {
        const card = queue.shift();
        if (!card) break;
        await fetchEbayPrice(card);
      }
    });
    await Promise.all(workers);
  };

  return { ebayPrices, fetchingEbay, fetchEbayPrice, fetchAllEbayPrices };
}
