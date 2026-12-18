// Drives a shipping run armed by the local app. It only acts on explicitly
// requested order IDs and reports success before the app changes local state.
//
// Every backend call goes through the service worker (src/background.js). A
// content script's fetch carries the PAGE's origin, so hitting 127.0.0.1 from
// here is subject to page CORS — the backend only allows the app's own
// localhost origins, so the portal's origin was rejected at preflight and every
// call died as a bare "Failed to fetch". Only the worker can reach the backend
// under the extension's host_permissions.
(function () {
  "use strict";

  if (window.__pclShippingLoaded) return;
  window.__pclShippingLoaded = true;

  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const visible = (el) => !!el && !!(el.offsetParent || el.getClientRects().length);

  function bridge(type, extra) {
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

  async function poll(probe, timeout = 15000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      const value = probe();
      if (value) return value;
      await wait(250);
    }
    return null;
  }

  function status(text, error) {
    let panel = document.getElementById("pcl-shipping-status");
    if (!panel) {
      panel = document.createElement("div");
      panel.id = "pcl-shipping-status";
      Object.assign(panel.style, {
        position: "fixed", right: "18px", bottom: "18px", zIndex: "2147483647",
        maxWidth: "360px", padding: "12px 14px", borderRadius: "10px",
        background: "#171923", color: "#f4f4f5", font: "13px/1.4 sans-serif",
        border: `1px solid ${error ? "#ef4444" : "#3f3f46"}`, boxShadow: "0 12px 35px #0008",
      });
      document.documentElement.appendChild(panel);
    }
    panel.textContent = text;
    panel.style.borderColor = error ? "#ef4444" : "#3f3f46";
  }

  // EXACT text only. Substring matching is unsafe on this page: the Orders view
  // is full of the word "ship" — the "Ready to Ship" filter chip, "Export
  // Shipping", the "Shipping Amt"/"Shipping Type" column sorts. A loose
  // findAction(["ship"]) fallback here once matched the filter chip and removed
  // the Ready-to-Ship filter, which emptied the table; the run then read the
  // vanished rows as "shipped" and marked real orders shipped. Never again.
  function findExactAction(text) {
    const wanted = text.toLowerCase();
    return Array.from(document.querySelectorAll('button, [role="button"], [role="menuitem"]')).find(
      (el) => visible(el) && (el.textContent || "").trim().toLowerCase() === wanted
    );
  }

  function findOrderRow(orderId) {
    const textNode = Array.from(document.querySelectorAll("td, [role=cell], a, span")).find(
      (el) => visible(el) && (el.textContent || "").trim() === orderId
    );
    return textNode?.closest('tr, [role="row"]') || null;
  }

  // Find every requested order the portal is currently showing.
  function locateOrders(orderIds) {
    const found = [];
    for (const orderId of orderIds) {
      const row = findOrderRow(orderId);
      const checkbox = row?.querySelector('input[type="checkbox"], [role="checkbox"]');
      if (checkbox) found.push({ orderId, checkbox });
    }
    return found;
  }

  // Wait for the Ready-to-Ship grid to actually hold this run's data.
  //
  // The settle condition is deliberately POSITIVE: keep polling until the set of
  // located orders stops growing, and only trust it once we have seen at least
  // one of them. A skeleton/loading grid has rows and a matching row count, so
  // "the table looks rendered" is not evidence that a missing order is absent —
  // an earlier version inferred exactly that and reported four orders as already
  // shipped while three of them were on screen.
  async function awaitLocatedOrders(orderIds) {
    let best = [];
    let stableFor = 0;
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline) {
      const found = locateOrders(orderIds);
      if (found.length > best.length) {
        best = found;
        stableFor = 0;
      } else if (found.length === best.length) {
        stableFor += 1;
      }
      // Everything showed up, or the count held steady for ~1.5s after we had
      // seen real data. Re-locate so the elements are fresh, not stale React nodes.
      if (best.length === orderIds.length) return locateOrders(orderIds);
      if (best.length > 0 && stableFor >= 6) return locateOrders(orderIds);
      await wait(250);
    }
    return best.length ? locateOrders(orderIds) : [];
  }

  // ── "You already shipped it by hand" ─────────────────────────────────────
  //
  // An order that isn't in the Ready-to-Ship grid is usually one the operator
  // already marked shipped on the portal. Absence alone never proves that (see
  // awaitLocatedOrders), so we go and read the order's ACTUAL status: widen the
  // quick filter to All, search the order number, and look at its Status cell.
  // Confirmed against the live portal 2026-07-25 — a hand-shipped order reads
  // "Shipped - In Transit".
  //
  // This pass runs only AFTER the Mark as Shipped click, and it never selects a
  // row or clicks an action, so re-filtering the table here cannot influence
  // what gets shipped.
  const SHIPPED_STATUS = /^(shipped|delivered|completed)\b/i;

  function findQuickFilterAll() {
    return Array.from(document.querySelectorAll('input[type="radio"]')).find(
      (radio) =>
        visible(radio) &&
        (radio.id === "OrderIndex_QuickFilters_RadioAll" ||
          Array.from(radio.labels || []).some((label) => /^all$/i.test((label.textContent || "").trim())))
    );
  }

  function findSearchBox() {
    return Array.from(document.querySelectorAll("input")).find(
      (input) => visible(input) && (input.id === "searchTerm" || /order number/i.test(input.placeholder || ""))
    );
  }

  // Vue's v-model listens for `input`; assigning .value alone is invisible to it.
  function typeInto(input, text) {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setter.call(input, text);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", keyCode: 13, bubbles: true }));
    input.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", keyCode: 13, bubbles: true }));
  }

  function rowStatusIsShipped(row) {
    const cells = Array.from(row.querySelectorAll('td, [role="cell"]'));
    return cells.some((cell) => SHIPPED_STATUS.test((cell.innerText || "").trim()));
  }

  async function verifyAlreadyShipped(orderIds) {
    const confirmed = [];
    const all = findQuickFilterAll();
    if (!all) return confirmed;
    if (!all.checked) all.click();
    await wait(2500);
    const box = findSearchBox();
    if (!box) return confirmed;

    for (const orderId of orderIds) {
      typeInto(box, orderId);
      const row = await poll(() => {
        const cell = Array.from(document.querySelectorAll('td, [role="cell"], a, span')).find(
          (el) => visible(el) && (el.textContent || "").trim() === orderId
        );
        return cell?.closest('tr, [role="row"]') || null;
      }, 8000);
      if (row && rowStatusIsShipped(row)) confirmed.push(orderId);
    }
    return confirmed;
  }

  function describe(shippedCount, unconfirmed, alreadyShipped) {
    const parts = [];
    if (shippedCount) parts.push(`${shippedCount} order(s) marked shipped`);
    if (alreadyShipped) parts.push(`${alreadyShipped} already shipped on TCGplayer`);
    if (unconfirmed.length) parts.push(`${unconfirmed.length} left alone (not found on this page)`);
    return parts.join(", ") || "Nothing to ship";
  }

  // Report only what we actually clicked, plus anything the portal itself told
  // us was already shipped. `unconfirmed` orders stay awaiting shipment in the
  // app for the operator to resolve by hand.
  async function finish(runId, unconfirmed, shippedCount, alreadyShipped) {
    const done = await bridge("COMPLETE_SHIPPING_RUN", { runId, unconfirmed });
    if (!done.ok) {
      status(`Shipped on TCGplayer, but the app didn't record it: ${done.error || "unknown"}`, true);
      return;
    }
    status(`${describe(shippedCount, unconfirmed, alreadyShipped)}. You can return to the app.`);
    // Ask the worker to close us and try it ourselves — whichever lands first.
    // The worker's chrome.tabs.remove doesn't depend on this page surviving.
    setTimeout(() => {
      bridge("CLOSE_TAB", {});
      try {
        window.close();
      } catch (e) {
        /* the panel already says we're done */
      }
    }, 2000);
  }

  async function runShipping(run) {
    await bridge("SHIPPING_RUN_RUNNING", { runId: run.runId });
    status(`Finding ${run.orderIds.length} TCGplayer order(s)…`);

    const present = await awaitLocatedOrders(run.orderIds);
    const found = new Set(present.map((entry) => entry.orderId));
    let unconfirmed = run.orderIds.filter((orderId) => !found.has(orderId));

    // Not one order turned up. Usually that means they were already shipped by
    // hand, but it can equally be a page that never loaded — so go and read
    // their real status instead of guessing either way.
    if (!present.length) {
      status(`None are in Ready-to-Ship — checking whether they already shipped…`);
      const alreadyShipped = await verifyAlreadyShipped(run.orderIds);
      if (!alreadyShipped.length) {
        throw new Error(
          `None of the ${run.orderIds.length} order(s) are on this page, and TCGplayer doesn't show them as ` +
            "shipped either. Check the Ready-to-Ship filter and retry."
        );
      }
      unconfirmed = run.orderIds.filter((orderId) => !alreadyShipped.includes(orderId));
      await finish(run.runId, unconfirmed, 0, alreadyShipped.length);
      return;
    }

    for (const { checkbox } of present) {
      const checked = checkbox.checked || checkbox.getAttribute("aria-checked") === "true";
      if (!checked) checkbox.click();
    }

    // Guard the irreversible click: only proceed once the portal itself agrees
    // exactly this many rows are selected. "N item(s) selected" is its own text.
    const selectionOk = await poll(() => {
      const body = document.body?.innerText || "";
      const m = body.match(/(\d+)\s+items?\s+selected/i);
      return m && Number(m[1]) === present.length;
    }, 8000);
    if (!selectionOk) {
      throw new Error(`TCGplayer never reported ${present.length} selected row(s) — nothing was shipped.`);
    }

    // "Mark as Shipped" only exists once rows are selected — it renders into a
    // bulk-action bar (Pull Sheet / Packing Slip / Export Shipping / Mark as
    // Shipped / Cancel). Verified against the live portal 2026-07-20.
    status(`Selected ${present.length} order(s). Marking shipped…`);
    const action = await poll(() => findExactAction("mark as shipped"), 10000);
    if (!action) throw new Error('The "Mark as Shipped" action did not appear.');

    // There is NO confirmation prompt — this click ships immediately.
    action.click();

    // The portal answers with a result modal that states the count outright:
    //   title   "Mark as Shipped"
    //   content "Orders selected from list: N
    //            Selected orders marked as Shipped: M"
    // That count is the only completion signal we trust. Rows leaving the table
    // is NOT proof — clearing a filter empties it too, which is how an earlier
    // version convinced itself it had shipped orders it never touched.
    const confirmed = await poll(() => {
      const text = Array.from(document.querySelectorAll(".tcg-modal-content"))
        .filter(visible)
        .map((el) => el.innerText || "")
        .join("\n");
      const m = text.match(/marked as Shipped:\s*(\d+)/i);
      return m ? { shipped: Number(m[1]) } : null;
    }, 20000);

    if (!confirmed) {
      throw new Error(
        "TCGplayer never confirmed the shipment. Check the Orders page before retrying — " +
          "the orders may or may not have shipped."
      );
    }
    if (confirmed.shipped < present.length) {
      throw new Error(
        `TCGplayer reported only ${confirmed.shipped} of ${present.length} order(s) marked shipped. ` +
          "Resolve the rest on the portal."
      );
    }

    const closeBtn = findExactAction("close");
    if (closeBtn) closeBtn.click();

    // Anything we couldn't find is usually already shipped by hand. Now that the
    // click is behind us, it is safe to re-filter the table and check.
    let alreadyShipped = [];
    if (unconfirmed.length) {
      status(`Shipped ${present.length}. Checking whether the other ${unconfirmed.length} already shipped…`);
      alreadyShipped = await verifyAlreadyShipped(unconfirmed);
      unconfirmed = unconfirmed.filter((orderId) => !alreadyShipped.includes(orderId));
    }

    await finish(run.runId, unconfirmed, present.length, alreadyShipped.length);
  }

  async function attempt() {
    const run = await bridge("FETCH_SHIPPING_RUN");
    // A missing backend or an unarmed run is not an error — this script loads on
    // every portal page, and most of the time there is simply no run to drive.
    if (!run.ok || !run.armed || !run.runId || !run.orderIds?.length) return false;
    try {
      await runShipping(run);
    } catch (error) {
      const message = error?.message || "Shipping failed.";
      status(message, true);
      await bridge("COMPLETE_SHIPPING_RUN", { runId: run.runId, error: message });
    }
    return true;
  }

  // The portal is a SPA: document_idle can land before the Orders route has
  // rendered, and the app may arm the run a moment after opening the tab. Poll
  // until a run turns up, then give up rather than watching the page forever.
  let started = false;
  let checking = false;
  let ticks = 0;
  const MAX_TICKS = 80; // ~120s at 1500ms

  async function tick() {
    if (started || checking) return started;
    if (ticks++ >= MAX_TICKS) return true;
    if (!/\/orders(?:\/|\?|$)/i.test(location.pathname + location.search)) return false;
    checking = true;
    let claimed = false;
    try {
      claimed = await attempt();
    } finally {
      checking = false;
    }
    if (claimed) started = true;
    return started;
  }

  const timer = setInterval(async () => {
    if (await tick()) clearInterval(timer);
  }, 1500);
  tick();
})();
