// Background service worker.
//
// Its only job is the optional "localhost bridge": fetch the most recently
// exported TCGplayer CSV from the local Pokemon Card Lister backend. We do this
// here (not in the content script) because the service worker can fetch
// 127.0.0.1 using the extension's host_permissions, which bypasses page CORS.
// No cookies, no auth — it just reads a CSV the user already exported.

const BACKEND_BASE = "http://127.0.0.1:8000";
const CSV_PATH = "/api/export/tcgplayer/csv/latest";
const REMOVAL_CSV_PATH = "/api/tcgplayer/removal-csv/latest";
const CLAIM_AUTOFILL_PATH = "/api/inventory/claims/autofill/active";
const FETCH_TIMEOUT_MS = 3000;

async function fetchBackendCsv() {
  const url = BACKEND_BASE + CSV_PATH;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      signal: controller.signal,
      headers: { Accept: "text/csv" },
      cache: "no-store",
    });
    if (res.status === 404) {
      return {
        ok: false,
        reason: "no-export",
        error: "The app hasn't exported a TCGplayer CSV yet.",
      };
    }
    if (!res.ok) {
      return {
        ok: false,
        reason: "bad-status",
        error: `Local app returned HTTP ${res.status}.`,
      };
    }
    const text = await res.text();
    if (!text || !text.trim()) {
      return { ok: false, reason: "empty", error: "Local app returned an empty CSV." };
    }
    // The backend echoes the name the browser saved the export under
    // (e.g. tcgplayer_bulk_export_2026-07-17.csv) via Content-Disposition.
    const disposition = res.headers.get("content-disposition") || "";
    const nameMatch = disposition.match(/filename="?([^";]+)"?/i);
    return {
      ok: true,
      text,
      filename: (nameMatch && nameMatch[1].trim()) || "tcgplayer_pokemon_inventory.csv",
      modifiedAt: res.headers.get("last-modified") || "",
    };
  } catch (e) {
    const aborted = e && e.name === "AbortError";
    return {
      ok: false,
      reason: aborted ? "timeout" : "unreachable",
      error: aborted
        ? "Local app timed out."
        : "Local app not reachable on 127.0.0.1:8000.",
    };
  } finally {
    clearTimeout(timer);
  }
}

// The removal-CSV bridge: fetch the most recently generated removal/correction
// CSV (produced when the app dumps a section or bulk-removes inventory). Same
// posture as the inventory CSV — read-only, no cookies, no auth.
async function fetchRemovalCsv() {
  const url = BACKEND_BASE + REMOVAL_CSV_PATH;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      signal: controller.signal,
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (res.status === 404) {
      return {
        ok: false,
        reason: "no-removal",
        error: "The app hasn't generated a removal CSV yet.",
      };
    }
    if (!res.ok) {
      return {
        ok: false,
        reason: "bad-status",
        error: `Local app returned HTTP ${res.status}.`,
      };
    }
    const data = await res.json();
    if (!data || !data.csv || !data.csv.trim()) {
      return { ok: false, reason: "empty", error: "Local app returned an empty removal CSV." };
    }
    return {
      ok: true,
      id: data.id,
      text: data.csv,
      label: data.label || "",
      createdAt: data.created_at || "",
      filename: "tcgplayer_removal.csv",
    };
  } catch (e) {
    const aborted = e && e.name === "AbortError";
    return {
      ok: false,
      reason: aborted ? "timeout" : "unreachable",
      error: aborted
        ? "Local app timed out."
        : "Local app not reachable on 127.0.0.1:8000.",
    };
  } finally {
    clearTimeout(timer);
  }
}

// The submission handshake: tell the local app the Seller Portal confirmed a
// removal was submitted (the content script saw the portal's success dialog
// after the user clicked Move To Live). The app marks the CSV consumed so it
// isn't offered again.
async function confirmRemovalSubmitted(csvId) {
  const url = `${BACKEND_BASE}/api/tcgplayer/removal-csv/${csvId}/submitted`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      method: "POST",
      signal: controller.signal,
      headers: { Accept: "application/json" },
    });
    if (!res.ok) {
      return { ok: false, reason: "bad-status", error: `Local app returned HTTP ${res.status}.` };
    }
    return { ok: true };
  } catch (e) {
    const aborted = e && e.name === "AbortError";
    return {
      ok: false,
      reason: aborted ? "timeout" : "unreachable",
      error: aborted ? "Local app timed out." : "Local app not reachable on 127.0.0.1:8000.",
    };
  } finally {
    clearTimeout(timer);
  }
}

// The claim-autofill bridge: fetch the "armed" lost-package claim (JSON) the app
// queued, so the content script can fill the PIP/ShipCover form. Same 127.0.0.1
// host-permission trick as the CSV bridge — bypasses page CORS, no cookies/auth.
async function fetchClaimAutofill() {
  const url = BACKEND_BASE + CLAIM_AUTOFILL_PATH;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      signal: controller.signal,
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!res.ok) {
      return { ok: false, reason: "bad-status", error: `Local app returned HTTP ${res.status}.` };
    }
    const data = await res.json();
    if (!data || !data.armed) {
      return { ok: false, reason: "not-armed", error: "No claim queued. In the app, click Autofill on a claim." };
    }
    return { ok: true, claim: data };
  } catch (e) {
    const aborted = e && e.name === "AbortError";
    return {
      ok: false,
      reason: aborted ? "timeout" : "unreachable",
      error: aborted ? "Local app timed out." : "Local app not reachable on 127.0.0.1:8000.",
    };
  } finally {
    clearTimeout(timer);
  }
}

// The SKU-catalog bridge: push a captured Seller Portal pricing export to the
// local app, which merges the rows (new SKUs for new sets) into its bundled
// SKU catalog CSVs. Longer timeout than the read paths — merging into a
// 220k-row file takes a few seconds.
const SKU_MERGE_PATH = "/api/tcgplayer/sku-catalog/merge";
const SKU_MERGE_TIMEOUT_MS = 30000;

async function pushSkuCsv(csvText) {
  if (!csvText || !csvText.trim()) {
    return { ok: false, reason: "empty", error: "No CSV text to push." };
  }
  const url = BACKEND_BASE + SKU_MERGE_PATH;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), SKU_MERGE_TIMEOUT_MS);
  try {
    const formData = new FormData();
    formData.append("file", new File([csvText], "sku_export.csv", { type: "text/csv" }));
    const res = await fetch(url, {
      method: "POST",
      body: formData,
      signal: controller.signal,
    });
    let data = null;
    try {
      data = await res.json();
    } catch (e) {
      data = null;
    }
    if (!res.ok) {
      const detail = data && data.detail ? data.detail : `Local app returned HTTP ${res.status}.`;
      return { ok: false, reason: "bad-status", error: detail };
    }
    return { ok: true, result: data };
  } catch (e) {
    const aborted = e && e.name === "AbortError";
    return {
      ok: false,
      reason: aborted ? "timeout" : "unreachable",
      error: aborted ? "Local app timed out merging the CSV." : "Local app not reachable on 127.0.0.1:8000.",
    };
  } finally {
    clearTimeout(timer);
  }
}

// ── Mark-as-shipped bridge ──────────────────────────────────────────────────
//
// src/shipping.js used to fetch 127.0.0.1 directly from the content script.
// That fails: an MV3 content script's fetch carries the PAGE's origin, so it is
// subject to page CORS, and the backend only allows the app's own localhost
// origins — sellerportal.tcgplayer.com was rejected at preflight and every call
// surfaced as a bare "Failed to fetch". Only the service worker can reach
// 127.0.0.1 under host_permissions, so the run rides these three messages.
const SHIPPING_BASE_PATH = "/api/tcgplayer/shipping-run";

async function shippingRequest(path, options) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(BACKEND_BASE + SHIPPING_BASE_PATH + path, {
      signal: controller.signal,
      cache: "no-store",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      ...(options || {}),
    });
    if (!res.ok) {
      return { ok: false, reason: "bad-status", error: `Local app returned HTTP ${res.status}.` };
    }
    let data = null;
    try {
      data = await res.json();
    } catch (e) {
      data = null;
    }
    return { ok: true, data };
  } catch (e) {
    const aborted = e && e.name === "AbortError";
    return {
      ok: false,
      reason: aborted ? "timeout" : "unreachable",
      error: aborted ? "Local app timed out." : "Local app not reachable on 127.0.0.1:8000.",
    };
  } finally {
    clearTimeout(timer);
  }
}

async function fetchShippingRun() {
  const res = await shippingRequest("/active");
  if (!res.ok) return res;
  const data = res.data || {};
  return { ok: true, armed: !!data.armed, runId: data.run_id || null, orderIds: data.order_ids || [] };
}

function markShippingRunRunning(runId) {
  if (!runId) return Promise.resolve({ ok: false, reason: "no-run", error: "No shipping run id." });
  return shippingRequest(`/${encodeURIComponent(runId)}/running`, { method: "POST", body: "{}" });
}

// One endpoint closes a run either way: `error` fails it, `unconfirmed` names
// the orders we never found on the page and therefore never shipped.
function completeShippingRun(runId, unconfirmed, error) {
  if (!runId) return Promise.resolve({ ok: false, reason: "no-run", error: "No shipping run id." });
  return shippingRequest(`/${encodeURIComponent(runId)}/complete`, {
    method: "POST",
    body: JSON.stringify({ error: error || null, unconfirmed: unconfirmed || [] }),
  });
}

// ── One tab per run ─────────────────────────────────────────────────────────
//
// Both drivers (shipping.js, fulfillment.js) load on EVERY Seller Portal Orders
// page and poll for an armed run, so any Orders tab left open from an earlier
// action will happily claim the next run too. Two tabs then drive the same run
// at once: two select-alls, two Pull Sheet clicks, two packing-slip requests
// racing each other's downloads.
//
// The worker is the only single instance in the extension, so it hands a run to
// the first tab that asks and tells every other tab there is nothing armed. The
// claim is released when the tab goes away, so a reloaded or closed driver
// doesn't strand the run.
const runClaims = new Map(); // `${kind}:${runId}` -> tabId

function claimRun(kind, runId, tabId) {
  if (!runId) return true;
  const key = `${kind}:${runId}`;
  const holder = runClaims.get(key);
  if (holder === undefined || holder === tabId) {
    runClaims.set(key, tabId);
    return true;
  }
  return false;
}

if (chrome.tabs?.onRemoved) {
  chrome.tabs.onRemoved.addListener((tabId) => {
    for (const [key, holder] of runClaims) {
      if (holder === tabId) runClaims.delete(key);
    }
  });
}

// ── One-button order fulfillment bridge ─────────────────────────────────────
//
// The app "arms" a fulfillment run and opens the Seller Portal Orders tab; the
// Orders-page content script (src/fulfillment.js) drives the portal's own Pull
// Sheet / Packing Slip controls and rides these three messages back to the app.
// Same posture as everything else: no cookies, no auth, only 127.0.0.1.
const FULFILLMENT_BASE_PATH = "/api/tcgplayer/fulfillment-run";
// The pull-sheet POST actually imports the CSV (marks cards sold + resolves
// storage), so — like pushSkuCsv — it gets a longer timeout than the read paths.
const FULFILLMENT_IMPORT_TIMEOUT_MS = 30000;

// GET /fulfillment-run/active → {armed, run_id}. The Orders content script polls
// this to learn whether the app is waiting on a run (and which one).
async function fetchFulfillmentRun() {
  const url = BACKEND_BASE + FULFILLMENT_BASE_PATH + "/active";
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      signal: controller.signal,
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!res.ok) {
      return { ok: false, reason: "bad-status", error: `Local app returned HTTP ${res.status}.` };
    }
    const data = await res.json();
    return { ok: true, armed: !!(data && data.armed), runId: (data && data.run_id) || null };
  } catch (e) {
    const aborted = e && e.name === "AbortError";
    return {
      ok: false,
      reason: aborted ? "timeout" : "unreachable",
      error: aborted ? "Local app timed out." : "Local app not reachable on 127.0.0.1:8000.",
    };
  } finally {
    clearTimeout(timer);
  }
}

// Multipart POST /fulfillment-run/{runId}/pullsheet with the captured CSV. The
// app imports it and returns a summary.
async function pushPullsheetCsv(runId, csvText) {
  if (!runId) return { ok: false, reason: "no-run", error: "No fulfillment run id." };
  if (!csvText || !csvText.trim()) return { ok: false, reason: "empty", error: "No pull-sheet CSV to push." };
  const url = `${BACKEND_BASE}${FULFILLMENT_BASE_PATH}/${encodeURIComponent(runId)}/pullsheet`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FULFILLMENT_IMPORT_TIMEOUT_MS);
  try {
    const formData = new FormData();
    formData.append("file", new File([csvText], "tcgplayer_pull_sheet.csv", { type: "text/csv" }));
    const res = await fetch(url, { method: "POST", body: formData, signal: controller.signal });
    let data = null;
    try {
      data = await res.json();
    } catch (e) {
      data = null;
    }
    if (!res.ok) {
      const detail = data && data.detail ? data.detail : `Local app returned HTTP ${res.status}.`;
      return { ok: false, reason: "bad-status", error: detail };
    }
    return { ok: true, result: data };
  } catch (e) {
    const aborted = e && e.name === "AbortError";
    return {
      ok: false,
      reason: aborted ? "timeout" : "unreachable",
      error: aborted ? "Local app timed out importing the pull sheet." : "Local app not reachable on 127.0.0.1:8000.",
    };
  } finally {
    clearTimeout(timer);
  }
}

// POST /fulfillment-run/{runId}/complete — tell the app the run finished (and
// whether packing slips were printed) so its inline status flips to done.
async function confirmFulfillmentDone(runId, slipsPrinted) {
  if (!runId) return { ok: false, reason: "no-run", error: "No fulfillment run id." };
  const url = `${BACKEND_BASE}${FULFILLMENT_BASE_PATH}/${encodeURIComponent(runId)}/complete`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      method: "POST",
      signal: controller.signal,
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ slips_printed: !!slipsPrinted }),
    });
    if (!res.ok) {
      return { ok: false, reason: "bad-status", error: `Local app returned HTTP ${res.status}.` };
    }
    return { ok: true };
  } catch (e) {
    const aborted = e && e.name === "AbortError";
    return {
      ok: false,
      reason: aborted ? "timeout" : "unreachable",
      error: aborted ? "Local app timed out." : "Local app not reachable on 127.0.0.1:8000.",
    };
  } finally {
    clearTimeout(timer);
  }
}

async function printPackingSlipPdf(pdfBase64) {
  if (!pdfBase64) return { ok: false, reason: "empty", error: "No packing-slip PDF captured." };
  const url = `${BACKEND_BASE}/api/inventory/orders/print-document-pdf`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FULFILLMENT_IMPORT_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      method: "POST",
      signal: controller.signal,
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ label_pdf_base64: pdfBase64 }),
    });
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) return { ok: false, reason: "bad-status", error: (data && data.detail) || `HTTP ${res.status}` };
    return { ok: true, result: data };
  } catch (e) {
    return { ok: false, reason: "unreachable", error: "Could not send the packing slip to the local printer." };
  } finally {
    clearTimeout(timer);
  }
}

async function printEbayLabelPdf(pdfBase64) {
  if (!pdfBase64) return { ok: false, reason: "empty", error: "No eBay label PDF captured." };
  const url = `${BACKEND_BASE}/api/inventory/orders/print-label`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FULFILLMENT_IMPORT_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      method: "POST",
      signal: controller.signal,
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ label_pdf_base64: pdfBase64 }),
    });
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) return { ok: false, reason: "bad-status", error: (data && data.detail) || `HTTP ${res.status}` };
    return { ok: true, result: data };
  } catch (e) {
    return { ok: false, reason: "unreachable", error: "Could not send the eBay label to FlashLabel Pro." };
  } finally {
    clearTimeout(timer);
    // A captured label PDF is eBay's post-purchase success signal. Refresh the
    // local order cache before notifying the app so shipped orders disappear
    // from Awaiting Shipment without a manual refresh.
    try {
      await fetch(`${BACKEND_BASE}/api/inventory/orders?days=30&force=true`, {
        headers: { Accept: "application/json" },
      });
    } catch (e) {
      // Printing must still report its own result if the cleanup refresh fails.
    }
  }
}

// The backend waits up to 30s for TCGPlayer's download, then up to 90s for
// CUPS to confirm the job on a paper printer. Abort must sit above that sum or
// we report a failure for slips that are still on their way out of the printer.
const PACKING_SLIP_FETCH_TIMEOUT_MS = 150000;

async function waitAndPrintPackingSlipDownload(notBeforeMs) {
  const url = `${BACKEND_BASE}/api/inventory/orders/wait-print-packing-slip`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), PACKING_SLIP_FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      method: "POST",
      signal: controller.signal,
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ not_before_ms: notBeforeMs }),
    });
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) return { ok: false, reason: "bad-status", error: (data && data.detail) || `HTTP ${res.status}` };
    return { ok: true, result: data };
  } catch (e) {
    return { ok: false, reason: "timeout", error: "Timed out waiting for the downloaded packing slip." };
  } finally {
    clearTimeout(timer);
  }
}

// Finish a run without the TCGPlayer tab. Once the Packing Slip menu item is
// clicked the download is TCGPlayer's problem and the print is the backend's,
// so nothing left here needs the page — the tab closes and this worker carries
// the wait, the print, and the run completion to the end on its own.
async function finishFulfillmentInBackground(runId, notBeforeMs, packingRequested) {
  let printed = false;
  if (packingRequested) {
    const printResult = await waitAndPrintPackingSlipDownload(notBeforeMs);
    printed = !!printResult.ok;
    if (!printed) console.warn("PCL: packing-slip printing failed:", printResult.error);
  }
  const confirmed = await confirmFulfillmentDone(runId, printed);
  if (!confirmed.ok) console.warn("PCL: could not complete the run:", confirmed.error);
  return { ok: true, printed };
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "FETCH_BACKEND_CSV") {
    fetchBackendCsv().then(sendResponse);
    return true; // keep the message channel open for the async response
  }
  if (msg && msg.type === "FETCH_REMOVAL_CSV") {
    fetchRemovalCsv().then(sendResponse);
    return true;
  }
  if (msg && msg.type === "CONFIRM_REMOVAL_SUBMITTED") {
    confirmRemovalSubmitted(msg.csvId).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "PUSH_SKU_CSV") {
    pushSkuCsv(msg.csvText).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "FETCH_CLAIM_AUTOFILL") {
    fetchClaimAutofill().then(sendResponse);
    return true;
  }
  if (msg && msg.type === "FETCH_SHIPPING_RUN") {
    fetchShippingRun()
      .then((run) =>
        run.ok && run.armed && !claimRun("shipping", run.runId, _sender.tab && _sender.tab.id)
          ? { ok: true, armed: false }
          : run
      )
      .then(sendResponse);
    return true;
  }
  if (msg && msg.type === "SHIPPING_RUN_RUNNING") {
    markShippingRunRunning(msg.runId).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "COMPLETE_SHIPPING_RUN") {
    completeShippingRun(msg.runId, msg.unconfirmed, msg.error).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "FETCH_FULFILLMENT_RUN") {
    fetchFulfillmentRun()
      .then((run) =>
        run.ok && run.armed && !claimRun("fulfillment", run.runId, _sender.tab && _sender.tab.id)
          ? { ok: true, armed: false }
          : run
      )
      .then(sendResponse);
    return true;
  }
  if (msg && msg.type === "PUSH_PULLSHEET_CSV") {
    pushPullsheetCsv(msg.runId, msg.csvText).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "CONFIRM_FULFILLMENT_DONE") {
    confirmFulfillmentDone(msg.runId, msg.slipsPrinted).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "PRINT_PACKING_SLIP_PDF") {
    printPackingSlipPdf(msg.pdfBase64).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "WAIT_AND_PRINT_PACKING_SLIP_DOWNLOAD") {
    waitAndPrintPackingSlipDownload(msg.notBeforeMs).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "FINISH_FULFILLMENT_IN_BACKGROUND") {
    finishFulfillmentInBackground(msg.runId, msg.notBeforeMs, msg.packingRequested).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "PRINT_EBAY_LABEL_PDF") {
    printEbayLabelPdf(msg.pdfBase64).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "EBAY_LABEL_DOWNLOAD_STARTED") {
    sendResponse(handleEbayLabelDownload(msg.startedMs));
    return false;
  }
  if (msg && msg.type === "PRINT_PACKING_SLIP_AND_FINISH") {
    printPackingSlipAndFinish(msg.runId, msg.pdfBase64, _sender.tab && _sender.tab.id).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "CLOSE_TAB") {
    sendResponse(closeTab(_sender.tab && _sender.tab.id));
    return false;
  }
  return false;
});

// The download is the only reliable signal that a label was bought: the in-page
// capture hook never sees these bytes.
//
// Two shapes, because eBay changed the flow. The print paths
// (/ship/bulk/print/<id>, /ship/single/print/<id>, ...) used to be a top-level
// navigation Chrome turned straight into a download. They now render a real
// page whose "Download labels" link points at the label service instead, so
// matching only the print paths silently stopped catching anything.
const EBAY_LABEL_DOWNLOAD =
  /^https:\/\/www\.ebay\.com\/ship\/(?:[^/]+\/print\/|.*\/label-service\/label\/[^/]+\/download)/i;

async function printDownloadedEbayLabel(startedMs) {
  const url = `${BACKEND_BASE}/api/inventory/orders/wait-print-label`;
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ not_before_ms: startedMs }),
    });
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) return { ok: false, error: (data && data.detail) || `HTTP ${res.status}` };
    return { ok: true, result: data };
  } catch (e) {
    return { ok: false, error: "Could not send the eBay label to FlashLabel Pro." };
  } finally {
    // Buying a label is eBay's ship confirmation, so refresh the order cache.
    try {
      await fetch(`${BACKEND_BASE}/api/inventory/orders?days=30&force=true`, {
        headers: { Accept: "application/json" },
      });
    } catch (e) { /* printing still reports its own result */ }
  }
}

// The app is served from the Vite dev server OR from the backend (which mounts
// the built frontend), so there is no single app origin to look for. Check them
// all, and never OPEN one: a guessed origin that isn't running just leaves a
// dead tab behind, which is worse than staying put.
const APP_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:8000", "http://localhost:8000"];

// Once the label is downloading, eBay's shipping tabs have served their purpose.
// Focus the app first so the window never flashes blank, then close them.
async function focusApp() {
  for (const origin of APP_ORIGINS) {
    const appTabs = await chrome.tabs.query({ url: `${origin}/*` });
    if (!appTabs.length) continue;
    await chrome.tabs.update(appTabs[0].id, { active: true });
    await chrome.windows.update(appTabs[0].windowId, { focused: true });
    return true;
  }
  return false;
}

async function returnToApp() {
  try {
    const shipTabs = await chrome.tabs.query({ url: "https://www.ebay.com/ship/*" });
    await focusApp();
    for (const tab of shipTabs) {
      try { await chrome.tabs.remove(tab.id); } catch (e) { /* already gone */ }
    }
  } catch (e) {
    // Printing matters more than tab housekeeping; never block on this.
  }
}

// Close the tab that sent us a message.
//
// A content script's own window.close() does work on a script-opened tab
// (verified 2026-07-25), but it only ever runs if that script is still alive and
// reached that line — and the tabs that stayed open were ones whose driver died
// or bailed early. chrome.tabs.remove from the worker doesn't depend on the page
// at all, so closing lives here and window.close() is only the fallback.
//
// The app opened these portal tabs, so land the operator back in the app rather
// than on whatever tab happens to sit next to the one that just vanished.
function closeTab(tabId) {
  if (tabId === undefined || tabId === null) return { ok: false, error: "No tab to close." };
  focusApp().catch(() => {});
  chrome.tabs.remove(tabId).catch(() => {});
  return { ok: true };
}

// Hand the captured slip to the app and close the portal tab IMMEDIATELY.
//
// The backend prints it and closes out the run on its own thread, so nothing
// about finishing this run depends on this worker staying alive — Chrome evicts
// idle MV3 workers, and a worker killed mid-print used to leave the run stuck at
// 'imported' with the app spinning on "Printing slips…" forever.
async function printPackingSlipAndFinish(runId, pdfBase64, tabId) {
  const url = `${BACKEND_BASE}${FULFILLMENT_BASE_PATH}/${encodeURIComponent(runId)}/print-slips`;
  const send = fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ pdf_base64: pdfBase64 }),
  });
  try {
    const res = await send;
    closeTab(tabId);
    if (!res.ok) {
      // The app never got the bytes, so it would wait forever otherwise.
      await confirmFulfillmentDone(runId, false);
      return { ok: false, reason: "bad-status", error: `Local app returned HTTP ${res.status}.` };
    }
    return { ok: true };
  } catch (e) {
    await confirmFulfillmentDone(runId, false);
    return { ok: false, reason: "unreachable", error: "Local app not reachable on 127.0.0.1:8000." };
  }
}

// Print + tidy up exactly once per label download, no matter which trigger got
// here first — chrome.downloads.onCreated in the worker, or the content script
// telling us it just clicked Download labels.
let lastEbayLabelTrigger = 0;

function handleEbayLabelDownload(startedMs) {
  const now = Date.now();
  if (now - lastEbayLabelTrigger < 30000) return { ok: true, deduped: true };
  lastEbayLabelTrigger = now;
  printDownloadedEbayLabel(startedMs || now);
  returnToApp();
  return { ok: true };
}

if (chrome.downloads?.onCreated) {
  chrome.downloads.onCreated.addListener((item) => {
    const source = item.url || item.finalUrl || "";
    if (!EBAY_LABEL_DOWNLOAD.test(source)) return;
    handleEbayLabelDownload(Date.now());
  });
}
