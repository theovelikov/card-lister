// Drives eBay's visible Bulk Shipping controls for links opened by PCL.
// Stops after applying label options; purchasing remains a deliberate user action.
(function () {
  "use strict";

  if (window.__pclEbayBulkShippingLoaded) return;
  window.__pclEbayBulkShippingLoaded = true;

  const searchParams = new URLSearchParams(location.search);
  const fragmentParams = new URLSearchParams(location.hash.replace(/^#/, ""));
  const isBulkPage = location.pathname.startsWith("/ship/bulk");
  // The page eBay lands on after purchase. It shares the /ship/bulk prefix but
  // has none of the shipping controls, so it needs its own routine.
  const isPrintPage = /^\/ship\/[^/]+\/print\//.test(location.pathname);
  const isPclRun =
    searchParams.get("pcl") === "1" ||
    fragmentParams.get("pcl") === "1" ||
    (isBulkPage && searchParams.has("t"));
  const requestedLabelCount = (searchParams.get("t") || "").split(",").filter(Boolean).length;
  const printArmedKey = "pcl-ebay-label-print-until";
  if (isPclRun) sessionStorage.setItem(printArmedKey, String(Date.now() + 30 * 60 * 1000));
  const printArmed = Number(sessionStorage.getItem(printArmedKey) || 0) > Date.now();

  function armLabelCapture() {
    window.dispatchEvent(new CustomEvent("pcl-arm-ebay-label-capture", { detail: { timeoutMs: 30 * 60 * 1000 } }));
  }

  if (printArmed || isPclRun) armLabelCapture();

  let combineNetworkState = { pending: 0, started: 0 };
  window.addEventListener("pcl-ebay-network-state", (event) => {
    if (!event.detail) return;
    combineNetworkState = {
      pending: Number(event.detail.pending) || 0,
      started: Number(event.detail.started) || 0,
    };
  });

  function watchCombineNetwork() {
    combineNetworkState = { pending: 0, started: 0 };
    window.dispatchEvent(new CustomEvent("pcl-watch-ebay-network", { detail: { timeoutMs: 60 * 1000 } }));
  }

  window.addEventListener("message", (event) => {
    const data = event.data;
    if (event.source !== window || !data || data.source !== "pcl-ebay-label-pdf" || !data.pdfBytes) return;
    const bytes = new Uint8Array(data.pdfBytes);
    let binary = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    chrome.runtime.sendMessage({ type: "PRINT_EBAY_LABEL_PDF", pdfBase64: btoa(binary) }, (response) => {
      if (response && response.ok) setStatus(`Label sent to ${response.result.printer}.`, "ok");
      else setStatus((response && response.error) || "Automatic label printing failed.", "error");
      try {
        window.opener?.postMessage(
          { source: "pcl-ebay-label-purchased" },
          "http://localhost:5173"
        );
      } catch (error) { /* backend refresh remains the fallback */ }
    });
  });

  if (!isPclRun || !isBulkPage) return;

  let statusNode = null;
  let statusText = "";
  let statusSince = 0;
  let statusTicker = null;

  function renderStatus() {
    if (!statusNode) return;
    // A phase that outlives a few seconds must look like waiting, not like it finished.
    const elapsed = Math.round((Date.now() - statusSince) / 1000);
    statusNode.textContent = elapsed >= 5 ? `${statusText} (${elapsed}s)` : statusText;
  }

  function setStatus(text, kind) {
    console.info("[PCL eBay]", text);
    if (!statusNode) return;
    statusText = text;
    statusSince = Date.now();
    statusNode.style.color = kind === "error" ? "#b42318" : kind === "ok" ? "#067647" : "#344054";
    clearInterval(statusTicker);
    statusTicker = kind ? null : setInterval(renderStatus, 1000);
    renderStatus();
  }

  function showStatus() {
    const panel = document.createElement("div");
    panel.style.cssText = "position:fixed;right:20px;bottom:20px;z-index:2147483647;width:330px;padding:12px 14px;border:1px solid #d0d5dd;border-radius:12px;background:#fff;box-shadow:0 12px 32px rgba(16,24,40,.18);font:13px/1.4 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif";
    const title = document.createElement("strong");
    title.textContent = "PCL · eBay labels";
    title.style.cssText = "display:block;margin-bottom:5px;color:#101828";
    statusNode = document.createElement("div");
    panel.append(title, statusNode);
    document.body.appendChild(panel);
    setStatus("Preparing selected orders…");
  }

  function visible(node) {
    return !!(node && (node.offsetParent || node.getClientRects().length));
  }

  function label(node) {
    return [
      node.getAttribute && node.getAttribute("aria-label"),
      node.getAttribute && node.getAttribute("title"),
      node.textContent,
      node.value,
    ].filter(Boolean).join(" ").trim();
  }

  function clickables() {
    return Array.from(document.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"]')).filter(visible);
  }

  function findClickable(pattern) {
    return clickables().find((node) => pattern.test(label(node)));
  }

  function findCombineControls() {
    const matches = Array.from(
      document.querySelectorAll('a,button,[role="button"],[tabindex],span,div,p')
    ).filter((node) => visible(node) && /combine orders per buyer/i.test((node.textContent || "").trim()));

    // eBay renders this as nested text + count-badge nodes rather than the same
    // button primitive used elsewhere. Start at the smallest matching node,
    // then try its interactive ancestors.
    matches.sort((a, b) => (a.textContent || "").trim().length - (b.textContent || "").trim().length);
    const candidates = [];
    for (const match of matches) {
      const interactive = match.closest?.('a,button,[role="button"],[tabindex]');
      if (interactive && visible(interactive) && !candidates.includes(interactive)) candidates.push(interactive);
    }
    return candidates;
  }

  function controlDisabled(control) {
    return !!(
      control &&
      (control.disabled ||
        control.getAttribute("aria-disabled") === "true" ||
        control.hasAttribute("disabled") ||
        getComputedStyle(control).pointerEvents === "none")
    );
  }

  function combinedStateVisible() {
    return /(?:^|\s)[✓✔]?\s*combined(?:\s|$)/im.test(document.body?.innerText || "");
  }

  function findEditCount() {
    const edit = findClickable(/^edit(?:\s*\(\d+\))?$/i);
    const match = label(edit || {}).match(/\((\d+)\)/);
    return match ? Number(match[1]) : null;
  }

  // eBay pre-merges multi-item buyers and drops ineligible orders, so the row
  // count rarely equals the id count we asked for. Wait for it to settle instead.
  function waitForStableEditCount(timeoutMs) {
    let lastCount = null;
    let stableSince = 0;
    return waitFor(() => {
      const count = findEditCount();
      if (!count) {
        lastCount = null;
        stableSince = 0;
        return null;
      }
      // Hitting the requested count is definitive — nothing more can load.
      if (count === requestedLabelCount) return count;
      if (count !== lastCount) {
        lastCount = count;
        stableSince = Date.now();
        return null;
      }
      return Date.now() - stableSince >= 600 ? count : null;
    }, timeoutMs);
  }

  const SERVICE_TEXT = /(envelope|ground advantage|priority|first[- ]class|media mail|parcel|usps|ups|fedex)/i;

  function controlText(control) {
    return control.tagName === "SELECT"
      ? (control.selectedOptions[0]?.textContent || "")
      : label(control);
  }

  function rowServiceControls() {
    // Sort by is a page-level combobox too, so identify service rows by content.
    const dialog = document.querySelector('[role="dialog"]');
    return Array.from(document.querySelectorAll('select,[role="combobox"]')).filter(
      (node) => visible(node) && !(dialog && dialog.contains(node)) && SERVICE_TEXT.test(controlText(node))
    );
  }

  const ORDER_ID = /^\d{2}-\d{5}-\d{5}$/;

  // eBay does not render the row service as a <select> on the live page, so
  // anchor on the order number each row carries and read the row's own text.
  function orderRows() {
    const dialog = document.querySelector('[role="dialog"]');
    const anchors = Array.from(document.querySelectorAll("a,span,div,strong,p")).filter(
      (node) => visible(node) && ORDER_ID.test((node.textContent || "").trim()) && !(dialog && dialog.contains(node))
    );
    const rows = [];
    for (const anchor of anchors) {
      let node = anchor.parentElement;
      for (let depth = 0; node && depth < 8; depth += 1, node = node.parentElement) {
        if (!SERVICE_TEXT.test(node.textContent || "")) continue;
        // Climbing past the row would swallow the whole list, so require that
        // this container still describes exactly one order.
        const ids = Array.from(node.querySelectorAll("a,span,div,strong,p")).filter((child) =>
          ORDER_ID.test((child.textContent || "").trim())
        );
        const unique = new Set(ids.map((child) => (child.textContent || "").trim()));
        if (unique.size === 1) break;
        node = null;
        break;
      }
      if (node && !rows.includes(node)) rows.push(node);
    }
    return rows;
  }

  // The service is the shortest self-contained node naming a carrier service.
  // "Buyer paid $1.00 for eBay Standard Envelope…" is prose about what the buyer
  // chose, not the service we set, so exact-match short text only.
  function rowServiceText(row) {
    const select = Array.from(row.querySelectorAll("select")).find(visible);
    if (select) return (select.selectedOptions[0]?.textContent || "").trim();
    const nodes = Array.from(row.querySelectorAll('[role="combobox"],button,span,div,p,a')).filter(visible);
    for (const node of nodes) {
      const text = (node.textContent || "").trim();
      if (!text || text.length > 40 || text.includes("$") || !SERVICE_TEXT.test(text)) continue;
      if (Array.from(node.children).some((child) => (child.textContent || "").trim() === text)) continue;
      return text;
    }
    return "";
  }

  function standardEnvelopeRowCount() {
    const services = orderRows().map(rowServiceText).filter(Boolean);
    if (services.length) {
      return {
        total: services.length,
        applied: services.filter((text) => /standard envelope/i.test(text)).length,
      };
    }
    const controls = rowServiceControls();
    return {
      total: controls.length,
      applied: controls.filter((control) => /standard envelope/i.test(controlText(control))).length,
    };
  }

  async function clickCombineAndVerify() {
    if (combinedStateVisible()) return;
    const beforeCount = findEditCount();
    let disabledSince = 0;
    const initialControls = await waitFor(() => {
      const controls = findCombineControls();
      const enabled = controls.filter((control) => !controlDisabled(control));
      if (enabled.length) return { enabled };
      if (!controls.length) {
        disabledSince = 0;
        return null;
      }
      // Row counts have already settled, so a Combine that stays greyed out for
      // a beat is eBay's final answer rather than a hydration artifact. eBay
      // greys it out when no two shipments share a buyer.
      if (!disabledSince) disabledSince = Date.now();
      return Date.now() - disabledSince >= 400 ? { enabled: [] } : null;
    }, 8000);
    if (!initialControls) throw new Error("Combine orders per buyer never appeared.");
    if (!initialControls.enabled.length) {
      setStatus("No orders to combine; skipping.");
      return;
    }
    watchCombineNetwork();

    for (let attempt = 0; attempt < 8; attempt += 1) {
      const combine = findCombineControls().find((control) => !controlDisabled(control));
      if (!combine) return;
      setStatus(attempt ? "Retrying Combine orders per buyer…" : "Combining orders per buyer…");
      combine.scrollIntoView?.({ block: "center" });
      combine.focus?.();
      combine.click?.();

      // Some eBay variants open a confirmation dialog instead of combining
      // immediately. Confirm only the explicit, visible Combine action.
      const confirm = await waitFor(
        () => clickables().find((node) => node !== combine && /^combine(?: orders)?$/i.test(label(node))),
        2000
      );
      if (confirm) confirm.click();

      const disabled = await waitFor(() => {
        const current = findCombineControls();
        return controlDisabled(combine) || current.some(controlDisabled);
      }, 3000);
      if (disabled) {
        setStatus("Waiting for eBay to save the combined shipment…");
        const backendConfirmed = await waitFor(() => {
          const currentCount = findEditCount();
          return combineNetworkState.started > 0 &&
            combineNetworkState.pending === 0 &&
            combinedStateVisible() &&
            beforeCount !== null &&
            currentCount !== null &&
            currentCount < beforeCount;
        }, 30000);
        if (!backendConfirmed) throw new Error("eBay did not confirm the combined shipment was saved.");
        return;
      }

      // If eBay replaced the link outright, accept that only when the shipment
      // count also confirms that combining happened.
      const replacedAndCombined = await waitFor(() => {
        const currentCount = findEditCount();
        return !combine.isConnected &&
          combineNetworkState.started > 0 &&
          combineNetworkState.pending === 0 &&
          combinedStateVisible() &&
          beforeCount !== null &&
          currentCount !== null &&
          currentCount < beforeCount;
      }, 3000);
      if (replacedAndCombined) return;
    }
    throw new Error("Combine orders per buyer never became disabled after clicking.");
  }

  function waitFor(probe, timeoutMs) {
    return new Promise((resolve) => {
      let settled = false;
      let observer = null;
      let interval = null;
      let timeout = null;

      const finish = (value) => {
        if (settled) return;
        settled = true;
        observer?.disconnect();
        clearInterval(interval);
        clearTimeout(timeout);
        resolve(value);
      };

      const check = () => {
        let result = null;
        try { result = probe(); } catch (error) { result = null; }
        if (result) finish(result);
      };

      check();
      if (settled) return;
      observer = new MutationObserver(check);
      observer.observe(document.documentElement, { childList: true, subtree: true, attributes: true });
      // Controlled input properties do not always produce DOM mutations.
      interval = setInterval(check, 50);
      timeout = setTimeout(() => finish(null), timeoutMs);
    });
  }

  function setNativeValue(input, value) {
    const descriptor = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), "value");
    if (descriptor && descriptor.set) descriptor.set.call(input, value);
    else input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function findSelectAll() {
    const boxes = Array.from(document.querySelectorAll('input[type="checkbox"],[role="checkbox"]')).filter(visible);
    return boxes.find((box) => /select all/i.test(label(box) + " " + (box.parentElement?.textContent || ""))) || boxes[0];
  }

  function checked(control) {
    return !!(control && (control.checked || control.getAttribute("aria-checked") === "true"));
  }

  function findEditDialog(apply) {
    const semantic = apply.closest('[role="dialog"]') || apply.closest("form");
    if (semantic) return semantic;
    let node = apply.parentElement;
    while (node && node !== document.body) {
      const text = node.textContent || "";
      if (/label options/i.test(text) && /\bservice\b/i.test(text)) return node;
      node = node.parentElement;
    }
    return document.body;
  }

  function findServiceControl(modal) {
    // Find the control from the Service row. eBay mounts this row before it
    // finishes hydrating the eligible services, so option presence cannot be
    // used to identify readiness here.
    const serviceLabels = Array.from(modal.querySelectorAll("label,span,div,p")).filter((node) => {
      if (!visible(node) || !/^service$/i.test((node.textContent || "").trim())) return false;
      return !Array.from(node.children).some((child) => /^service$/i.test((child.textContent || "").trim()));
    });
    for (const serviceLabel of serviceLabels) {
      let row = serviceLabel.parentElement;
      for (let depth = 0; row && depth < 6; depth += 1, row = row.parentElement) {
        const control = row.querySelector('select,button,[role="combobox"]');
        if (control && visible(control) && control !== serviceLabel) {
          return { control, native: control.tagName === "SELECT" };
        }
      }
    }

    const labelled = Array.from(modal.querySelectorAll('select,button,[role="combobox"]')).find((control) =>
      visible(control) && /^service$/i.test(control.getAttribute("aria-label") || "")
    );
    if (labelled) return { control: labelled, native: labelled.tagName === "SELECT" };
    return null;
  }

  async function chooseStandardEnvelope(modal) {
    const found = await waitFor(() => findServiceControl(modal), 10000);
    if (!found) return false;
    const { control, native } = found;

    if (native) {
      if (/standard envelope/i.test(control.selectedOptions[0]?.textContent || "")) return true;
      // A visible "No change" select is only the loading shell. React Testing
      // Library's waitFor equivalent here waits for the desired option itself.
      const option = await waitFor(() => {
        if (controlDisabled(control)) return null;
        return Array.from(control.options).find((item) =>
          !item.disabled && /standard envelope/i.test(item.textContent || "")
        ) || null;
      }, 30000);
      if (!option) return false;
      setNativeValue(control, option.value);
      return !!(await waitFor(
        () => (control.value === option.value && /standard envelope/i.test(control.selectedOptions[0]?.textContent || "")),
        5000
      ));
    }

    if (/standard envelope/i.test(label(control))) return true;
    const readyControl = await waitFor(() => (!controlDisabled(control) ? control : null), 30000);
    if (!readyControl) return false;
    readyControl.click();
    const option = await waitFor(
      () => {
        const options = Array.from(document.querySelectorAll('[role="option"],li,button')).filter(
          (node) => visible(node) && !controlDisabled(node) && /standard envelope/i.test(label(node))
        );
        options.sort((a, b) => label(a).length - label(b).length);
        return options[0] || null;
      },
      30000
    );
    if (!option) return false;
    option.click();
    return !!(await waitFor(() => {
      const current = findServiceControl(modal);
      return current && /standard envelope/i.test(label(current.control));
    }, 10000));
  }

  function findWeightInputs(modal) {
    const inputs = Array.from(modal.querySelectorAll('input[type="number"],input[inputmode="numeric"],input[type="text"]')).filter(visible);
    function nearbyUnit(input) {
      let node = input.parentElement;
      for (let depth = 0; node && depth < 4; depth += 1, node = node.parentElement) {
        const text = (node.textContent || "").trim();
        if (text.length <= 40 && /\b(oz|lb)\b/i.test(text)) return text;
      }
      return "";
    }
    const ounce = inputs.find((input) => /\boz\b/i.test(nearbyUnit(input)));
    const pound = inputs.find((input) => input !== ounce && /\blb\b/i.test(nearbyUnit(input)));
    return ounce ? { ounce, pound } : null;
  }

  async function setOneOunce(modal) {
    const fields = await waitFor(() => findWeightInputs(modal), 10000);
    if (!fields) return false;
    const { ounce, pound } = fields;
    setNativeValue(ounce, "1");
    if (pound) setNativeValue(pound, "");
    return !!(await waitFor(() => String(ounce.value) === "1" && (!pound || !String(pound.value)), 5000));
  }

  async function run() {
    showStatus();

    setStatus("Selecting all labels…");
    const selectAll = await waitFor(findSelectAll, 10000);
    if (!selectAll) throw new Error("Could not find Select all.");
    if (!checked(selectAll)) selectAll.click();
    if (!(await waitFor(() => checked(findSelectAll()), 5000))) throw new Error("eBay did not select all labels.");

    // Combining rebuilds eBay's shipment rows and resets their label options,
    // so it must finish before applying Standard Envelope and weight.
    setStatus("Waiting for every eBay label to finish loading…");
    const loadedCount = await waitForStableEditCount(30000);
    if (!loadedCount) throw new Error("eBay never finished loading the label rows.");
    if (requestedLabelCount && loadedCount !== requestedLabelCount) {
      setStatus(`eBay loaded ${loadedCount} of ${requestedLabelCount} selected orders; continuing…`);
    }

    await clickCombineAndVerify();

    setStatus("Confirming all combined labels are selected…");
    const combinedSelectAll = await waitFor(findSelectAll, 10000);
    if (!combinedSelectAll) throw new Error("Could not find Select all after combining orders.");
    if (!checked(combinedSelectAll)) combinedSelectAll.click();
    if (!(await waitFor(() => checked(findSelectAll()), 5000))) {
      throw new Error("eBay did not select all combined labels.");
    }

    // Snapshot after combining, which rebuilds rows and resets their options, so
    // the final message can separate rows we changed from rows eBay already had.
    const before = standardEnvelopeRowCount();

    setStatus("Opening Edit labels…");
    const edit = await waitFor(() => findClickable(/^edit(?:\s*\(\d+\))?$/i), 10000);
    if (!edit) throw new Error("Could not find the Edit button.");
    edit.click();

    const apply = await waitFor(() => findClickable(/apply all to selected labels/i), 10000);
    if (!apply) throw new Error("Edit labels dialog did not open.");
    const modal = findEditDialog(apply);

    setStatus("Setting Standard Envelope and 1 oz…");
    if (!(await chooseStandardEnvelope(modal))) throw new Error("Could not select Standard Envelope.");
    if (!(await setOneOunce(modal))) throw new Error("Could not set the weight to 1 oz.");

    setStatus("Applying settings to every selected label…");
    const readyApply = await waitFor(() => (!apply.disabled && apply.getAttribute("aria-disabled") !== "true" ? apply : null), 5000);
    if (!readyApply) throw new Error("eBay did not enable Apply all to selected labels.");
    readyApply.click();
    if (!(await waitFor(() => (!visible(readyApply) ? true : null), 10000))) {
      throw new Error("eBay did not apply the label settings.");
    }

    armLabelCapture();
    setStatus("Confirming every row took the new label options…");
    await waitFor(() => {
      const current = standardEnvelopeRowCount();
      return current.total && current.applied === current.total ? current : null;
    }, 4000);
    const rows = standardEnvelopeRowCount();
    const changed = Math.max(0, rows.applied - before.applied);
    console.info("[PCL eBay] read back", orderRows().length, "rows:", orderRows().map(rowServiceText));
    if (!rows.total) {
      // Row services were not readable, so claim only what we know happened.
      setStatus(
        `Applied Standard Envelope and 1 oz to ${loadedCount} labels, but could not read them back — check each row before purchasing.`,
        "ok"
      );
      return;
    }
    if (rows.applied < rows.total) {
      setStatus(
        `Standard Envelope on ${rows.applied} of ${rows.total} labels (changed ${changed}) — set the rest manually before purchasing.`,
        "error"
      );
      return;
    }
    setStatus(
      `Ready — ${rows.total} labels on Standard Envelope, 1 oz (changed ${changed}, ${before.applied} already set). Review and purchase; the PDF prints to FlashLabel Pro.`,
      "ok"
    );
  }

  // "Print labels" and "Download labels" carry an identical href and differ only
  // by the download attribute — and only the download produces the file the
  // worker prints from. Match on that attribute rather than the button text.
  function findDownloadLabels() {
    const links = Array.from(document.querySelectorAll("a[download]")).filter(visible);
    return (
      links.find((node) => /\/label-service\/label\/[^/]+\/download/i.test(node.getAttribute("href") || "")) ||
      links.find((node) => /download labels/i.test(label(node))) ||
      null
    );
  }

  // Tell the worker a label PDF is on its way. chrome.downloads.onCreated is
  // supposed to catch this on its own, but it is a single silent trigger: if the
  // worker misses it the labels never print and the tab never closes, which is
  // what happens in practice. This second, in-page trigger is idempotent — the
  // worker drops a repeat within its dedupe window.
  function announceLabelDownload() {
    try {
      chrome.runtime.sendMessage({ type: "EBAY_LABEL_DOWNLOAD_STARTED", startedMs: Date.now() }, () => {
        void chrome.runtime.lastError; // the worker may answer after this tab closes
      });
    } catch (error) {
      /* the download itself still happened */
    }
  }

  // The operator may click Download labels themselves before our own click
  // lands — that PDF has to print too.
  document.addEventListener(
    "click",
    (event) => {
      const link = event.target && event.target.closest && event.target.closest("a[download]");
      if (!link) return;
      if (!/\/label-service\/label\/[^/]+\/download/i.test(link.getAttribute("href") || "")) return;
      announceLabelDownload();
    },
    true
  );

  async function downloadLabels() {
    showStatus();
    setStatus("Downloading the purchased labels…");
    const link = await waitFor(findDownloadLabels, 20000);
    if (!link) throw new Error("Could not find Download labels on eBay's print page.");
    link.click();
    announceLabelDownload();
    // From here the worker takes over: it waits for the PDF, prints it, focuses
    // the app and closes this tab. Leave a status behind in case the download
    // is blocked.
    setStatus("Labels downloading — printing to FlashLabel Pro.", "ok");
  }

  // eBay's bulk flow is a single-page app: buying labels client-routes from
  // /ship/bulk to /ship/bulk/print/<id> WITHOUT a page load, so a content script
  // that decided what to do at load time never learns it is now on the print
  // page — the auto-download simply never ran. Watch the path instead of
  // trusting the URL we happened to load with.
  let printPageHandled = false;
  function runPrintPage() {
    if (printPageHandled) return;
    printPageHandled = true;
    downloadLabels().catch((error) => setStatus(error.message || "eBay label automation stopped.", "error"));
  }

  if (isPrintPage) {
    runPrintPage();
  } else {
    run().catch((error) => setStatus(error.message || "eBay label automation stopped.", "error"));
    setInterval(() => {
      if (!printPageHandled && /^\/ship\/[^/]+\/print\//.test(location.pathname)) runPrintPage();
    }, 750);
  }
})();
