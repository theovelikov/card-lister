// Orders-page driver content script (isolated world) for one-button order
// fulfillment on the TCGplayer Seller Portal.
//
// Manifest note: the exact Orders URL is unknown from here (newer portal:
// sellerportal.tcgplayer.com; older: seller.tcgplayer.com), so the
// content_scripts match is the whole host on BOTH and this script self-guards —
// it only activates when the Pull Sheet / Packing Slip controls are actually
// present. Narrow the match to the real Orders path once confirmed against the
// live site.
//
// The app arms a "fulfillment run" and opens the portal's Orders tab. When this
// script sees an armed run AND the page actually has the Orders controls, it
// drives the portal's OWN visible buttons — the same ones you'd click by hand —
// exactly once:
//   1. Select the Ready-to-Ship rows (best-effort select-all checkbox).
//   2. Arm the pull-sheet capture, click Pull Sheet, await the captured CSV
//      (fall back to a file picker if the capture misses).
//   3. Push the CSV to the app, which imports it (marks cards sold + resolves
//      storage locations).
//   4. Open the Packing Slip dropdown and click "Print #10 Left Window
//      (Single)", capture the actual PDF, and send it to the local printer.
//      TCGPlayer's normal file download still proceeds. Chrome may ask once to
//      allow multiple automatic downloads because the pull-sheet CSV was first;
//      allowing sellerportal.tcgplayer.com is only needed to retain both files,
//      not for the captured PDF to print.
//   5. Hand the captured slip to the service worker, which closes this tab at
//      once and then prints and finishes the run without it.
//
// ToS-safe posture (same as content.js's import flow): every step is a
// text-matched VISIBLE control with a per-step timeout, and if a control is
// missing we stop and say where we got stuck instead of guessing. We never
// auto-commit anything destructive — Pull Sheet just downloads a list and
// Packing Slip just opens the print dialog; we never click Mark as Shipped.
//
// Content scripts don't share scope, so the small helpers below are copied from
// content.js to keep this file self-contained. Styling follows content.js's
// .pcl- look but is inlined (like claim-autofill.js) so it needs no shared CSS.

(function () {
  "use strict";

  if (window.__pclFulfillmentLoaded) return;
  window.__pclFulfillmentLoaded = true;

  const PANEL_ID = "pcl-fulfillment-panel";
  // Wait this long for the portal to turn the Pull Sheet click into a CSV
  // (capture) before falling back to a file picker.
  const CAPTURE_TIMEOUT_MS = 30000;
  // Wait this long for the packing-slip PDF after clicking the menu item. The
  // portal POSTs to /orders/packing-slips/export and only builds the Blob when
  // that answers, so this covers generation time for a large batch.
  const PACKING_CAPTURE_TIMEOUT_MS = 25000;

  // ── DOM helpers (copied from content.js) ─────────────────────────────────
  function isVisible(node) {
    return !!(node && (node.offsetParent || (node.getClientRects && node.getClientRects().length)));
  }

  function pageText() {
    return (document.body && document.body.innerText) || "";
  }

  function accessibleLabel(node) {
    if (!node) return "";
    const parts = [node.getAttribute("aria-label"), node.getAttribute("title")];
    const labelledBy = (node.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean);
    for (const id of labelledBy) parts.push(document.getElementById(id)?.textContent || "");
    if (node.labels) {
      for (const label of node.labels) parts.push(label.textContent || "");
    }
    return parts.filter(Boolean).join(" ").trim();
  }

  // Find a visible clickable element whose label EXACTLY matches one of `texts`.
  function findButtonByText(texts) {
    const wanted = texts.map((t) => t.toLowerCase());
    const candidates = document.querySelectorAll('button, a, input[type="button"], input[type="submit"], [role="button"]');
    for (const node of candidates) {
      const label = ((node.value !== undefined && node.value) || node.textContent || "").trim().toLowerCase();
      if (wanted.includes(label) && isVisible(node)) return node;
    }
    return null;
  }

  function findButtonContaining(words) {
    const wanted = words.map((word) => word.toLowerCase());
    const candidates = document.querySelectorAll(
      'button, a, input[type="button"], input[type="submit"], [role="button"]'
    );
    for (const node of candidates) {
      if (!isVisible(node)) continue;
      const label = (
        (node.value !== undefined && node.value) ||
        node.getAttribute("aria-label") ||
        node.getAttribute("title") ||
        node.textContent ||
        ""
      )
        .trim()
        .toLowerCase();
      if (label.length <= 120 && wanted.every((word) => label.includes(word))) return node;
    }
    return null;
  }

  // Poll `probe` until it returns a truthy value or the timeout elapses.
  function waitFor(probe, timeoutMs, intervalMs) {
    const interval = intervalMs || 250;
    return new Promise((resolve) => {
      const started = Date.now();
      const timer = setInterval(() => {
        let result = null;
        try {
          result = probe();
        } catch (e) {
          result = null;
        }
        if (result) {
          clearInterval(timer);
          resolve(result);
        } else if (Date.now() - started >= timeoutMs) {
          clearInterval(timer);
          resolve(null);
        }
      }, interval);
    });
  }

  function delay(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function sendBridgeMessage(type, extra) {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(Object.assign({ type }, extra || {}), (resp) => {
          if (chrome.runtime.lastError || !resp) {
            resolve({ ok: false, reason: "no-bridge", error: "Extension bridge unavailable." });
          } else {
            resolve(resp);
          }
        });
      } catch (e) {
        resolve({ ok: false, reason: "no-bridge", error: "Extension bridge unavailable." });
      }
    });
  }

  // Open a native file picker and resolve with the chosen File (or null).
  function pickFile() {
    return new Promise((resolve) => {
      const picker = document.createElement("input");
      picker.type = "file";
      picker.accept = ".csv,text/csv";
      picker.style.display = "none";
      picker.addEventListener("change", () => {
        const file = picker.files && picker.files[0] ? picker.files[0] : null;
        picker.remove();
        resolve(file);
      });
      const onFocus = () => {
        setTimeout(() => {
          if (picker.isConnected && (!picker.files || picker.files.length === 0)) {
            picker.remove();
            window.removeEventListener("focus", onFocus);
            resolve(null);
          }
        }, 500);
      };
      window.addEventListener("focus", onFocus, { once: true });
      document.body.appendChild(picker);
      picker.click();
    });
  }

  function countRows(text) {
    const lines = (text || "").split(/\r\n|\r|\n/).filter((l) => l.trim().length > 0);
    return Math.max(0, lines.length - 1);
  }

  function looksLikePullSheet(text) {
    return /^(?:﻿)?"?Product Line"?\s*,/i.test((text || "").slice(0, 200));
  }

  // Await the MAIN-world capture hook's pull-sheet delivery.
  function waitForCapturedPullsheet(timeoutMs) {
    return new Promise((resolve) => {
      let done = false;
      const onMessage = (event) => {
        const data = event.data;
        if (event.source !== window || !data || data.source !== "pcl-pullsheet-capture" || !data.csv) return;
        done = true;
        window.removeEventListener("message", onMessage);
        resolve(data.csv);
      };
      window.addEventListener("message", onMessage);
      setTimeout(() => {
        if (!done) {
          window.removeEventListener("message", onMessage);
          resolve(null);
        }
      }, timeoutMs);
    });
  }

  function waitForCapturedPackingPdf(timeoutMs) {
    return new Promise((resolve) => {
      let done = false;
      const onMessage = (event) => {
        const data = event.data;
        if (event.source !== window || !data || data.source !== "pcl-packing-pdf-capture" || !data.pdfBytes) return;
        done = true;
        window.removeEventListener("message", onMessage);
        resolve(data.pdfBytes);
      };
      window.addEventListener("message", onMessage);
      setTimeout(() => {
        if (!done) {
          window.removeEventListener("message", onMessage);
          resolve(null);
        }
      }, timeoutMs);
    });
  }

  function arrayBufferToBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    let binary = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(binary);
  }

  // ── Status panel (inline-styled, .pcl- flavored) ─────────────────────────
  let statusEl = null;

  function setStatus(message, kind) {
    if (!statusEl) return;
    const colors = {
      ok: ["#e8f6ee", "#14693a", "#bfe6cf"],
      warn: ["#fdf1e3", "#8a4b12", "#f3d8b3"],
      "": ["#f1f4fa", "#34405c", "#e1e6f0"],
    };
    const [bg, fg, border] = colors[kind || ""] || colors[""];
    statusEl.textContent = message;
    statusEl.style.background = bg;
    statusEl.style.color = fg;
    statusEl.style.borderColor = border;
  }

  function buildPanel() {
    if (document.getElementById(PANEL_ID) || !document.body) return;
    const panel = document.createElement("div");
    panel.id = PANEL_ID;
    panel.style.cssText =
      "position:fixed;right:20px;bottom:20px;z-index:2147483647;width:320px;" +
      'font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;' +
      "font-size:13px;line-height:1.45;color:#1f2430;background:#fff;border:1px solid #d8dce6;" +
      "border-radius:12px;box-shadow:0 10px 30px rgba(20,25,40,0.18);overflow:hidden;";

    const header = document.createElement("div");
    header.style.cssText =
      "display:flex;align-items:center;gap:8px;padding:10px 12px;font-weight:600;" +
      "background:linear-gradient(135deg,#1f3a8a,#2563eb);color:#fff;";
    const badge = document.createElement("span");
    badge.textContent = "PCL";
    badge.style.cssText =
      "display:inline-block;padding:2px 6px;font-size:10px;font-weight:700;letter-spacing:0.04em;" +
      "background:rgba(255,255,255,0.2);border-radius:5px;";
    const title = document.createElement("span");
    title.textContent = "Fulfilling orders";
    header.appendChild(badge);
    header.appendChild(title);

    const body = document.createElement("div");
    body.style.cssText = "padding:12px;";
    statusEl = document.createElement("div");
    statusEl.style.cssText = "padding:8px 10px;border-radius:8px;border:1px solid #e1e6f0;background:#f1f4fa;color:#34405c;";
    body.appendChild(statusEl);

    panel.appendChild(header);
    panel.appendChild(body);
    document.body.appendChild(panel);
    setStatus("Starting…");
  }

  // ── Orders-page detection (self-guard) ───────────────────────────────────
  //
  // Only act on a page that actually exposes the Orders controls, so the script
  // stays dormant on unrelated portal pages even though its match pattern is the
  // whole host (the exact Orders URL is unknown from here — see manifest.json).
  function hasOrdersControls() {
    return !!(
      findButtonByText(["pull sheet"]) ||
      findButtonContaining(["pull", "sheet"]) ||
      findButtonByText(["packing slip", "packing slips"]) ||
      findButtonContaining(["packing", "slip"])
    );
  }

  // ── Step helpers ─────────────────────────────────────────────────────────

  // Best-effort select-all: aria/title labelled checkbox, else a header
  // checkbox. Returns the checkbox we clicked, or null if none was found.
  function findSelectAllCheckbox() {
    const boxes = Array.from(document.querySelectorAll('input[type="checkbox"], [role="checkbox"]'));
    const byLabel = boxes.find((c) => {
      const l = accessibleLabel(c).toLowerCase();
      return /select all|all rows|all orders/.test(l) && isVisible(c);
    });
    const header =
      byLabel ||
      boxes.find((c) => isVisible(c) && c.closest('thead, [role="rowgroup"] [role="columnheader"], [role="columnheader"]'));
    return header || null;
  }

  function selectAllRows(header) {
    if (!header || !header.isConnected) return null;
    const checked = header.checked || header.getAttribute("aria-checked") === "true";
    if (!checked) {
      // Native click toggles the input and runs React's delegated change
      // handler. Dispatching a synthetic event sequence at the label can race
      // hydration and does not reliably trigger the controlled component.
      header.click();
    }
    return header;
  }

  function readRowsSelected() {
    const m = pageText().match(/(?:rows?|items?)\s+selected:?\s*([\d,]+)|([\d,]+)\s+(?:rows?|items?)\s+selected/i);
    return m ? m[1] || m[2] : null;
  }

  // Collect the innermost visible elements whose text contains every needle,
  // in document order. Innermost = drop any candidate that contains another
  // candidate, so we click the actual menu option, not a wrapping container.
  function findMenuOptions(needles) {
    const nodes = document.querySelectorAll('a, button, li, span, div, [role="menuitem"], [role="option"]');
    const matches = [];
    for (const node of nodes) {
      if (!isVisible(node)) continue;
      const label = (node.textContent || "").trim().toLowerCase();
      // Length guard drops big containers (e.g. one holding BOTH #10 options).
      if (!label || label.length > 120) continue;
      if (needles.every((n) => label.includes(n))) matches.push(node);
    }
    return matches.filter((m) => !matches.some((other) => other !== m && m.contains(other)));
  }

  // Open Packing Slip → click "Print #10 Left Window (Single)". Text-matched and
  // tolerant of the size suffix (…9-1/2" (w) x 4-1/8" (h)). Two groupings exist
  // ("Release Date Set Sort" then "Alphabetical Set Sort (Legacy)"); the first
  // match in document order is the Release-Date one, which we prefer.
  async function openPackingSlipAndPrint() {
    const psBtn =
      findButtonByText(["packing slip", "packing slips"]) || findButtonContaining(["packing", "slip"]);
    if (!psBtn) return false;
    // TCGPlayer opens this dropdown on hover, not click. Dispatch both pointer
    // and legacy mouse events because React UI libraries vary in which one they
    // subscribe to. A click is retained as a fallback for keyboard/mobile UI.
    for (const type of ["pointerover", "mouseover", "mouseenter"]) {
      psBtn.dispatchEvent(new MouseEvent(type, { bubbles: type !== "mouseenter", cancelable: true, view: window }));
    }
    let option = await waitFor(() => {
      const opts = findMenuOptions(["#10 left window", "single"]);
      return opts.length ? opts[0] : null;
    }, 1500);
    if (!option) {
      psBtn.click();
      option = await waitFor(() => {
        const opts = findMenuOptions(["#10 left window", "single"]);
        return opts.length ? opts[0] : null;
      }, 4000);
    }
    if (!option) return false;
    const clickable = option.closest('button, a, [role="menuitem"], [role="option"], li, [tabindex]') || option;
    clickable.click();
    return true;
  }

  function describeImport(result) {
    if (result && typeof result === "object") {
      const orders = result.orders_processed != null ? result.orders_processed : result.orders_count;
      const matched = result.total_matched != null ? result.total_matched : result.imported_count;
      if (orders != null) {
        return `Imported ${orders} order${orders === 1 ? "" : "s"}${matched != null ? ` (${matched} matched)` : ""}.`;
      }
    }
    return "Imported the pull sheet.";
  }

  // ── Main flow (runs once per armed run) ──────────────────────────────────
  async function driveFulfillment(runId) {
    // Step 1: select the Ready-to-Ship rows.
    setStatus("Waiting for the Ready-to-Ship table…");
    let checkbox = await waitFor(findSelectAllCheckbox, 15000);
    if (checkbox) {
      setStatus("Orders loaded. Waiting for TCGPlayer controls to become ready…");
      await delay(1500);
      // React may replace the input during hydration; always resolve it again.
      checkbox = findSelectAllCheckbox();
    }
    setStatus("Selecting Ready-to-Ship orders…");
    const clicked = selectAllRows(checkbox);
    const count = await waitFor(readRowsSelected, 5000);
    if (clicked) {
      setStatus(count ? `Selected ${count} order row(s). Pulling the sheet…` : "Selected rows. Pulling the sheet…");
    } else {
      setStatus(
        count
          ? `Using ${count} already-selected row(s) — no select-all checkbox found. Pulling the sheet…`
          : "No select-all checkbox found — proceeding with the current selection. Pulling the sheet…",
        count ? "" : "warn"
      );
    }

    // TCGPlayer does not render Pull Sheet / Packing Slip until at least one
    // row is selected, so this wait must happen after select-all.
    setStatus(count ? `Selected ${count} order row(s). Waiting for order actions…` : "Waiting for order actions…");
    const controls = await waitFor(hasOrdersControls, 10000);
    if (!controls) {
      setStatus(
        "Selected the orders, but Pull Sheet / Packing Slip controls never appeared. Retry after the table finishes loading.",
        "warn"
      );
      return;
    }

    // Step 2: arm capture, click Pull Sheet, await the CSV.
    // ASSUMPTION: Pull Sheet downloads a CSV (header "Product Line…"). If it
    // actually emits a PDF, the capture misses and we fall back to a picker.
    window.dispatchEvent(new CustomEvent("pcl-arm-pullsheet-capture", { detail: { timeoutMs: CAPTURE_TIMEOUT_MS } }));
    const captured = waitForCapturedPullsheet(CAPTURE_TIMEOUT_MS);
    const pullBtn = findButtonByText(["pull sheet"]) || findButtonContaining(["pull", "sheet"]);
    if (pullBtn) {
      pullBtn.click();
    } else {
      setStatus('Couldn\'t find the "Pull Sheet" button — click it yourself; the CSV will still be captured.', "warn");
    }
    let csvText = await captured;
    if (!csvText) {
      setStatus("Couldn't capture the pull-sheet CSV in-page. Pick the file it just downloaded…", "warn");
      const picked = await pickFile();
      if (picked) {
        const text = await picked.text();
        if (looksLikePullSheet(text)) {
          csvText = text;
        } else {
          setStatus('That file isn\'t a pull sheet (no "Product Line" header).', "warn");
        }
      }
    }
    if (!csvText) {
      setStatus("No pull-sheet CSV captured — stopped before importing. Import it in the app manually.", "warn");
      return;
    }

    // Step 3: push the CSV to the app for import.
    setStatus(`Captured ${countRows(csvText)} line(s). Importing into the app…`);
    const imp = await sendBridgeMessage("PUSH_PULLSHEET_CSV", { runId, csvText });
    if (!imp.ok) {
      setStatus(`Couldn't import the pull sheet into the app: ${imp.error || "unknown"}. Stopped before printing.`, "warn");
      return;
    }
    setStatus(`${describeImport(imp.result)} Printing packing slips…`, "ok");

    // Step 4: Packing Slip → Print #10 Left Window (Single), then PRINT THE
    // CAPTURED BYTES.
    //
    // The portal builds the slip as an application/pdf Blob and downloads it
    // through a blob: anchor. We used to click the menu item, assume a file
    // would land in ~/Downloads, close this tab 1.5s later and let the worker
    // poll the Downloads folder. Every link in that chain is a guess — the
    // renderer has to survive long enough to finish the export request and
    // write the file, and Chrome has to allow the second download — and when
    // one broke (2026-07-25: no file, nothing printed) the run still reported
    // "done".
    //
    // Capturing the bytes in-page removes the entire file round-trip: they go
    // straight to the local printer, and a slip that never materialises is now
    // a visible failure instead of a silent one.
    const packingRequestedAt = Date.now();
    let pdfBytes = null;
    let packingRequested = false;

    for (let attempt = 0; attempt < 2 && !pdfBytes; attempt += 1) {
      window.dispatchEvent(
        new CustomEvent("pcl-arm-packing-pdf-capture", { detail: { timeoutMs: PACKING_CAPTURE_TIMEOUT_MS } })
      );
      const captured = waitForCapturedPackingPdf(PACKING_CAPTURE_TIMEOUT_MS);
      const clicked = await openPackingSlipAndPrint();
      packingRequested = packingRequested || clicked;
      if (!clicked) {
        // The menu never opened; a second identical attempt is the only retry
        // worth making, and only if this was the first pass.
        if (attempt === 0) {
          setStatus("Packing Slip menu didn't open — retrying…", "warn");
          await delay(1500);
          continue;
        }
        break;
      }
      setStatus(`${describeImport(imp.result)} Waiting for the packing-slip PDF…`, "ok");
      pdfBytes = await captured;
      if (!pdfBytes && attempt === 0) setStatus("No packing slip came back — retrying once…", "warn");
    }

    // Step 5: print what we captured, then leave. Nothing below needs the page,
    // so the tab closes as soon as the bytes are safely with the worker.
    if (pdfBytes) {
      setStatus("Imported. Slips captured — printing and closing this tab…", "ok");
      // Hand the bytes to the worker and let it do the rest: it closes this tab
      // straight away, then prints and finishes the run on its own. We do NOT
      // await it — waiting on a printer round-trip is what made the tab linger.
      sendBridgeMessage("PRINT_PACKING_SLIP_AND_FINISH", {
        runId,
        pdfBase64: arrayBufferToBase64(pdfBytes),
      });
      // Fallback if the worker never closed us: ask again, then try it
      // ourselves. The worker owns closing because chrome.tabs.remove works even
      // when this page is mid-navigation or the driver has stopped.
      setTimeout(() => {
        sendBridgeMessage("CLOSE_TAB", {});
        try {
          window.close();
        } catch (e) {
          /* the panel already says what happened */
        }
      }, 2000);
      return;
    }

    // No bytes. Fall back to the old Downloads-folder watcher in case the file
    // did land, but keep this tab open either way: only it can click the menu,
    // and the operator needs to see that the slips are their problem now.
    const fallback = await sendBridgeMessage("FINISH_FULFILLMENT_IN_BACKGROUND", {
      runId,
      notBeforeMs: packingRequestedAt,
      packingRequested,
    });
    if (fallback.ok && fallback.printed) {
      setStatus("Imported. The slips printed from the downloaded file — you can close this tab.", "ok");
      return;
    }
    // The worker closes the run itself on the path above; if the bridge call
    // never made it, close it here so the app stops spinning on a dead run.
    if (!fallback.ok) await sendBridgeMessage("CONFIRM_FULFILLMENT_DONE", { runId, slipsPrinted: false });
    setStatus(
      packingRequested
        ? "Imported, but TCGplayer never produced the packing-slip PDF. Click Packing Slip → " +
            '"Print #10 Left Window (Single)" here, then close this tab.'
        : 'Imported, but couldn\'t open "Print #10 Left Window (Single)" under Packing Slip. ' +
            "Print the slips here, then close this tab.",
      "warn"
    );
  }

  // ── Activation loop ──────────────────────────────────────────────────────
  //
  // Poll for (a) an armed run in the app and (b) the Orders controls on this
  // page. When both hold, drive once. Give up after a couple of minutes so we
  // don't poll forever on a page that never has the controls.
  let started = false;
  let checking = false; // a bridge poll is already in flight (avoids double-drive)
  let ticks = 0;
  const MAX_TICKS = 80; // ~120s at 1500ms

  async function tick() {
    if (started) return true;
    if (checking) return false; // an overlapping poll is still resolving
    if (ticks++ >= MAX_TICKS) return true; // stop the interval
    if (!/\/orders(?:\/|\?|$)/i.test(window.location.pathname + window.location.search)) return false;
    checking = true;
    const run = await sendBridgeMessage("FETCH_FULFILLMENT_RUN");
    checking = false;
    if (started) return true; // another tick won the race while we awaited
    if (!run || !run.ok || !run.armed || !run.runId) return false; // nothing armed yet
    started = true;
    buildPanel();
    driveFulfillment(run.runId).catch((e) => {
      setStatus("Something went wrong: " + (e && e.message ? e.message : String(e)), "warn");
    });
    return true;
  }

  const timer = setInterval(async () => {
    const stop = await tick();
    if (stop) clearInterval(timer);
  }, 1500);
  tick();
})();
