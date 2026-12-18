// MAIN-world capture hook for the Seller Portal's own "Export Filtered CSV".
//
// Chrome extensions can't read files from the Downloads folder, so instead we
// tee the CSV *before* it becomes a download. The portal builds its export
// either as an in-page Blob (downloaded via a blob: anchor) or as a fetch/XHR
// response — this script wraps URL.createObjectURL, fetch, and XHR, and when
// ARMED (and only then) it copies any CSV that looks like a pricing export
// (header starts with "TCGplayer Id") back to the content script. The normal
// download proceeds untouched; nothing is intercepted, blocked, or altered,
// and nothing is captured unless the user just clicked "Export & merge SKUs".
//
// This file runs in the page's MAIN world (see manifest.json) because the
// portal's own JS holds references to fetch/createObjectURL that isolated
// content scripts can't see. It talks to the isolated-world content scripts via
// window events. Two independent capture modes share the same wrapped
// fetch/XHR/createObjectURL plumbing:
//   1. Pricing export (content.js, "Export & merge SKUs"):
//        arm:     window CustomEvent "pcl-arm-export-capture"   { detail:{timeoutMs} }
//        header:  starts with "TCGplayer Id"
//        deliver: window.postMessage { source: "pcl-export-capture", csv }
//   2. Pull sheet (fulfillment.js, one-button fulfillment):
//        arm:     window CustomEvent "pcl-arm-pullsheet-capture" { detail:{timeoutMs} }
//        header:  starts with "Product Line"
//        deliver: window.postMessage { source: "pcl-pullsheet-capture", csv }
// A given CSV can only satisfy one header check, so the two modes never collide.
// Nothing is captured unless the corresponding mode was just armed.

(function () {
  "use strict";

  if (window.__pclExportCaptureInstalled) return;
  window.__pclExportCaptureInstalled = true;

  function looksLikePricingExport(text) {
    if (!text) return false;
    const head = text.slice(0, 200).replace(/^﻿/, "");
    return /^"?TCGplayer Id"?\s*,/i.test(head);
  }

  function looksLikePullSheet(text) {
    if (!text) return false;
    const head = text.slice(0, 200).replace(/^﻿/, "");
    return /^"?Product Line"?\s*,/i.test(head);
  }

  // One entry per capture mode; each arms/delivers independently.
  const MODES = [
    { armedUntil: 0, delivered: false, source: "pcl-export-capture", matches: looksLikePricingExport },
    { armedUntil: 0, delivered: false, source: "pcl-pullsheet-capture", matches: looksLikePullSheet },
  ];
  let packingPdfArmedUntil = 0;
  let packingPdfDelivered = false;

  function armMode(index, e) {
    const timeoutMs = (e && e.detail && e.detail.timeoutMs) || 60000;
    MODES[index].armedUntil = Date.now() + timeoutMs;
    MODES[index].delivered = false;
  }

  window.addEventListener("pcl-arm-export-capture", (e) => armMode(0, e));
  window.addEventListener("pcl-arm-pullsheet-capture", (e) => armMode(1, e));
  window.addEventListener("pcl-arm-packing-pdf-capture", (e) => {
    packingPdfArmedUntil = Date.now() + ((e && e.detail && e.detail.timeoutMs) || 30000);
    packingPdfDelivered = false;
  });

  function modeArmed(m) {
    return !m.delivered && Date.now() < m.armedUntil;
  }

  // True if ANY mode is currently armed — gates whether we sniff at all.
  function armed() {
    return MODES.some(modeArmed) || (!packingPdfDelivered && Date.now() < packingPdfArmedUntil);
  }

  function packingPdfArmed() {
    return !packingPdfDelivered && Date.now() < packingPdfArmedUntil;
  }

  function deliverPackingPdf(buffer) {
    if (!packingPdfArmed() || !buffer) return;
    const bytes = new Uint8Array(buffer);
    if (bytes.length < 4 || bytes[0] !== 0x25 || bytes[1] !== 0x50 || bytes[2] !== 0x44 || bytes[3] !== 0x46) return;
    packingPdfDelivered = true;
    window.postMessage({ source: "pcl-packing-pdf-capture", pdfBytes: buffer }, window.location.origin, [buffer]);
  }

  function deliver(text) {
    if (!text) return;
    for (const m of MODES) {
      if (modeArmed(m) && m.matches(text)) {
        m.delivered = true;
        window.postMessage({ source: m.source, csv: text }, window.location.origin);
      }
    }
  }

  function sniffBlob(blob) {
    if (!armed() || !(blob instanceof Blob)) return;
    const type = (blob.type || "").toLowerCase();
    // The packing slip arrives as an application/pdf Blob (the portal POSTs to
    // /orders/packing-slips/export, wraps the response, and downloads it through
    // a blob: anchor). Check it BEFORE the CSV type gate below, which returns
    // early on application/pdf — today the XHR hook delivers these slips first,
    // but a blob-only path would hit that gate and drop them.
    if (packingPdfArmed()) blob.arrayBuffer().then(deliverPackingPdf).catch(() => {});
    // pricing exports are text/csv, but frameworks often omit the type
    if (type && !type.includes("csv") && !type.includes("text") && !type.includes("octet-stream")) return;
    blob.text().then(deliver).catch(() => {});
  }

  // ── Blob-anchor downloads ─────────────────────────────────────────────────
  const origCreateObjectURL = URL.createObjectURL.bind(URL);
  URL.createObjectURL = function (obj) {
    try {
      sniffBlob(obj);
    } catch (e) {
      /* never break the page */
    }
    return origCreateObjectURL(obj);
  };

  // ── fetch ────────────────────────────────────────────────────────────────
  const origFetch = window.fetch.bind(window);
  window.fetch = function (...args) {
    const promise = origFetch(...args);
    if (armed()) {
      promise
        .then((res) => {
          const type = (res.headers.get("content-type") || "").toLowerCase();
          const url = res.url || "";
          if (type.includes("csv") || type.includes("octet-stream") || /csv|export/i.test(url)) {
            res
              .clone()
              .text()
              .then(deliver)
              .catch(() => {});
          }
          if (packingPdfArmed() && (type.includes("pdf") || type.includes("octet-stream") || /packing|slip|pdf/i.test(url))) {
            res.clone().arrayBuffer().then(deliverPackingPdf).catch(() => {});
          }
        })
        .catch(() => {});
    }
    return promise;
  };

  // ── XHR ──────────────────────────────────────────────────────────────────
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (...args) {
    if (armed()) {
      this.addEventListener("load", function () {
        try {
          const type = (this.getResponseHeader("content-type") || "").toLowerCase();
          const url = this.responseURL || "";
          const csvLike = type.includes("csv") || type.includes("octet-stream") || /csv|export/i.test(url);
          const pdfLike =
            packingPdfArmed() && (type.includes("pdf") || type.includes("octet-stream") || /packing|slip|pdf/i.test(url));
          if (!csvLike && !pdfLike) return;
          if (csvLike && (this.responseType === "" || this.responseType === "text")) {
            deliver(this.responseText);
          } else if (this.responseType === "blob" && this.response) {
            sniffBlob(this.response);
          } else if (packingPdfArmed() && this.responseType === "arraybuffer" && this.response) {
            deliverPackingPdf(this.response);
          }
        } catch (e) {
          /* never break the page */
        }
      });
    }
    return origSend.apply(this, args);
  };
})();
