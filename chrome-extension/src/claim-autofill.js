// Claim-form autofill content script.
//
// Runs on USPS Online Claims (onlineclaims.usps.com), the PIP claim portal
// (pip-claim.com), and the eBay shipping-labels page. Pulls the "armed" claim
// from the local Pokemon Card Lister backend (via the background bridge →
// 127.0.0.1, bypassing page CORS) and fills the form fields. It NEVER clicks
// Submit — the human reviews and submits. The one button it does press is USPS
// Step 1's "Search", which is a package lookup, not a submission, and which the
// rest of the wizard cannot render without.
//
// USPS's wizard reveals itself in stages: Step 1 is tracking + shipping date, and
// searching that unfolds Steps 2-8 on the same page (mail service, reason, mailer
// role, payment + recipient addresses, item and value, nickname). So the observer
// runs for the life of the page rather than stopping at the first clean fill.
//
// Every writer below only ever touches an EMPTY field — an untouched text box, a
// select still on its placeholder, a radio group with nothing checked. That makes
// continuous re-filling safe: whatever the user has typed or corrected by hand
// survives, and newly revealed steps still get populated.
//
// Sections matter: "*First Name" appears under BOTH Payment Address (us) and
// Recipient Address (the buyer). Specs carrying a `section` only match inputs
// under that heading, so the buyer's name can never land in the payee block. The
// seller's Payment Address is left blank on purpose — we don't store it.
//
// The exact field names on these third-party forms aren't known ahead of time,
// so matching is heuristic (name / id / placeholder / aria-label / <label> text)
// and the panel transparently reports what filled and what didn't, and shows the
// raw values so any missed field can be pasted by hand.

(function () {
  const PANEL_ID = "pcl-claim-autofill-panel";
  if (window.__pclClaimAutofillLoaded) return;
  window.__pclClaimAutofillLoaded = true;

  // --- tiny DOM helper --------------------------------------------------------
  function el(tag, style, text) {
    const n = document.createElement(tag);
    if (style) n.style.cssText = style;
    if (text != null) n.textContent = text;
    return n;
  }

  // --- backend bridge ---------------------------------------------------------
  function fetchArmedClaim() {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage({ type: "FETCH_CLAIM_AUTOFILL" }, (resp) => {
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

  // --- field matching ---------------------------------------------------------
  // The PIP "File an eBay Shipping Protection Plan Claim" form has NO name/id/
  // placeholder/label attributes on its inputs — fields are identified only by the
  // visible label text that PRECEDES each input in document order. So we resolve a
  // label per input and match on that. Real labels (verified against the live form):
  //   Your eBay ID · Your PayPal Email Address (+ "…again") · Tracking Number ·
  //   Claim Type: Loss/Damage · Ship To Recipient First/Last Name · Your Name.
  // Headings that scope a field, matched against the nearest preceding heading-ish
  // text so a spec can say "only the First Name under Recipient Address".
  const SECTION_RX =
    /^(step\s*\d+\s*:?\s*)?(mailer and recipient address|recipient address|payment address|mailer address|item information|package information|domestic claim nickname|search for package|fees paid)/i;

  const TEXT_SPECS = [
    // USPS Step 1 ("*Tracking Number" / "*Shipping Date", MM/DD/YYYY).
    { key: "ship_date_us", label: "Shipping date", matchers: [/shipping\s*date/i, /(date\s*(of\s*)?)?mail(ed|ing)\s*date/i] },
    { key: "ebay_username", label: "eBay ID", matchers: [/ebay\s*id/i] },
    { key: "your_name", label: "Your name", matchers: [/your\s*name/i] },
    { key: "paypal_email", label: "PayPal email", matchers: [/paypal.*e-?mail/i], all: true },
    { key: "tracking_number", label: "Tracking #", matchers: [/tracking(\s*(#|number))?/i] },
    {
      key: "recipient_first",
      label: "Recipient first name",
      // The live ShipCover form labels these "Buyer's First/Last Name"; PIP's own
      // wording is "Ship To Recipient …" / "Consignee …".
      matchers: [/recipient.*first/i, /ship\s*to.*first/i, /buyer.*first/i, /consignee.*first/i],
    },
    {
      key: "recipient_last",
      label: "Recipient last name",
      matchers: [/recipient.*last/i, /ship\s*to.*last/i, /buyer.*last/i, /consignee.*last/i],
    },
    // USPS Recipient Address block — section-scoped so Payment Address is untouched.
    { key: "recipient_first", label: "Recipient first name", section: /recipient address/i, matchers: [/^\*?first\s*name/i] },
    { key: "recipient_last", label: "Recipient last name", section: /recipient address/i, matchers: [/^\*?last\s*name/i] },
    { key: "recipient_address1", label: "Recipient street", section: /recipient address/i, matchers: [/street\s*address/i] },
    { key: "recipient_address2", label: "Recipient apt/suite", section: /recipient address/i, matchers: [/apt\s*\/?\s*suite/i] },
    { key: "recipient_city", label: "Recipient city", section: /recipient address/i, matchers: [/^\*?city/i] },
    // USPS marks Company Name required even for a residential recipient, and eBay
    // never gives us a buyer's company — "NA" is the answer a human types, so we
    // type it rather than leave a required field red.
    {
      key: "recipient_company",
      constant: "NA",
      label: "Recipient company (NA)",
      section: /recipient address/i,
      matchers: [/company\s*name/i],
    },
    { key: "recipient_zip", label: "Recipient ZIP", section: /recipient address/i, matchers: [/zip\s*code/i] },
    { key: "recipient_phone", label: "Recipient phone", section: /recipient address/i, matchers: [/phone\s*number/i] },
    // USPS Step 6 — Item Information. USPS asks for the item value EXCLUDING
    // postage, which is exactly what `amount` already holds.
    { key: "item_name", label: "Item name", matchers: [/item\s*name/i] },
    { key: "item_description", label: "Item description", matchers: [/item\s*description/i] },
    { key: "purchase_date_us", label: "Purchase date", matchers: [/purchase\s*date/i] },
    { key: "amount", label: "Amount requested", matchers: [/amount\s*requested/i] },
    // USPS Step 7.
    { key: "claim_nickname", label: "Claim nickname", matchers: [/claim\s*nickname/i] },
  ];

  // USPS Step 2 is two <select>s; Recipient Address adds a third. `option` returns
  // the regex that picks the right choice from that dropdown's option text:
  //   Mail Service → Insured Mail (including Priority Mail® and USPS Ground
  //     Advantage™) | Priority Mail Express® | …COD | Registered Mail® | …
  //   Reason for Claim → Lost | Damaged Contents | Missing Contents | …
  // Mail service is an ASSUMPTION: we never recorded which USPS service bought the
  // label, and Ground Advantage/Priority — everything this seller ships — all sit
  // under "Insured Mail". Priority Mail Express is its own option, so the panel
  // names this as assumed for the user to correct on the rare Express claim.
  const SELECT_SPECS = [
    {
      key: "mail_service",
      label: "Mail service (assumed Insured Mail)",
      matchers: [/mail\s*service/i],
      option: () => (text) => /insured\s*mail/i.test(text),
    },
    {
      key: "reason",
      label: "Reason for claim",
      matchers: [/reason\s*for\s*claim/i],
      option: (claim) => (text) =>
        claim.reason === "damage" ? /damaged\s*contents/i.test(text) : /^lost$/i.test(text),
    },
    {
      key: "recipient_state",
      label: "Recipient state",
      section: /recipient address/i,
      matchers: [/^\*?state/i],
      // eBay gives us the 2-letter code. The dropdown may show the code or the
      // full state name, so match the option's VALUE first — that's the code on
      // every state select we've seen — then fall back to the visible text.
      option: (claim) => {
        const code = claim.recipient_state.trim().toUpperCase();
        return (text, value) =>
          value.trim().toUpperCase() === code || text.toUpperCase() === code || text.toUpperCase().endsWith(`(${code})`);
      },
    },
  ];

  // Radios, matched on the text that FOLLOWS the input (both forms label them that
  // way). `avoid` guards against the sibling option's wording.
  const RADIO_SPECS = [
    {
      key: "mailer_role",
      label: "Mailer/recipient (mailer)",
      want: () => /i was the mailer/i,
      avoid: () => /recipient/i,
    },
    {
      // PIP's Loss/Damage radio pair; USPS asks the same thing via a dropdown.
      key: "reason",
      label: "Claim type",
      want: (claim) => (claim.reason === "damage" ? /\bdamage\b/i : /\bloss\b/i),
      avoid: (claim) => (claim.reason === "damage" ? /\bloss\b/i : /\bdamage\b/i),
    },
  ];

  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const REQUIRED_ONLY = /^[\s(*]*required( field)?[\s).:]*$/i;
  // Two letters in a row = real words. Filters out the fragments that sit closest
  // to an input and would otherwise BE its label: USPS's ZIP box is preceded by
  // the "™" of "*ZIP Code<sup>TM</sup>", and a bare "*" or ":" is just as useless.
  const HAS_WORD = /[a-z]{2}/i;

  // "recipientZipCode" / "recipient_zip_code" → "recipient Zip Code", so a name or
  // id can be matched with the same regexes as visible label text.
  const humanize = (s) => clean((s || "").replace(/[_\-.]+/g, " ").replace(/([a-z\d])([A-Z])/g, "$1 $2"));

  // The element closest to an input is often only a FRAGMENT of its label: USPS
  // writes "*ZIP Code<sup>TM</sup>", so the nearest node is the bare "TM". Climb
  // to the outermost wrapper that still reads as one label — short text, no form
  // control inside it — and take that whole text instead.
  function widestLabel(node) {
    let best = node;
    for (let p = node.parentElement; p && p !== document.body; p = p.parentElement) {
      if (p.querySelector("input, select, textarea, button")) break;
      if (clean(p.innerText || p.textContent).length > 70) break;
      best = p;
    }
    return best;
  }

  // Nearest preceding element (document order) whose text reads like a label.
  function precedingText(input, all) {
    const idx = all.indexOf(input);
    for (let j = idx - 1; j >= 0 && j > idx - 60; j--) {
      const el = all[j];
      if (/^(input|select|textarea|button)$/i.test(el.tagName)) continue;
      const whole = widestLabel(el);
      const t = clean(whole.innerText || whole.textContent);
      if (!t || t.length > 70 || !HAS_WORD.test(t) || REQUIRED_ONLY.test(t)) continue;
      return t;
    }
    return "";
  }

  // Every string that could name this field: its <label for>, wrapping <label>,
  // ARIA label, placeholder, name/id, and the text preceding it. A spec matches
  // when ANY of them matches — no single source survives every form.
  function labelsFor(input, all) {
    const out = [];
    const push = (t) => {
      const c = clean(t);
      if (c && c.length <= 70 && HAS_WORD.test(c) && !out.includes(c)) out.push(c);
    };
    if (input.id) {
      // Compared by property rather than a [for="…"] selector: ids on these forms
      // aren't guaranteed to be selector-safe.
      document.querySelectorAll("label[for]").forEach((l) => {
        if (l.htmlFor === input.id) push(l.innerText || l.textContent);
      });
    }
    const wrapping = input.closest("label");
    if (wrapping) push(wrapping.innerText || wrapping.textContent);
    push(input.getAttribute("aria-label"));
    push(input.getAttribute("placeholder"));
    push(humanize(input.getAttribute("name")));
    push(humanize(input.id));
    push(precedingText(input, all));
    return out;
  }

  const labelMatches = (spec, labels) => (labels || []).some((l) => spec.matchers.some((rx) => rx.test(l)));

  // Nearest preceding section heading, so section-scoped specs can tell the
  // Recipient Address block apart from the Payment Address block above it.
  function resolveSection(node, all) {
    const idx = all.indexOf(node);
    for (let j = idx - 1; j >= 0 && j > idx - 800; j--) {
      const t = clean(all[j].innerText || all[j].textContent);
      if (t && t.length <= 70 && SECTION_RX.test(t)) return t;
    }
    return "";
  }

  function followingText(el) {
    let n = el.nextSibling;
    while (n) {
      const t = n.nodeType === 3 ? clean(n.textContent) : clean(n.innerText || n.textContent);
      if (t) return t;
      n = n.nextSibling;
    }
    return "";
  }

  // React/Angular controlled inputs ignore a plain `.value =`; go through the
  // native setter so the framework's onChange actually fires.
  function setNativeValue(input, value) {
    const proto = Object.getPrototypeOf(input);
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && desc.set) desc.set.call(input, value);
    else input.value = value;
  }

  const INPUT_SELECTOR =
    'input[type="text"], input[type="email"], input[type="tel"], input[type="date"], input:not([type]), textarea';

  function visibleInputs() {
    return Array.from(document.querySelectorAll(INPUT_SELECTOR)).filter(
      (i) => !i.disabled && !i.readOnly && i.offsetParent !== null
    );
  }

  // A native <input type="date"> only accepts ISO; every other field takes the
  // value as-is (USPS's own date boxes are text inputs wanting MM/DD/YYYY).
  const ISO_DATE_KEYS = { ship_date_us: "ship_date", purchase_date_us: "purchase_date" };

  function valueFor(input, spec, claim) {
    if (spec.constant) return spec.constant;
    if (input.type === "date" && ISO_DATE_KEYS[spec.key]) {
      return claim[ISO_DATE_KEYS[spec.key]] || toIso(claim[spec.key]);
    }
    return claim[spec.key];
  }

  // MM/DD/YYYY → YYYY-MM-DD, for the rare native date input.
  function toIso(us) {
    const m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(us || "");
    return m ? `${m[3]}-${m[1]}-${m[2]}` : "";
  }

  function visibleSelects() {
    return Array.from(document.querySelectorAll("select")).filter((el) => !el.disabled && el.offsetParent !== null);
  }

  // "Empty" is the whole safety model: we only ever write into a field nobody has
  // filled, so re-running as the wizard unfolds never clobbers a hand correction.
  const isEmptyInput = (i) => !clean(i.value);
  const isEmptySelect = (sel) =>
    sel.selectedIndex <= 0 || !clean(sel.value) || /^select$/i.test(clean(sel.options[sel.selectedIndex]?.textContent));

  function fillSelect(select, matches) {
    const option = Array.from(select.options).find((o) => matches(clean(o.textContent), o.value || ""));
    if (!option) return false;
    setNativeValue(select, option.value);
    select.dispatchEvent(new Event("input", { bubbles: true }));
    select.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  }

  // Skip a group where the user (or a previous pass) already chose something.
  function radioGroupAnswered(radio) {
    if (!radio.name) return radio.checked;
    return Array.from(document.querySelectorAll(`input[type="radio"][name="${CSS.escape(radio.name)}"]`)).some(
      (r) => r.checked
    );
  }

  function fillRadio(all, want, avoid) {
    const radios = Array.from(document.querySelectorAll('input[type="radio"]')).filter(
      (r) => !r.disabled && r.offsetParent !== null
    );
    for (const r of radios) {
      const own = followingText(r);
      const text = own || labelsFor(r, all)[0] || "";
      if (!want.test(text)) continue;
      if (avoid && avoid.test(text)) continue;
      if (radioGroupAnswered(r)) return true; // already answered → nothing to do
      r.click();
      return true;
    }
    return false;
  }

  function fillText(input, value) {
    input.focus();
    setNativeValue(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    input.blur();
  }

  // Gate: is the actual claim FORM on this page? True only when inputs whose
  // labels match claim fields are present. The eBay shipping-labels page mentions
  // "Create claim" and shows tracking numbers, but has none of these input fields,
  // so it reads as false and we stay completely invisible there — the panel only
  // appears once the user opens the real PIP / ShipCover claim form.
  function detectClaimForm() {
    const all = Array.from(document.querySelectorAll("*"));
    const textHit = visibleInputs().some((i) => {
      const labels = labelsFor(i, all);
      return TEXT_SPECS.some((s) => labelMatches(s, labels));
    });
    if (textHit) return true;
    // Later wizard steps drop the text fields entirely — a matching dropdown is
    // just as much "the claim form" as a matching text box.
    return visibleSelects().some((sel) => {
      const labels = labelsFor(sel, all);
      return SELECT_SPECS.some((s) => labelMatches(s, labels));
    });
  }

  function runFill(claim) {
    const all = Array.from(document.querySelectorAll("*"));
    const inputs = visibleInputs();

    const labels = new Map(inputs.map((i) => [i, labelsFor(i, all)]));
    const sections = new Map(inputs.map((i) => [i, resolveSection(i, all)]));
    const used = new Set();
    const filled = [];
    const missed = [];
    // First field matched per spec, whether or not we wrote to it — the State
    // fallback below needs the recipient's city/street box as a position anchor.
    const anchors = {};

    // A spec matches a field when any of its labels matches AND, if the spec is
    // scoped, the field sits under that section heading.
    const matchesSpec = (spec, node, labelMap, sectionMap) =>
      labelMatches(spec, labelMap.get(node)) &&
      (!spec.section || spec.section.test(sectionMap.get(node) || ""));

    for (const spec of TEXT_SPECS) {
      if (!spec.constant && !claim[spec.key]) continue; // no value to place → not counted as missed
      const matches = inputs.filter((i) => !used.has(i) && matchesSpec(spec, i, labels, sections));
      if (!matches.length) continue; // this step doesn't show that field → not a miss
      const targets = spec.all ? matches : [matches[0]];
      targets.forEach((t) => used.add(t));
      if (!anchors[spec.key]) anchors[spec.key] = targets[0];
      const writable = targets.filter(isEmptyInput);
      if (!writable.length) continue; // already filled (by us or by hand) → leave it
      writable.forEach((t) => fillText(t, valueFor(t, spec, claim)));
      filled.push(spec.label);
    }

    const selects = visibleSelects();
    const selectLabels = new Map(selects.map((sel) => [sel, labelsFor(sel, all)]));
    const selectSections = new Map(selects.map((sel) => [sel, resolveSection(sel, all)]));
    const usedSelects = new Set();
    let stateHandled = false;
    for (const spec of SELECT_SPECS) {
      if (spec.key === "recipient_state" && !claim.recipient_state) continue;
      const target = selects.find((sel) => !usedSelects.has(sel) && matchesSpec(spec, sel, selectLabels, selectSections));
      if (!target) continue; // this step doesn't show that dropdown → not a miss
      usedSelects.add(target);
      if (!isEmptySelect(target)) continue; // already chosen → leave it
      if (fillSelect(target, spec.option(claim))) filled.push(spec.label);
      else missed.push(spec.label);
      if (spec.key === "recipient_state") stateHandled = true;
    }

    // The State dropdown shares a row with City and ZIP, but its section heading
    // can sit too far up the DOM to resolve. Fall back to position: the first
    // empty, state-labelled dropdown AFTER the recipient's street/city box can
    // only belong to the recipient — the Payment Address block precedes it.
    if (!stateHandled && claim.recipient_state) {
      const anchor = anchors.recipient_city || anchors.recipient_address1;
      const anchorIdx = anchor ? all.indexOf(anchor) : -1;
      const spec = SELECT_SPECS.find((sp) => sp.key === "recipient_state");
      const target =
        anchorIdx >= 0 &&
        selects.find(
          (sel) =>
            !usedSelects.has(sel) &&
            all.indexOf(sel) > anchorIdx &&
            isEmptySelect(sel) &&
            (selectLabels.get(sel) || []).some((l) => /state/i.test(l))
        );
      if (target) {
        if (fillSelect(target, spec.option(claim))) filled.push(spec.label);
        else missed.push(spec.label);
      }
    }

    // Radios only exist on some steps/forms — never report a miss on a page that
    // simply has no radios.
    if (document.querySelector('input[type="radio"]')) {
      for (const spec of RADIO_SPECS) {
        if (!claim[spec.key]) continue;
        if (fillRadio(all, spec.want(claim), spec.avoid && spec.avoid(claim))) filled.push(spec.label);
      }
    }
    return { inputCount: inputs.length + selects.length, filled, missed };
  }

  // USPS Step 1 gates the whole rest of the wizard behind its own "Search"
  // button — Steps 2-8 don't exist in the DOM until the package is looked up. So
  // once Step 1's two fields hold values we press Search ONCE, and the next
  // observer pass fills the steps it unfolds. Search is a read, not a claim
  // submission; the form's own Submit is still never touched.
  let searchClicked = false;

  // usps.com's global header has its own button labelled "Search", so a
  // document-wide text match hits the site search and pops "Please enter a word
  // or phrase to search for." Scope instead: climb from the tracking box to the
  // smallest ancestor that also holds the shipping-date box — the Step 1 block —
  // and only accept a Search button inside it, never one in a header or nav.
  const CHROME_SELECTOR = 'header, nav, [role="banner"], [role="navigation"], [role="search"]';

  function findSearchButton(fields) {
    let scope = fields.tracking.parentElement;
    while (scope && !scope.contains(fields.shipDate)) scope = scope.parentElement;
    // The button is usually a sibling of the field row, so allow a few hops out.
    for (let node = scope, hops = 0; node && hops < 4; node = node.parentElement, hops++) {
      const button = Array.from(node.querySelectorAll('button, input[type="submit"], input[type="button"]')).find(
        (b) =>
          !b.disabled &&
          b.offsetParent !== null &&
          !b.closest(CHROME_SELECTOR) &&
          /^search$/i.test(clean(b.value || b.innerText || b.textContent))
      );
      if (button) return button;
    }
    return null;
  }

  // Both Step 1 fields, on screen and non-empty — whether we filled them or the
  // user did. Requiring the shipping date is also what keeps this off the PIP
  // form, which asks for a tracking number and nothing else.
  function step1Fields(all) {
    const inputs = visibleInputs().filter((i) => !i.closest(CHROME_SELECTOR));
    const labels = new Map(inputs.map((i) => [i, labelsFor(i, all)]));
    const find = (key) => {
      const spec = TEXT_SPECS.find((s) => s.key === key && !s.section);
      const field = inputs.find((i) => labelMatches(spec, labels.get(i)));
      return field && clean(field.value) ? field : null;
    };
    const tracking = find("tracking_number");
    const shipDate = find("ship_date_us");
    return tracking && shipDate ? { tracking, shipDate } : null;
  }

  // A search already ran (its steps are on the page) → nothing to click.
  function searchAlreadyRan(all) {
    return visibleSelects().some((sel) =>
      labelsFor(sel, all).some((l) => /mail\s*service|reason\s*for\s*claim/i.test(l))
    );
  }

  function maybeClickSearch() {
    if (searchClicked) return false;
    const all = Array.from(document.querySelectorAll("*"));
    if (searchAlreadyRan(all)) return false;
    const fields = step1Fields(all);
    if (!fields) return false;
    const button = findSearchButton(fields);
    if (!button) return false;
    searchClicked = true;
    button.click();
    return true;
  }

  // Set by init() so the panel's "Fill again" button feeds the same running total.
  let onRefill = (claim) => buildPanel(claim, runFill(claim), null);

  // --- panel ------------------------------------------------------------------
  function buildPanel(claim, result, note) {
    const old = document.getElementById(PANEL_ID);
    if (old) old.remove();

    const panel = el(
      "div",
      "position:fixed;bottom:16px;right:16px;z-index:2147483647;width:320px;max-height:70vh;overflow:auto;" +
        "background:#0f172a;color:#e2e8f0;border:1px solid #334155;border-radius:12px;padding:14px;" +
        "font:13px/1.4 system-ui,sans-serif;box-shadow:0 10px 30px rgba(0,0,0,.4)"
    );
    // Tag the panel so the getElementById() above actually replaces the previous
    // one — without this, each attempt() stacks a fresh overlapping panel.
    panel.id = PANEL_ID;

    const header = el("div", "display:flex;align-items:center;gap:8px;margin-bottom:8px;font-weight:600");
    header.appendChild(el("span", "", "🃏 Claim autofill"));
    const close = el("span", "margin-left:auto;cursor:pointer;color:#94a3b8", "✕");
    close.onclick = () => panel.remove();
    header.appendChild(close);
    panel.appendChild(header);

    if (note) {
      panel.appendChild(el("div", "color:#fbbf24;margin-bottom:8px", note));
    }

    if (claim) {
      panel.appendChild(
        el("div", "color:#94a3b8;margin-bottom:8px", `${claim.path_label} · order ${claim.order_id}`)
      );
      if (result) {
        if (result.inputCount === 0) {
          panel.appendChild(
            el(
              "div",
              "color:#fbbf24;margin-bottom:8px",
              "No claim form on this page yet. Open the actual claim form (PIP portal for eBay Standard Envelope, or Create claim for ShipCover) — the values are below to paste."
            )
          );
        } else {
          if (result.filled.length) {
            panel.appendChild(el("div", "color:#34d399;margin-bottom:2px", `✓ Filled: ${result.filled.join(", ")}`));
          }
          if (result.missed.length) {
            panel.appendChild(
              el("div", "color:#f87171;margin-bottom:8px", `✗ Couldn't match: ${result.missed.join(", ")} — paste from below`)
            );
          }
        }
      }

      // Raw values (so any unmatched field can be copied by hand).
      const rows = [
        ["Mail service", "Insured Mail (Priority / Ground Advantage)"],
        ["Reason", claim.reason === "damage" ? "Damaged Contents" : "Lost"],
        ["Tracking #", claim.tracking_number],
        ["Shipping date", claim.ship_date_us],
        ["Recipient", [claim.recipient_first, claim.recipient_last].filter(Boolean).join(" ")],
        ["Address", claim.recipient_address1],
        ["City/State/ZIP", [claim.recipient_city, claim.recipient_state, claim.recipient_zip].filter(Boolean).join(", ")],
        ["Phone", claim.recipient_phone],
        ["Item", claim.item_name || claim.item_title],
        ["Purchase date", claim.purchase_date_us],
        ["Claim amount", claim.amount],
        ["Nickname", claim.claim_nickname],
        ["Order #", claim.order_id],
        ["eBay ID", claim.ebay_username],
        ["Your name", claim.your_name],
        ["PayPal email", claim.paypal_email],
      ];
      const table = el("div", "border-top:1px solid #334155;padding-top:8px;margin-bottom:8px");
      for (const [k, v] of rows) {
        if (!v) continue;
        const row = el("div", "display:flex;gap:8px;margin-bottom:3px");
        row.appendChild(el("span", "color:#94a3b8;min-width:88px", k));
        const val = el("span", "color:#e2e8f0;word-break:break-all;flex:1", String(v));
        row.appendChild(val);
        table.appendChild(row);
      }
      panel.appendChild(table);

      const refill = el(
        "button",
        "background:#6366f1;color:#fff;border:0;border-radius:8px;padding:6px 12px;cursor:pointer;font:600 13px system-ui",
        "Fill again"
      );
      refill.onclick = () => onRefill(claim);
      panel.appendChild(refill);
      panel.appendChild(
        el("div", "color:#64748b;margin-top:8px;font-size:11px", "Review every field, then click the form's own Submit.")
      );
    }

    document.body.appendChild(panel);
    return panel;
  }

  // --- init -------------------------------------------------------------------
  // These forms are JS apps that render AFTER document_idle, so a one-shot fill
  // finds nothing. Worse, USPS's wizard unfolds over MINUTES: Step 1 renders
  // first, and Steps 2-8 only appear once the user clicks Search. So we keep
  // watching for the life of the page rather than stopping at the first clean
  // fill — every writer only touches empty fields, so re-running is harmless.
  async function init() {
    if (!document.body) {
      document.addEventListener("DOMContentLoaded", init, { once: true });
      return;
    }
    const resp = await fetchArmedClaim();
    const claim = resp.ok ? resp.claim : null;
    const filledSoFar = new Set();
    let panelDrawn = false;
    let hintShown = false;

    const attempt = () => {
      // Nothing renders until the real claim form is actually on the page. This is
      // what keeps the panel off the ordinary shipping-labels page even while a
      // claim is armed — it only shows once the PIP / ShipCover form is open.
      if (!detectClaimForm()) return false;

      if (!claim) {
        // On the claim form, but nothing to fill (not armed / app unreachable).
        // Surface a single quiet hint so the user knows why nothing autofilled.
        if (!hintShown) {
          hintShown = true;
          buildPanel(
            null,
            null,
            resp.reason === "not-armed"
              ? "Claim form detected — in the app, click Autofill on this claim to load its values."
              : resp.error || "Claim form detected, but the local app is unreachable."
          );
        }
        return true; // nothing more we can do
      }

      const result = runFill(claim);
      // Step 1 is complete → look the package up, so the later steps render and
      // the next pass has something to fill.
      if (maybeClickSearch()) result.filled.push("Searched package");
      // The panel reports the RUNNING TOTAL across passes, not just this one.
      // Each pass only sees the fields currently on screen, so showing one pass
      // would erase Step 1's report the moment Step 6 appeared.
      const before = filledSoFar.size;
      result.filled.forEach((label) => filledSoFar.add(label));
      const stillMissed = result.missed.filter((m) => !filledSoFar.has(m));
      if (filledSoFar.size > before || !panelDrawn) {
        panelDrawn = true;
        buildPanel(claim, { ...result, filled: [...filledSoFar], missed: stillMissed }, null);
      }
      return false; // never "done" — later steps may still appear
    };

    onRefill = () => attempt();

    attempt(); // immediate — no-ops silently if we're not on a claim form

    // Debounced, because a step rendering fires hundreds of mutations at once.
    let pending = null;
    const schedule = () => {
      if (pending) return;
      pending = setTimeout(() => {
        pending = null;
        attempt();
      }, 300);
    };
    new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });
    // Fallback ticker for renders that mutate nothing we observe.
    setInterval(attempt, 2000);
  }

  init();
})();
