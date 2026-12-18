import { EBAY_PUBLISH_BATCH_SIZE } from "@/lib/constants";
import { apiErrorMessage } from "@/lib/grader/format";
import {
  parseSkippedHeader,
  parseSkippedIndexes,
  tcgplayerExportError,
  type TcgplayerSkippedCard,
} from "@/lib/tcgplayerSkipped";
import type { EbayAuthStatus, EbayBusinessPolicies, EbayExportSettings, EbayListingItem } from "@/types";
import { API_BASE, ApiError, authFetch, handleResponse } from "./client";

export async function exportCsv(
  items: EbayListingItem[],
  settings: EbayExportSettings
): Promise<{ blob: Blob; cardsWithoutPhotos: number }> {
  const resp = await authFetch(`${API_BASE}/export/csv`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items, settings }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`Export error: ${text}`);
  }

  const cardsWithoutPhotos = Number(resp.headers.get("X-Cards-Without-Photos") ?? 0) || 0;
  return { blob: await resp.blob(), cardsWithoutPhotos };
}

export async function exportTcgplayerCsv(
  items: EbayListingItem[],
  settings: EbayExportSettings,
  language?: string,
  recordInventory = false,
  sessionId?: string,
  sessionIds?: string[],
  filename?: string
): Promise<{ blob: Blob; skipped: TcgplayerSkippedCard[]; skippedIndexes: number[]; skippedTotal: number }> {
  const body: Record<string, unknown> = {
    items,
    settings,
    language: language ?? "en",
    record_inventory: recordInventory,
  };
  if (filename) {
    body.filename = filename;
  }
  if (sessionIds && sessionIds.length > 0) {
    body.session_ids = sessionIds;
  } else if (sessionId) {
    body.session_id = sessionId;
  }
  const resp = await authFetch(`${API_BASE}/export/tcgplayer/csv`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  if (!resp.ok) {
    throw tcgplayerExportError(resp.status, await resp.text());
  }

  const skipped = parseSkippedHeader(resp.headers.get("X-Tcgplayer-Skipped"));
  const skippedIndexes = parseSkippedIndexes(resp.headers.get("X-Tcgplayer-Skipped-Indexes"));
  const skippedTotal = Number(resp.headers.get("X-Tcgplayer-Skipped-Count") ?? skipped.length) || skipped.length;
  return { blob: await resp.blob(), skipped, skippedIndexes, skippedTotal };
}

export async function exportCardkingdomCsv(items: EbayListingItem[], language?: string): Promise<Blob> {
  const resp = await authFetch(`${API_BASE}/export/cardkingdom/csv`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items, language: language ?? "en" }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`Export error: ${text}`);
  }

  return resp.blob();
}

export interface CardkingdomValidationItem {
  item_index: number;
  card_name: string;
  edition: string;
  finish: string;
  requested_quantity: number;
  accepted_quantity: number;
  status: "available" | "partial" | "not_buying" | "unmatched" | "ambiguous" | "non_english";
  match_method?: string;
  buy_price?: number;
  product_url?: string;
  variation?: string;
  cardkingdom_name?: string;
  cardkingdom_edition?: string;
}

export interface CardkingdomValidation {
  catalog_created_at?: string;
  requested_cards: number;
  accepted_cards: number;
  estimated_total: number;
  results: CardkingdomValidationItem[];
}

export async function validateCardkingdomBuylist(
  items: EbayListingItem[],
  language?: string
): Promise<CardkingdomValidation> {
  const resp = await authFetch(`${API_BASE}/export/cardkingdom/validate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items, language: language ?? "en" }),
  });
  return handleResponse<CardkingdomValidation>(resp);
}

// --- Card Kingdom buylist queue ---
// Cards picked in a session's preflight wait here so several sessions ship as
// one buylist order, instead of one small order per scan.

export interface CardkingdomQueueRow {
  queue_key: string;
  card_name: string;
  edition: string;
  finish: string;
  quantity: number;
  storage_label?: string | null;
  session_id?: string | null;
  added_at: string;
  item: EbayListingItem;
}

export interface CardkingdomQueue {
  items: CardkingdomQueueRow[];
  count: number;
  total_quantity: number;
}

export async function getCardkingdomQueue(): Promise<CardkingdomQueue> {
  return handleResponse<CardkingdomQueue>(await authFetch(`${API_BASE}/export/cardkingdom/queue`));
}

export async function addToCardkingdomQueue(
  items: EbayListingItem[]
): Promise<{ added: number; updated: number; total: number }> {
  const resp = await authFetch(`${API_BASE}/export/cardkingdom/queue`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items }),
  });
  return handleResponse<{ added: number; updated: number; total: number }>(resp);
}

export async function removeFromCardkingdomQueue(keys: string[]): Promise<{ removed: number; count: number }> {
  const resp = await authFetch(`${API_BASE}/export/cardkingdom/queue/remove`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ keys }),
  });
  return handleResponse<{ removed: number; count: number }>(resp);
}

export async function clearCardkingdomQueue(): Promise<{ removed: number; count: number }> {
  const resp = await authFetch(`${API_BASE}/export/cardkingdom/queue`, { method: "DELETE" });
  return handleResponse<{ removed: number; count: number }>(resp);
}

// --- eBay Publish ---

export async function getEbayPublishStatus(): Promise<{
  can_publish: boolean;
  sandbox: boolean;
  username?: string;
}> {
  const resp = await authFetch(`${API_BASE}/export/ebay-api/status`);
  return handleResponse(resp);
}

export type PublishResult = {
  sku: string;
  offer_id?: string;
  listing_id?: string;
  status: string;
  error?: string;
  skipped_duplicate?: boolean;
};

export type BulkPublishResult = {
  total: number;
  published: number;
  updated_existing?: number;
  skipped_duplicates?: number;
  errors: number;
  results: PublishResult[];
  rate_limited?: boolean;
  deferred?: number;
  stop_reason?: string;
};

export async function bulkPublishToEbay(
  items: EbayListingItem[],
  settings: EbayExportSettings,
  language: string = "en",
  onCardPublished?: (result: PublishResult) => void,
  onCardProcessed?: (result: PublishResult) => void,
  options: { useCatalogImages?: boolean } = {}
): Promise<BulkPublishResult> {
  const results: PublishResult[] = [];
  let rateLimited = false;
  let stopReason: string | undefined;

  for (let i = 0; i < items.length; i += EBAY_PUBLISH_BATCH_SIZE) {
    const batch = items.slice(i, i + EBAY_PUBLISH_BATCH_SIZE);
    try {
      const resp = await authFetch(`${API_BASE}/export/ebay-api/bulk-publish`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          items: batch,
          settings,
          language,
          use_catalog_images: options.useCatalogImages ?? false,
        }),
      });
      const result = await handleResponse<BulkPublishResult>(resp);
      for (const r of result.results) {
        results.push(r);
        if (r.status === "published" || r.status === "updated_existing") {
          onCardPublished?.(r);
        }
        onCardProcessed?.(r);
      }
      if (result.rate_limited) {
        rateLimited = true;
        stopReason = result.stop_reason;
        break;
      }
    } catch (e) {
      const msg = apiErrorMessage(e);
      console.error(`Batch publish failed (items ${i}-${i + batch.length - 1}):`, msg);
      const signedOut = e instanceof ApiError && e.status === 401;
      const failed = signedOut ? items.slice(i) : batch;
      for (const item of failed) {
        const errResult: PublishResult = {
          sku: item.custom_label || "",
          status: "error",
          error: msg,
        };
        results.push(errResult);
        onCardProcessed?.(errResult);
      }
      if (signedOut) break;
    }
  }

  const published = results.filter((r) => r.status === "published").length;
  const updated_existing = results.filter((r) => r.status === "updated_existing" && !r.skipped_duplicate).length;
  const skipped_duplicates = results.filter((r) => r.skipped_duplicate).length;
  const errors = results.filter((r) => r.status === "error").length;
  const completed = published + results.filter((r) => r.status === "updated_existing").length;
  const deferred = rateLimited ? Math.max(0, items.length - completed) : 0;

  return {
    total: items.length,
    published,
    updated_existing,
    skipped_duplicates,
    errors,
    results,
    rate_limited: rateLimited,
    deferred,
    stop_reason: stopReason,
  };
}

// --- eBay Auth ---

export async function getEbayAuthUrl(): Promise<{ auth_url: string }> {
  const resp = await authFetch(`${API_BASE}/auth/ebay/login`);
  return handleResponse(resp);
}

export async function getEbayAuthStatus(): Promise<EbayAuthStatus> {
  const resp = await authFetch(`${API_BASE}/auth/ebay/status`);
  return handleResponse(resp);
}

export async function disconnectEbay(): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/auth/ebay/disconnect`, {
    method: "POST",
  });
  return handleResponse(resp);
}

export async function exchangeEbayCode(code: string): Promise<EbayAuthStatus> {
  const resp = await authFetch(`${API_BASE}/auth/ebay/exchange-code`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code }),
  });
  return handleResponse(resp);
}

export async function setEbayTokens(accessToken: string): Promise<EbayAuthStatus> {
  const resp = await authFetch(`${API_BASE}/auth/ebay/set-tokens`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ access_token: accessToken }),
  });
  return handleResponse(resp);
}

export async function setEbayMode(useSandbox: boolean): Promise<EbayAuthStatus> {
  const resp = await authFetch(`${API_BASE}/auth/ebay/set-mode`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ use_sandbox: useSandbox }),
  });
  return handleResponse(resp);
}

export async function getEbayBusinessPolicies(): Promise<EbayBusinessPolicies> {
  const resp = await authFetch(`${API_BASE}/auth/ebay/policies`);
  return handleResponse(resp);
}

export async function createDefaultEbayLocation(
  itemLocation: string,
  itemPostalCode: string
): Promise<EbayBusinessPolicies & { merchant_location_key: string }> {
  const resp = await authFetch(`${API_BASE}/auth/ebay/locations/default`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ item_location: itemLocation, item_postal_code: itemPostalCode }),
  });
  return handleResponse(resp);
}

export async function refreshEbayBusinessPolicies(): Promise<EbayBusinessPolicies> {
  const resp = await authFetch(`${API_BASE}/auth/ebay/policies/refresh`, {
    method: "POST",
  });
  return handleResponse(resp);
}
