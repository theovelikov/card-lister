// MAIN-world hook that tees an eBay Labels PDF to the isolated content script.
// It is inert until ebay-bulk-shipping.js arms it and never blocks the normal
// download/print flow.
(function () {
  "use strict";

  if (window.__pclEbayLabelCaptureInstalled) return;
  window.__pclEbayLabelCaptureInstalled = true;

  let armedUntil = 0;
  let delivered = false;
  let networkWatchUntil = 0;
  let networkPending = 0;
  let networkStarted = 0;

  function emitNetworkState() {
    window.dispatchEvent(new CustomEvent("pcl-ebay-network-state", {
      detail: { pending: networkPending, started: networkStarted },
    }));
  }

  window.addEventListener("pcl-watch-ebay-network", (event) => {
    networkWatchUntil = Date.now() + ((event.detail && event.detail.timeoutMs) || 60 * 1000);
    networkPending = 0;
    networkStarted = 0;
    emitNetworkState();
  });

  function trackRequestStart() {
    if (Date.now() >= networkWatchUntil) return null;
    networkPending += 1;
    networkStarted += 1;
    emitNetworkState();
    let finished = false;
    return () => {
      if (finished) return;
      finished = true;
      networkPending = Math.max(0, networkPending - 1);
      emitNetworkState();
    };
  }

  window.addEventListener("pcl-arm-ebay-label-capture", (event) => {
    armedUntil = Date.now() + ((event.detail && event.detail.timeoutMs) || 30 * 60 * 1000);
    delivered = false;
  });

  function armed() {
    return !delivered && Date.now() < armedUntil;
  }

  function deliver(buffer) {
    if (!armed() || !buffer) return;
    const bytes = new Uint8Array(buffer);
    if (bytes.length < 4 || bytes[0] !== 0x25 || bytes[1] !== 0x50 || bytes[2] !== 0x44 || bytes[3] !== 0x46) return;
    delivered = true;
    window.postMessage({ source: "pcl-ebay-label-pdf", pdfBytes: buffer }, window.location.origin, [buffer]);
  }

  function sniffBlob(blob) {
    if (!armed() || !(blob instanceof Blob)) return;
    const type = (blob.type || "").toLowerCase();
    if (type && !type.includes("pdf") && !type.includes("octet-stream")) return;
    blob.arrayBuffer().then(deliver).catch(() => {});
  }

  const originalCreateObjectURL = URL.createObjectURL.bind(URL);
  URL.createObjectURL = function (object) {
    try { sniffBlob(object); } catch (error) { /* never break eBay */ }
    return originalCreateObjectURL(object);
  };

  const originalFetch = window.fetch.bind(window);
  window.fetch = function (...args) {
    const finishTracking = trackRequestStart();
    let promise;
    try {
      promise = originalFetch(...args);
    } catch (error) {
      finishTracking?.();
      throw error;
    }
    promise.then(finishTracking, finishTracking);
    if (armed()) {
      promise.then((response) => {
        const type = (response.headers.get("content-type") || "").toLowerCase();
        const url = response.url || "";
        if (type.includes("pdf") || ((type.includes("octet-stream") || !type) && /label|download|print|pdf/i.test(url))) {
          response.clone().arrayBuffer().then(deliver).catch(() => {});
        }
      }).catch(() => {});
    }
    return promise;
  };

  const originalSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (...args) {
    const finishTracking = trackRequestStart();
    if (finishTracking) this.addEventListener("loadend", finishTracking, { once: true });
    if (armed()) {
      this.addEventListener("load", function () {
        try {
          const type = (this.getResponseHeader("content-type") || "").toLowerCase();
          const url = this.responseURL || "";
          if (!type.includes("pdf") && !(type.includes("octet-stream") && /label|download|print|pdf/i.test(url))) return;
          if (this.responseType === "blob") sniffBlob(this.response);
          else if (this.responseType === "arraybuffer") deliver(this.response);
        } catch (error) { /* never break eBay */ }
      });
    }
    return originalSend.apply(this, args);
  };
})();
