// Content script — injects a panel into the TCGplayer Seller Portal that loads
// our exported inventory CSV into the portal's own file-upload <input>.
//
// ToS-safe stance: we ONLY populate the portal's file input and let the portal
// run its own validation. We never auto-click Save / Move To Live. The human
// reviews the result and commits the change themselves.

(function () {
  "use strict";

  const PANEL_ID = "pcl-tcg-loader-panel";
  const CSV_FILENAME = "tcgplayer_pokemon_inventory.csv";
  // Set after a removal CSV finishes importing to staged; cleared once the
  // portal confirms submission and the local app is notified. sessionStorage
  // survives the staged-view navigation within the tab.
  const PENDING_CONFIRM_KEY = "pcl-pending-removal-confirm";

  if (document.getElementById(PANEL_ID)) {
    return; // already injected (e.g. SPA re-run)
  }

  // ── DOM helpers ──────────────────────────────────────────────────────────

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (k === "class") node.className = v;
        else if (k === "text") node.textContent = v;
        else node.setAttribute(k, v);
      }
    }
    for (const child of children || []) {
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }

  // Find the portal's real CSV file input. The import dropzone usually wraps a
  // hidden <input type="file">, so we cannot rely on visibility. Prefer one that
  // accepts CSV, otherwise fall back to the first file input on the page.
  function findFileInput() {
    const inputs = Array.from(document.querySelectorAll('input[type="file"]'));
    if (inputs.length === 0) return null;
    const csvInput = inputs.find((i) => {
      const accept = (i.getAttribute("accept") || "").toLowerCase();
      return accept.includes("csv") || accept.includes("text") || accept.includes("excel") || accept === "";
    });
    return csvInput || inputs[0];
  }

  // Best-effort signal that we are on a TCGplayer Seller Portal pricing page.
  function looksLikeLoggedOut() {
    const bodyText = (document.body && document.body.innerText) || "";
    const hasSignInPrompt = /\bsign in\b|\blog in\b|\bsign\s*-?\s*in to/i.test(bodyText.slice(0, 4000));
    const hasFileInput = !!findFileInput();
    return hasSignInPrompt && !hasFileInput;
  }

  // ── Status UI ────────────────────────────────────────────────────────────

  let statusEl;
  function setStatus(message, kind) {
    if (!statusEl) return;
    statusEl.textContent = message;
    statusEl.className = "pcl-status" + (kind ? " pcl-status--" + kind : "");
  }

  // ── CSV → file input ─────────────────────────────────────────────────────

  function countRows(text) {
    const lines = text.split(/\r\n|\r|\n/).filter((l) => l.trim().length > 0);
    return Math.max(0, lines.length - 1); // minus header row
  }

  // SQLite CURRENT_TIMESTAMP is naive UTC "YYYY-MM-DD HH:MM:SS".
  function formatSqliteUtc(ts) {
    if (!ts) return "";
    const d = new Date(ts.replace(" ", "T") + "Z");
    return isNaN(d) ? "" : d.toLocaleString();
  }

  function formatHttpDate(ts) {
    if (!ts) return "";
    const d = new Date(ts);
    return isNaN(d) ? "" : d.toLocaleString();
  }

  // The standard DataTransfer technique: build a synthetic file list and assign
  // it to the input, then fire the events the portal's framework listens for.
  function loadFileIntoInput(input, file) {
    const dt = new DataTransfer();
    dt.items.add(file);
    input.files = dt.files;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // Open a native file picker and resolve with the chosen File (or null).
  function pickFile() {
    return new Promise((resolve) => {
      const picker = el("input", { type: "file", accept: ".csv,text/csv", style: "display:none" });
      picker.addEventListener("change", () => {
        const file = picker.files && picker.files[0] ? picker.files[0] : null;
        picker.remove();
        resolve(file);
      });
      // If the user cancels, there is no reliable 'cancel' event across browsers;
      // a focus-based fallback resolves null so we don't hang forever.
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

  function fetchBackendCsv() {
    return sendBridgeMessage("FETCH_BACKEND_CSV");
  }

  function fetchRemovalCsv() {
    return sendBridgeMessage("FETCH_REMOVAL_CSV");
  }

  function pushSkuCsv(csvText) {
    return sendBridgeMessage("PUSH_SKU_CSV", { csvText });
  }

  // ── Portal driving helpers ───────────────────────────────────────────────

  function isVisible(node) {
    return !!(node && (node.offsetParent || (node.getClientRects && node.getClientRects().length)));
  }

  // Find a visible clickable element whose label matches one of `texts`
  // (case-insensitive, exact after trimming). Works for <button>, <a>, and the
  // portal's <input type="button"/"submit"> controls.
  function findButtonByText(texts) {
    const wanted = texts.map((t) => t.toLowerCase());
    const candidates = document.querySelectorAll('button, a, input[type="button"], input[type="submit"]');
    for (const node of candidates) {
      const label = ((node.value !== undefined && node.value) || node.textContent || "").trim().toLowerCase();
      if (wanted.includes(label) && isVisible(node)) return node;
    }
    return null;
  }

  function visibleFileInput() {
    const inputs = Array.from(document.querySelectorAll('input[type="file"]'));
    return inputs.find(isVisible) || null;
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

  function pageText() {
    return (document.body && document.body.innerText) || "";
  }

  // ── Main action ──────────────────────────────────────────────────────────
  //
  // Drives the portal's own Import Prices flow:
  //   Import To Staged → attach file → Continue → (portal validates)
  //   → Continue → CSV Upload complete → View Staged Inventory.
  //
  // Hard limits: it STOPS on validation errors, and it NEVER clicks
  // Save / Move To Live / Delete — committing the change stays with the human.
  // Every step is a text-matched visible control with a timeout; on any
  // timeout it stops and tells you where it got stuck instead of guessing.

  let busy = false;
  let removalBtnEl = null;
  let loadBtnEl = null;

  // ── Submission handshake ─────────────────────────────────────────────────
  //
  // After a removal CSV reaches staged, we wait for the portal's own success
  // dialog ("Your pricing updates were successfully submitted!") that appears
  // once the USER clicks Move To Live. Seeing it, we notify the local app so
  // the removal is marked submitted and stops being offered. We only ever
  // observe — the Move To Live click stays with the human.

  // A pending flag older than this is stale — a later, unrelated "successfully
  // submitted" dialog must not confirm an abandoned removal.
  const PENDING_CONFIRM_TTL_MS = 2 * 60 * 60 * 1000;

  function pendingConfirm() {
    try {
      const raw = sessionStorage.getItem(PENDING_CONFIRM_KEY);
      const value = raw ? JSON.parse(raw) : null;
      if (value && value.at && Date.now() - value.at > PENDING_CONFIRM_TTL_MS) {
        sessionStorage.removeItem(PENDING_CONFIRM_KEY);
        return null;
      }
      return value;
    } catch (e) {
      return null;
    }
  }

  function setPendingConfirm(value) {
    try {
      if (value) {
        sessionStorage.setItem(PENDING_CONFIRM_KEY, JSON.stringify(value));
      } else {
        sessionStorage.removeItem(PENDING_CONFIRM_KEY);
      }
    } catch (e) {
      // sessionStorage unavailable — handshake degrades to manual.
    }
  }

  let confirmWatchTimer = null;

  function watchForSubmission() {
    const pending = pendingConfirm();
    if (!pending || !pending.id || confirmWatchTimer) return;

    // The success text may already be on screen (dialog open right now).
    const check = async () => {
      if (!/successfully submitted/i.test(pageText())) return;
      clearInterval(confirmWatchTimer);
      confirmWatchTimer = null;
      const resp = await sendBridgeMessage("CONFIRM_REMOVAL_SUBMITTED", { csvId: pending.id });
      if (resp.ok) {
        setPendingConfirm(null);
        if (removalBtnEl) removalBtnEl.style.display = "none";
        if (loadBtnEl) loadBtnEl.style.display = "";
        setStatus("Portal confirmed the submission — removal recorded in the local app. ✓", "ok");
      } else {
        // Leave the pending flag so a later page load retries.
        setStatus(`Portal confirmed the submission, but the local app couldn't be notified (${resp.error || "unknown"}). It will retry on the next page load.`, "warn");
      }
    };
    confirmWatchTimer = setInterval(check, 2000);
    check();
  }

  async function runImportFlow(file, rows, removal, fileDesc) {
    const rowText = rows === null ? "the CSV" : `${rows} row${rows === 1 ? "" : "s"}`;
    const sourceText = fileDesc || file.name;

    // Step 0: the upload box lives inside the "Import Prices" modal. If it
    // isn't open yet, open it via the page's own "Import To Staged" button.
    let input = visibleFileInput();
    if (!input) {
      const importBtn = findButtonByText(["import to staged", "import prices", "import"]);
      if (!importBtn) {
        if (looksLikeLoggedOut()) {
          setStatus("You appear to be signed out. Log in to the Seller Portal, then try again.", "warn");
        } else {
          setStatus(
            'Couldn\'t find the "Import To Staged" button or an upload box. Open Pricing → Import To Staged manually, then click load again.',
            "warn"
          );
        }
        return;
      }
      setStatus("Opening the Import Prices dialog…");
      importBtn.click();
      input = await waitFor(visibleFileInput, 10000);
      if (!input) {
        setStatus("The Import Prices dialog didn't open (or has no upload box). Open it manually, then click load again.", "warn");
        return;
      }
    }

    // Step 1: attach the file and advance.
    loadFileIntoInput(input, file);
    setStatus(`Attached ${sourceText} (${rowText}). Continuing to validation…`);
    const continue1 = await waitFor(() => findButtonByText(["continue"]), 5000);
    if (!continue1) {
      setStatus(`Attached ${rowText}, but couldn't find the Continue button — click it yourself.`, "warn");
      return;
    }
    const textBeforeValidation = pageText();
    continue1.click();

    // Step 2: wait for the portal's validation verdict.
    setStatus("Portal is validating the CSV…");
    const verdict = await waitFor(() => {
      const text = pageText();
      const errorMatch = text.match(/([\d,]+)\s+records? with validation errors/i);
      if (errorMatch) return { errors: errorMatch[1] };
      const okMatch = text.match(/Validated\s+([\d,]+)\s+records?/i);
      // Guard against matching stale text from a previous run of the dialog.
      if (okMatch && !textBeforeValidation.includes(okMatch[0])) return { validated: okMatch[1] };
      return null;
    }, 45000);

    if (!verdict) {
      setStatus("Validation is taking too long — finish the dialog yourself.", "warn");
      return;
    }
    if (verdict.errors) {
      setStatus(
        `Portal found ${verdict.errors} records with validation errors — stopped. Use the dialog's Download Errors link to see why.`,
        "warn"
      );
      return;
    }

    // Step 3: validation passed — advance to the import.
    setStatus(`Validated ${verdict.validated} records. Importing to staged…`);
    const continue2 = await waitFor(() => findButtonByText(["continue"]), 5000);
    if (!continue2) {
      setStatus("Validation passed, but couldn't find the Continue button — click it yourself.", "warn");
      return;
    }
    continue2.click();

    // Step 4: wait for "CSV Upload complete", then open staged inventory.
    const complete = await waitFor(() => {
      const text = pageText();
      const match = text.match(/([\d,]+)\s+products? were successfully imported/i);
      if (match) return { imported: match[1] };
      if (/upload complete/i.test(text)) return { imported: null };
      return null;
    }, 60000);
    if (!complete) {
      setStatus("Import is taking too long — finish the dialog yourself.", "warn");
      return;
    }

    const importedText = complete.imported ? `${complete.imported} products` : "The CSV";

    // Arm the submission handshake before any navigation the staged view
    // causes, so the flag is already persisted.
    if (removal && removal.id) {
      setPendingConfirm({ id: removal.id, rows: rows, at: Date.now() });
      watchForSubmission();
    }

    const stagedBtn = await waitFor(() => findButtonByText(["view staged inventory"]), 5000);
    if (stagedBtn) {
      stagedBtn.click();
      setStatus(`${importedText} imported to staged from ${sourceText}. Review, then click Save / Move To Live yourself.`, "ok");
    } else {
      setStatus(`${importedText} imported to staged from ${sourceText}, but couldn't open the staged view — open it yourself.`, "ok");
    }
  }

  // ── SKU catalog refresh ──────────────────────────────────────────────────
  //
  // Drives the portal's own "Export Filtered CSV" and tees the CSV via the
  // MAIN-world hook (src/export-capture.js) before it becomes a download —
  // extensions can't read the Downloads folder. The captured export is pushed
  // to the local app, which merges new SKUs into its catalog. The download
  // itself still happens normally. Fallback when capture misses (e.g. the
  // portal used a plain navigation download): pick the freshly-downloaded
  // file by hand.

  const SKU_CAPTURE_TIMEOUT_MS = 60000;

  function waitForCapturedCsv(timeoutMs) {
    return new Promise((resolve) => {
      let done = false;
      const onMessage = (event) => {
        const data = event.data;
        if (event.source !== window || !data || data.source !== "pcl-export-capture" || !data.csv) return;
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

  function looksLikePricingExport(text) {
    return /^(?:﻿)?"?TCGplayer Id"?\s*,/i.test((text || "").slice(0, 200));
  }

  function describeMergeResult(result) {
    const parts = [];
    for (const [language, label] of [["en", "EN"], ["ja", "JA"]]) {
      const r = result && result[language];
      if (!r) continue;
      const sets = r.sets && r.sets.length ? ` — ${r.sets.slice(0, 3).join(", ")}${r.sets.length > 3 ? "…" : ""}` : "";
      parts.push(`${label}: ${r.new} new, ${r.updated} updated${sets}`);
    }
    return parts.length ? parts.join("; ") : "no catalog rows changed";
  }

  async function submitSkuCsv(csvText) {
    setStatus(`Captured ${countRows(csvText)} rows. Merging into the app's SKU catalog…`);
    const resp = await pushSkuCsv(csvText);
    if (resp.ok) {
      setStatus(`SKU catalog merged. ${describeMergeResult(resp.result)} ✓`, "ok");
    } else {
      setStatus(`Couldn't merge the SKU export: ${resp.error || "unknown error"}`, "warn");
    }
  }

  async function handleSkuExport() {
    if (busy) return;
    busy = true;
    try {
      // Arm the MAIN-world hook BEFORE triggering the export.
      window.dispatchEvent(new CustomEvent("pcl-arm-export-capture", { detail: { timeoutMs: SKU_CAPTURE_TIMEOUT_MS } }));
      const captured = waitForCapturedCsv(SKU_CAPTURE_TIMEOUT_MS);

      const exportBtn = findButtonByText(["export filtered csv", "export csv", "export to csv"]);
      if (exportBtn) {
        setStatus("Running the portal's Export Filtered CSV… (tip: filter to the new set first — smaller export, faster merge)");
        exportBtn.click();
      } else {
        setStatus('Couldn\'t find the "Export Filtered CSV" button — click it yourself; the export will be captured.', "warn");
      }

      const csvText = await captured;
      if (csvText) {
        await submitSkuCsv(csvText);
        return;
      }

      // Capture missed — the portal probably used a plain navigation download.
      setStatus("Couldn't capture the export in-page. Pick the CSV it just downloaded…", "warn");
      const picked = await pickFile();
      if (!picked) {
        setStatus("Cancelled — no file selected.");
        return;
      }
      const text = await picked.text();
      if (!looksLikePricingExport(text)) {
        setStatus('That doesn\'t look like a Seller Portal pricing export (no "TCGplayer Id" header).', "warn");
        return;
      }
      await submitSkuCsv(text);
    } catch (e) {
      setStatus("Something went wrong: " + (e && e.message ? e.message : String(e)), "warn");
    } finally {
      busy = false;
    }
  }

  async function handleLoad(forcePicker, source) {
    if (busy) return;
    busy = true;
    try {
      let file = null;
      let rows = null;
      let removal = null;
      let fileDesc = "";

      if (!forcePicker) {
        setStatus("Fetching CSV from the local app (127.0.0.1:8000)…");
        const resp = source === "removal" ? await fetchRemovalCsv() : await fetchBackendCsv();
        if (resp.ok) {
          file = new File([resp.text], resp.filename || CSV_FILENAME, { type: "text/csv" });
          rows = countRows(resp.text);
          if (source === "removal") {
            removal = { id: resp.id };
            fileDesc = [file.name, resp.label, formatSqliteUtc(resp.createdAt)].filter(Boolean).join(" · ");
          } else {
            const when = formatHttpDate(resp.modifiedAt);
            fileDesc = [file.name, when ? "exported " + when : ""].filter(Boolean).join(" · ");
          }
        } else {
          setStatus(`Local app unavailable (${resp.error || "unknown"}). Choose your exported CSV…`, "warn");
        }
      }

      if (!file) {
        const picked = await pickFile();
        if (!picked) {
          setStatus("Cancelled — no file selected.");
          return;
        }
        file = picked;
        const modified = picked.lastModified ? "modified " + new Date(picked.lastModified).toLocaleString() : "";
        fileDesc = [picked.name, modified].filter(Boolean).join(" · ");
        try {
          rows = countRows(await picked.text());
        } catch (e) {
          rows = null;
        }
      }

      await runImportFlow(file, rows, removal, fileDesc);
    } catch (e) {
      setStatus("Something went wrong: " + (e && e.message ? e.message : String(e)), "warn");
    } finally {
      busy = false;
    }
  }

  // ── Panel ────────────────────────────────────────────────────────────────

  function buildPanel() {
    const header = el("div", { class: "pcl-header" }, [
      el("div", { class: "pcl-title" }, [
        el("span", { class: "pcl-badge", text: "PCL" }),
        el("span", { text: "TCGplayer Inventory Loader" }),
      ]),
      el("button", { class: "pcl-close", title: "Hide", "aria-label": "Hide", text: "×" }),
    ]);

    statusEl = el("div", { class: "pcl-status" });
    setStatus("Ready. Open Pricing → Import, then load your inventory CSV.");

    const loadBtn = el("button", { class: "pcl-btn pcl-btn--primary", text: "Load inventory CSV" });
    const removalBtn = el("button", {
      class: "pcl-btn pcl-btn--ghost",
      text: "Load removal CSV",
      style: "display:none",
    });
    removalBtnEl = removalBtn;
    loadBtnEl = loadBtn;
    const pickBtn = el("button", { class: "pcl-btn pcl-btn--ghost", text: "Choose a file instead" });
    const skuBtn = el("button", {
      class: "pcl-btn pcl-btn--ghost",
      text: "Export & merge SKUs",
      title:
        "Runs the portal's Export Filtered CSV and merges the result into the app's SKU catalog (new sets → new SKUs). Filter to the new set first.",
    });

    const note = el("div", { class: "pcl-note" }, [
      "Runs the import dialog through validation and opens staged inventory. It stops on validation errors and never clicks ",
      el("strong", { text: "Save" }),
      " / ",
      el("strong", { text: "Move To Live" }),
      " — you commit the change yourself.",
    ]);

    const body = el("div", { class: "pcl-body" }, [statusEl, loadBtn, removalBtn, pickBtn, skuBtn, note]);
    const panel = el("div", { id: PANEL_ID, class: "pcl-panel" }, [header, body]);

    header.querySelector(".pcl-close").addEventListener("click", () => {
      panel.classList.toggle("pcl-collapsed");
    });
    loadBtn.addEventListener("click", () => handleLoad(false, "inventory"));
    removalBtn.addEventListener("click", () => handleLoad(false, "removal"));
    pickBtn.addEventListener("click", () => handleLoad(true));
    skuBtn.addEventListener("click", () => handleSkuExport());

    // Surface what the bridge has queued. Both fetches run up front so the
    // suggested action follows recency: whichever the app produced last — an
    // inventory export or a removal CSV — wins the status line.
    Promise.all([fetchBackendCsv(), fetchRemovalCsv()]).then(([inv, rem]) => {
      let invDesc = "";
      if (inv.ok) {
        const when = formatHttpDate(inv.modifiedAt);
        invDesc = [inv.filename, when ? "exported " + when : ""].filter(Boolean).join(" · ");
        loadBtn.title = invDesc;
      }

      const invTime = inv.ok ? new Date(inv.modifiedAt || 0).getTime() : 0;
      const remTime = rem.ok ? new Date((rem.createdAt || "").replace(" ", "T") + "Z").getTime() : 0;
      // Only the app's most recent output is offered: a removal CSV newer
      // than the inventory export replaces the inventory button, and vice
      // versa — never both.
      const suggestRemoval = rem.ok && (!inv.ok || remTime >= invTime);

      let remDetail = "";
      if (suggestRemoval) {
        const rows = countRows(rem.text);
        removalBtn.textContent = `Load removal CSV (${rows} SKU${rows === 1 ? "" : "s"})`;
        removalBtn.className = "pcl-btn pcl-btn--primary";
        removalBtn.style.display = "";
        loadBtn.style.display = "none";
        remDetail = [rem.label, formatSqliteUtc(rem.createdAt)].filter(Boolean).join(" · ");
      }
      if (pendingConfirm()) return; // don't overwrite the awaiting-submission status
      if (suggestRemoval) {
        setStatus(
          `Removal CSV ready${remDetail ? ": " + remDetail : ""}. Click "Load removal CSV" — it runs the import through validation for you.`,
          "ok"
        );
      } else if (inv.ok) {
        setStatus(`Ready. Latest app export: ${invDesc}. Open Pricing → Import, then load your inventory CSV.`);
      }
    });

    // A removal reached staged earlier in this tab (possibly before a page
    // navigation): resume waiting for the portal's submission confirmation.
    if (pendingConfirm()) {
      setStatus("Removal imported to staged — waiting for you to click Move To Live so it can be confirmed with the app.", "ok");
      watchForSubmission();
    }

    return panel;
  }

  function inject() {
    if (document.getElementById(PANEL_ID)) return;
    if (!document.body) {
      document.addEventListener("DOMContentLoaded", inject, { once: true });
      return;
    }
    document.body.appendChild(buildPanel());
  }

  inject();
})();
