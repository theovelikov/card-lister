import { API_BASE, ApiError, authFetch } from "@/lib/api/client";
import type {
  Card,
  CardEntry,
  CardPrices,
  EbayExportSettings,
  ExportPlatform,
  PersistedCard,
  Session,
  SessionProgress,
  SessionSummary,
  UploadMode,
} from "@/types";

// ---------------------------------------------------------------------------
// API helpers – session data now lives on the backend so it is shared across
// every browser origin / port.
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// IndexedDB – kept *only* for full-resolution card images (large blobs that
// don't make sense to send over the wire on every save).
// ---------------------------------------------------------------------------

const DB_NAME = "pokemon-card-lister";
const DB_VERSION = 10;
const STORE_NAME = "sessions";
const SUMMARY_STORE_NAME = "session_summaries";
const STORAGE_STORE_NAME = "storage_locations";
const IMAGE_STORE_NAME = "card_images";
const ACTIVE_SESSION_KEY = "pokemon-lister-active-session";

function openDB(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: "id" });
      }
      if (!db.objectStoreNames.contains(STORAGE_STORE_NAME)) {
        db.createObjectStore(STORAGE_STORE_NAME, { keyPath: "id" });
      }
      if (!db.objectStoreNames.contains(SUMMARY_STORE_NAME)) {
        const summaryStore = db.createObjectStore(SUMMARY_STORE_NAME, {
          keyPath: "id",
        });
        summaryStore.createIndex("updatedAt", "updatedAt");
      }
      if (!db.objectStoreNames.contains(IMAGE_STORE_NAME)) {
        db.createObjectStore(IMAGE_STORE_NAME, { keyPath: "id" });
      }
    };
    req.onsuccess = () => {
      const db = req.result;
      db.onversionchange = () => db.close();
      resolve(db);
    };
    req.onerror = () => reject(req.error ?? new Error("Failed to open IDB"));
  });
}

let _cachedReadDB: IDBDatabase | null = null;

function getReadDB(): Promise<IDBDatabase> {
  if (_cachedReadDB) return Promise.resolve(_cachedReadDB);
  return openDB().then((db) => {
    _cachedReadDB = db;
    db.addEventListener("close", () => {
      _cachedReadDB = null;
    });
    return db;
  });
}

function storeTx(db: IDBDatabase, storeName: string, mode: IDBTransactionMode): IDBObjectStore {
  return db.transaction(storeName, mode).objectStore(storeName);
}

function wrap<T>(req: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error ?? new Error("IDB request failed"));
  });
}

function wrapTx(transaction: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    transaction.oncomplete = () => resolve();
    transaction.onerror = () => reject(transaction.error ?? new Error("IDB transaction failed"));
  });
}

// ---------------------------------------------------------------------------
// Summary builder (same logic that was used for the IDB summary store)
// ---------------------------------------------------------------------------

const MAX_PREVIEW_CARDS = 5;

function buildSummary(session: Session): SessionSummary {
  const previewCards = session.cards
    .filter((c) => c.status === "identified")
    .map((c) => {
      const apiUrl = c.result?.top_match?.card?.image_url_small;
      return {
        id: c.id,
        imageUrl: apiUrl ?? "",
        marketPrice: c.result?.top_match?.card?.tcgplayer_price_market ?? 0,
      };
    })
    .filter((c) => c.imageUrl)
    .sort((a, b) => b.marketPrice - a.marketPrice)
    .slice(0, MAX_PREVIEW_CARDS);

  return {
    id: session.id,
    name: session.name,
    createdAt: session.createdAt,
    updatedAt: session.updatedAt,
    cardCount: session.cardCount,
    identifiedCount: session.identifiedCount,
    // listedPlatforms is intentionally omitted: it is owned by the atomic
    // /platforms endpoint and preserved server-side on full upserts.
    previewCards,
    lastPublishedScheduledTime: session.lastPublishedScheduledTime,
    sessionFullyPublishedAt: session.sessionFullyPublishedAt,
  };
}

// ---------------------------------------------------------------------------
// Session CRUD – backed by the API
// ---------------------------------------------------------------------------

export async function saveSession(session: Session): Promise<void> {
  const listedCards = session.cards.filter((c) => c.listing);
  const allPublished = listedCards.length > 0 && listedCards.every((c) => c.listing?.ebay_published);

  if (allPublished) {
    session = { ...session, sessionFullyPublishedAt: session.sessionFullyPublishedAt ?? new Date().toISOString() };
  } else {
    const { sessionFullyPublishedAt: _, ...rest } = session;
    session = rest;
  }

  const summary = buildSummary(session);

  const resp = await authFetch(`${API_BASE}/session-store/${encodeURIComponent(session.id)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session, summary }),
  });
  if (!resp.ok) {
    throw new ApiError(resp.status, await resp.text());
  }
}

export async function updateListedPlatforms(
  sessionId: string,
  platforms: ExportPlatform[],
  mode: "add" | "set" = "add"
): Promise<ExportPlatform[]> {
  const resp = await authFetch(`${API_BASE}/session-store/${encodeURIComponent(sessionId)}/platforms`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ platforms, mode }),
  });
  if (!resp.ok) {
    throw new ApiError(resp.status, await resp.text());
  }
  const data = await resp.json();
  return data.listedPlatforms ?? [];
}

export async function getSession(id: string): Promise<Session | undefined> {
  const resp = await authFetch(`${API_BASE}/session-store/${encodeURIComponent(id)}`);
  if (resp.status === 404) return undefined;
  if (!resp.ok) {
    throw new Error(`Get session failed: ${resp.status}`);
  }
  return resp.json();
}

export async function updateStoredSessionCard(sessionId: string, cardId: string, card: PersistedCard): Promise<void> {
  const resp = await authFetch(
    `${API_BASE}/session-store/${encodeURIComponent(sessionId)}/cards/${encodeURIComponent(cardId)}`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ card }),
    }
  );
  if (!resp.ok) throw new ApiError(resp.status, await resp.text());
}

/** A scan the server hosts: the full-resolution original, rotatable in place. */
export const isServerHostedScan = (preview: string | undefined | null): preview is string =>
  !!preview && preview.startsWith("/uploads/");

/**
 * Rotate a server-hosted scan (`/uploads/...`) `quarterTurns` * 90° clockwise,
 * in place.
 *
 * Returns a cache-busted URL for display only — the stored preview path is
 * unchanged, so the card keeps pointing at the full-resolution original
 * instead of the downsized thumbnail a canvas rotation would leave behind.
 */
export async function rotateStoredPreview(preview: string, quarterTurns = 1): Promise<string> {
  const resp = await authFetch(`${API_BASE}/session-store/rotate-preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ preview, quarter_turns: quarterTurns }),
  });
  if (!resp.ok) throw new ApiError(resp.status, await resp.text());
  const data = await resp.json();
  return `${preview}?v=${data.version}`;
}

/**
 * Locate the card within a server-hosted scan: four [x, y] corners as fractions
 * of the image, clockwise from top-left — null when the backend can't find one.
 *
 * The card drifts a few percent inside the scan frame and lands a degree or two
 * off square, neither of which shows until something magnifies one line of it
 * (see `@/lib/identityStrip`).
 */
export async function getScanCardQuad(preview: string): Promise<[number, number][] | null> {
  // A rotated preview carries a ?v= cache-buster the server would read as part
  // of the filename.
  const path = preview.split("?")[0];
  const params = new URLSearchParams({ preview: path });
  const resp = await authFetch(`${API_BASE}/session-store/scan-card-quad?${params}`);
  if (!resp.ok) throw new Error(`Scan card quad failed: ${resp.status}`);
  const data = await resp.json();
  return data.quad ?? null;
}

/**
 * Fit the matched card's image onto a scan, in card space: two rows of
 * `[a, b, tx]` carrying a catalog-space point to the same printing on the scan.
 *
 * Null whenever the server could not fit it safely, which simply means no
 * correction — the quad alone is what the strip had before this existed.
 */
export async function getScanMatchAlignment(
  preview: string,
  match: string
): Promise<[number, number, number][] | null> {
  const params = new URLSearchParams({ preview: preview.split("?")[0], match });
  const resp = await authFetch(`${API_BASE}/session-store/scan-match-alignment?${params}`);
  if (!resp.ok) throw new Error(`Scan/match alignment failed: ${resp.status}`);
  const data = await resp.json();
  return data.affine ?? null;
}

export async function reidentifyErrors(sessionId: string): Promise<{ reidentified: number; stillFailed: number }> {
  const resp = await authFetch(`${API_BASE}/session-store/${encodeURIComponent(sessionId)}/reidentify-errors`, {
    method: "POST",
  });
  if (!resp.ok) {
    throw new ApiError(resp.status, await resp.text());
  }
  const data = await resp.json();
  return { reidentified: data.reidentified, stillFailed: data.stillFailed };
}

// ---------------------------------------------------------------------------
// Server-side ingest — upload once, the backend identifies in the background
// ---------------------------------------------------------------------------

export interface CreateIngestOptions {
  name: string;
  mode: UploadMode;
  game: string;
  language: string;
  verifySet: boolean;
  setIds: string[];
  chaosSort?: { locationLabel: string; startNumber: number };
  settings: EbayExportSettings;
}

/** Create the (empty, `identifying`) session row before any scan is uploaded. */
export async function createIngestSession(options: CreateIngestOptions): Promise<string> {
  const resp = await authFetch(`${API_BASE}/session-store/ingest`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...options, chaosSort: options.chaosSort ?? null }),
  });
  if (!resp.ok) throw new ApiError(resp.status, await resp.text());
  return (await resp.json()).sessionId;
}

/**
 * Upload one chunk of a drop. `startIndex` is the position of `files[0]` in the
 * whole (filename-sorted) drop — pairing and chaos-sort slots are derived from
 * it, so chunks can be uploaded concurrently and land out of order.
 */
export async function uploadScanChunk(sessionId: string, startIndex: number, files: File[]): Promise<void> {
  const form = new FormData();
  form.append("start_index", String(startIndex));
  for (const file of files) form.append("files", file, file.name);

  const resp = await authFetch(`${API_BASE}/session-store/${encodeURIComponent(sessionId)}/scans`, {
    method: "POST",
    body: form,
  });
  if (!resp.ok) throw new ApiError(resp.status, await resp.text());
}

export interface IngestStartResult {
  added: number;
  cardCount: number;
  restoredMarkers: number;
  pending: number;
}

/**
 * Turn the uploaded scans into pending cards and start identifying them.
 *
 * Also the resume path for a drop whose job stopped early: the server only adds
 * placeholders for scans no card owns yet, so calling this on a half-finished
 * session picks up where it left off rather than duplicating it.
 */
export async function startIngest(sessionId: string): Promise<IngestStartResult> {
  const resp = await authFetch(`${API_BASE}/session-store/${encodeURIComponent(sessionId)}/ingest/start`, {
    method: "POST",
  });
  if (!resp.ok) throw new ApiError(resp.status, await resp.text());
  return resp.json();
}

/**
 * Swap front and back on uploaded cards and re-identify them from the new
 * front. Pass no ids to swap the whole session (a box scanned backs-first).
 * Cards without both scans on the server come back as `skipped`.
 */
export async function swapCardSides(
  sessionId: string,
  cardIds: string[] = []
): Promise<{ swapped: number; skipped: number }> {
  const resp = await authFetch(`${API_BASE}/session-store/${encodeURIComponent(sessionId)}/swap-sides`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cardIds }),
  });
  if (!resp.ok) throw new ApiError(resp.status, await resp.text());
  return resp.json();
}

export async function skipPendingCards(
  sessionId: string,
  cardIds: string[] = []
): Promise<{ skipped: number; pending: number }> {
  const resp = await authFetch(`${API_BASE}/session-store/${encodeURIComponent(sessionId)}/ingest/skip`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cardIds }),
  });
  if (!resp.ok) throw new ApiError(resp.status, await resp.text());
  return resp.json();
}

export async function getIngestProgress(sessionId: string): Promise<SessionProgress | undefined> {
  const resp = await authFetch(`${API_BASE}/session-store/${encodeURIComponent(sessionId)}/status`);
  if (resp.status === 404) return undefined;
  if (!resp.ok) throw new Error(`Get session status failed: ${resp.status}`);
  return resp.json();
}

export interface ActiveIngest extends SessionProgress {
  id: string;
  name: string;
}

export async function getActiveIngests(): Promise<ActiveIngest[]> {
  const resp = await authFetch(`${API_BASE}/session-store/ingest/active`);
  if (!resp.ok) throw new Error(`List active sessions failed: ${resp.status}`);
  return (await resp.json()).sessions;
}

export async function getSessionSummariesPage(
  offset: number,
  limit: number,
  platform?: string
): Promise<{ summaries: SessionSummary[]; hasMore: boolean }> {
  const params = new URLSearchParams({
    offset: String(offset),
    limit: String(limit),
  });
  if (platform && platform !== "all") {
    params.set("platform", platform);
  }
  const resp = await authFetch(`${API_BASE}/session-store/?${params}`);
  if (!resp.ok) {
    throw new Error(`List sessions failed: ${resp.status}`);
  }
  const data = await resp.json();
  return { summaries: data.summaries, hasMore: data.has_more };
}

export async function getSessionIds(platform?: string): Promise<string[]> {
  const params = new URLSearchParams();
  if (platform && platform !== "all") {
    params.set("platform", platform);
  }
  const resp = await authFetch(`${API_BASE}/session-store/ids?${params}`);
  if (!resp.ok) {
    throw new Error(`List session IDs failed: ${resp.status}`);
  }
  const data = await resp.json();
  return data.ids;
}

export async function deleteSession(id: string): Promise<void> {
  const resp = await authFetch(`${API_BASE}/session-store/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  // 404 is fine – session may already be gone
  if (!resp.ok && resp.status !== 404) {
    throw new Error(`Delete session failed: ${resp.status}`);
  }
  if (getActiveSessionId() === id) {
    clearActiveSessionId();
  }
}

export async function getGlobalLastPublishedScheduledTime(): Promise<string | undefined> {
  const resp = await authFetch(`${API_BASE}/session-store/last-published-time`);
  if (!resp.ok) return undefined;
  const data = await resp.json();
  return data.last_published_scheduled_time ?? undefined;
}

// ---------------------------------------------------------------------------
// Active session id – stays in localStorage (per-tab convenience only)
// ---------------------------------------------------------------------------

export function getActiveSessionId(): string | null {
  return localStorage.getItem(ACTIVE_SESSION_KEY);
}

export function setActiveSessionId(id: string): void {
  localStorage.setItem(ACTIVE_SESSION_KEY, id);
}

export function clearActiveSessionId(): void {
  localStorage.removeItem(ACTIVE_SESSION_KEY);
}

// ---------------------------------------------------------------------------
// Card image store (IndexedDB) – large blobs stay browser-local
// ---------------------------------------------------------------------------

const FULL_RES_BYTE_THRESHOLD = 37_500;

const FULL_RES_THRESHOLD = 50_000;
function isFullRes(dataURL: string): boolean {
  const commaIdx = dataURL.indexOf(",");
  return commaIdx >= 0 && dataURL.length - commaIdx > FULL_RES_THRESHOLD;
}

async function resizeBlobForPreview(blob: Blob, maxDim = 200, quality = 0.6): Promise<string> {
  const bitmap = await createImageBitmap(blob);
  const { width, height } = bitmap;
  const scale = width <= maxDim && height <= maxDim ? 1 : Math.min(maxDim / width, maxDim / height);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  canvas.getContext("2d")?.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  return canvas.toDataURL("image/jpeg", quality);
}

export function blobToDataURL(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onloadend = () => resolve(reader.result as string);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

async function writeFullResToImageStore(records: { id: string; data: Blob }[]): Promise<void> {
  if (records.length === 0) return;
  try {
    const db = await openDB();
    try {
      const store = storeTx(db, IMAGE_STORE_NAME, "readwrite");
      for (const rec of records) store.put(rec);
      await wrapTx(store.transaction);
    } finally {
      db.close();
    }
  } catch (e) {
    console.warn("card_images write failed:", e);
  }
}

async function readStoredImage(cardId: string): Promise<Blob | null> {
  try {
    const db = await getReadDB();
    const rec = await wrap<{ id: string; data: Blob | string } | undefined>(
      storeTx(db, IMAGE_STORE_NAME, "readonly").get(cardId)
    );
    if (!rec?.data) return null;
    return typeof rec.data === "string" ? dataURLtoBlob(rec.data) : rec.data;
  } catch (e) {
    _cachedReadDB = null;
    console.warn("card_images read failed:", e);
    return null;
  }
}

export async function getCardFullPreview(cardId: string): Promise<string | null> {
  const blob = await readStoredImage(cardId);
  return blob ? URL.createObjectURL(blob) : null;
}

/**
 * Park a card's full-resolution scan in IndexedDB right now, under the same id
 * re-identification reads it back from.
 *
 * A browser-side rotation has to write through here rather than wait for the
 * next session save: the save only parks a blob that is over the full-res
 * threshold, so rotating an already-downsized preview leaves the *old*
 * orientation in the store — and a rescan started before the save lands reads
 * that copy in preference to the preview, quietly re-identifying the image the
 * rotation was meant to replace.
 */
export async function storeCardFullPreview(id: string, blob: Blob): Promise<void> {
  await writeFullResToImageStore([{ id, data: blob }]);
}

/**
 * Exchange the two full-res scans a card has parked in IndexedDB, so they stay
 * on the same side as the previews after a flip.
 *
 * Re-identification reads `getCardFullPreview(cardId)` in preference to the
 * card's preview — the preview is a thumbnail, too small to read a collector
 * line off. Leaving these records in place would therefore rescan the very
 * image the flip was meant to stop using. Sessions ingested on the server keep
 * no records here and their previews are already full resolution, so this is a
 * no-op for them.
 */
export async function swapStoredCardImages(cardId: string): Promise<void> {
  const backId = `${cardId}_back`;
  const [front, back] = await Promise.all([readStoredImage(cardId), readStoredImage(backId)]);
  if (!front && !back) return;
  try {
    const db = await openDB();
    try {
      const store = storeTx(db, IMAGE_STORE_NAME, "readwrite");
      if (back) store.put({ id: cardId, data: back });
      else store.delete(cardId);
      if (front) store.put({ id: backId, data: front });
      else store.delete(backId);
      await wrapTx(store.transaction);
    } finally {
      db.close();
    }
  } catch (e) {
    console.warn("card_images swap failed:", e);
  }
}

/**
 * Turn a live `blob:` url into the value we persist: a data-uri thumbnail, with
 * the full-res original parked in IndexedDB when it is big enough to matter.
 *
 * Returns null when the scan can't be read at all — the url was revoked before
 * this save ran (a rotate/replace/swap racing the save) and no full-res copy
 * from an earlier save survives. Callers MUST keep the card's existing value in
 * that case: persisting "" for a failed read silently destroys the only
 * remaining pointer to that scan, which is how backs went missing from
 * pre-server-ingest sessions.
 */
async function serializePreview(
  blobUrl: string,
  id: string,
  fullResRecords: { id: string; data: Blob }[]
): Promise<string | null> {
  let blob: Blob | null;
  try {
    blob = await fetch(blobUrl).then((r) => r.blob());
  } catch {
    blob = null;
  }
  if (!blob || blob.size === 0) {
    // The url is dead. An earlier save may have parked the full-res original
    // under this id — that copy is the scan now, so persist a thumbnail of it.
    blob = await readStoredImage(id);
    if (!blob) {
      console.warn(`scan ${id} could not be read for save (revoked blob url); keeping the previous value`);
      return null;
    }
  }
  if (blob.size > FULL_RES_BYTE_THRESHOLD) {
    fullResRecords.push({ id, data: blob });
    return resizeBlobForPreview(blob);
  }
  return blobToDataURL(blob);
}

export async function serializeCards(cards: CardEntry[]): Promise<PersistedCard[]> {
  const fullResRecords: { id: string; data: Blob }[] = [];

  const persisted = await Promise.all(
    cards
      // "pending" cards belong to a session whose server-side ingest job is
      // still running. Dropping them here would delete the job's own
      // placeholders out from under it (see the identifying-session guard in
      // useAppState.scheduleSave, which should stop us getting this far).
      .filter((c) => c.status === "identified" || c.status === "error" || c.status === "pending")
      .map(async (c) => {
        let preview = c.preview;
        if (preview.startsWith("blob:")) {
          preview = (await serializePreview(preview, c.id, fullResRecords)) ?? preview;
        } else if (preview && isFullRes(preview)) {
          fullResRecords.push({ id: c.id, data: dataURLtoBlob(preview) });
          preview = await resizeBlobForPreview(dataURLtoBlob(preview));
        }

        let backPreview = c.backPreview;
        if (backPreview?.startsWith("blob:")) {
          backPreview = (await serializePreview(backPreview, `${c.id}_back`, fullResRecords)) ?? backPreview;
        } else if (backPreview && isFullRes(backPreview)) {
          fullResRecords.push({ id: `${c.id}_back`, data: dataURLtoBlob(backPreview) });
          backPreview = await resizeBlobForPreview(dataURLtoBlob(backPreview));
        }

        return {
          id: c.id,
          preview,
          backPreview,
          sessionId: c.sessionId,
          status: c.status as "identified" | "error" | "pending",
          result: c.result,
          listing: c.listing,
          storage: c.storage,
          // Server-owned, never read here -- but dropping them severs the card
          // from its uploaded scans, which is what once left a stalled drop
          // unresumable and swap-sides a no-op.
          ingestFront: c.ingestFront,
          ingestBack: c.ingestBack,
          errorReason: c.errorReason,
        };
      })
  );

  await writeFullResToImageStore(fullResRecords);
  return persisted;
}

function dataURLtoBlob(dataURL: string): Blob {
  const [header, data] = dataURL.split(",");
  const mime = header.match(/:(.*?);/)?.[1] ?? "image/jpeg";
  const binary = atob(data);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type: mime });
}

const _JAPANESE_KEY_SUFFIX = "_japanese";

// Older saved sessions stored Japanese variant prices under keys that kept the
// TCGCSV " - Japanese" suffix snake-cased in (e.g. "poke_ball_holofoil_japanese",
// bare "japanese" for the Japanese Normal). Those keys aren't recognized by the
// finish dropdown or per-variant price lookups, so Poke Ball / Master Ball Holo
// silently disappeared. Re-key them to the canonical variant key on load so old
// sessions self-heal without a manual price refresh.
function _canonicalizeJapanesePriceKeys(prices: CardPrices | undefined): CardPrices | undefined {
  if (!prices || typeof prices !== "object") return prices;
  let changed = false;
  const out: CardPrices = {};
  for (const [key, price] of Object.entries(prices)) {
    let field = key;
    if (key === _JAPANESE_KEY_SUFFIX.slice(1)) {
      field = "normal";
    } else if (key.endsWith(_JAPANESE_KEY_SUFFIX)) {
      field = key.slice(0, -_JAPANESE_KEY_SUFFIX.length) || "normal";
    }
    if (field !== key) changed = true;
    // Prefer the entry that carries a market price (a real variant beats a
    // market-less stub) when two keys collapse to the same field.
    const existing = out[field];
    if (existing == null || (existing.market == null && price?.market != null)) {
      out[field] = price;
    }
  }
  return changed ? out : prices;
}

function _canonicalizeCardPrices(card: Card): Card {
  if (!card.tcgplayer_prices) return card;
  const canon = _canonicalizeJapanesePriceKeys(card.tcgplayer_prices);
  return canon === card.tcgplayer_prices ? card : { ...card, tcgplayer_prices: canon };
}

function _canonicalizeEntryPrices(p: PersistedCard): PersistedCard {
  const result = p.result
    ? {
        ...p.result,
        top_match: { ...p.result.top_match, card: _canonicalizeCardPrices(p.result.top_match.card) },
        alternatives: p.result.alternatives.map((a) => ({ ...a, card: _canonicalizeCardPrices(a.card) })),
      }
    : p.result;
  const listing = p.listing?.card ? { ...p.listing, card: _canonicalizeCardPrices(p.listing.card) } : p.listing;
  return { ...p, result, listing };
}

export async function deserializeCards(persisted: PersistedCard[]): Promise<CardEntry[]> {
  const placeholder = new File([], "restored");
  const fullResRecords: { id: string; data: Blob }[] = [];

  const cards = persisted.map((raw) => {
    const p = _canonicalizeEntryPrices(raw);
    let preview = p.preview;
    if (preview && preview.startsWith("data:")) {
      if (isFullRes(preview)) {
        fullResRecords.push({ id: p.id, data: dataURLtoBlob(preview) });
      }
      try {
        preview = URL.createObjectURL(dataURLtoBlob(preview));
      } catch {
        /* keep original */
      }
    }
    let backPreview = p.backPreview;
    if (backPreview && backPreview.startsWith("data:")) {
      if (isFullRes(backPreview)) {
        fullResRecords.push({ id: `${p.id}_back`, data: dataURLtoBlob(backPreview) });
      }
      try {
        backPreview = URL.createObjectURL(dataURLtoBlob(backPreview));
      } catch {
        /* keep original */
      }
    }
    return { ...p, preview, backPreview, file: placeholder };
  });

  await writeFullResToImageStore(fullResRecords);
  return cards;
}
