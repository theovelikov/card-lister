#!/usr/bin/env python
"""Playwright claim assistant for eBay Standard Envelope (PIP) lost-package claims.

Automates everything up to the Submit click on the PIP claim form
(pip-claim.com), including the two required screenshots that the browser
extension cannot produce:

  1. `login`  — one-time: opens a real Chrome with a PERSISTENT profile so you can
                 log into eBay by hand (handles any 2FA/captcha). Cookies persist.
  2. `run ORDER_ID` — captures the eBay order-details screenshot + the buyer's
                 dispute screenshot, opens the PIP form, fills every text field,
                 selects "Loss", and attaches both screenshots. Then it PAUSES with
                 the browser open so you review and click "File the Claim".

Why a separate browser profile: the order + dispute pages are auth-gated, so the
capture step needs a logged-in eBay web session. We keep that in a dedicated
Playwright profile instead of touching your normal Chrome.

Prereqs: the local backend running on 127.0.0.1:8000, and Playwright's Chrome
(`playwright install chrome`). Run from the backend dir with its venv active.

    python scripts/claim_assistant.py login
    python scripts/claim_assistant.py run 12-00000-00003

The dispute-page capture is best-effort — eBay doesn't expose a clean per-order
dispute URL. Use `--discover` on a real claim to dump candidate pages so the
selector can be pinned down; until then, attach the dispute shot by hand.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

# Reuse the canonical URLs so this never drifts from the app.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.services.shipcover_claims import PIP_CLAIM_URL, order_url

BACKEND = "http://127.0.0.1:8000"
PROFILE_DIR = Path(__file__).resolve().parent.parent / "data" / "claim_browser_profile"
SHOT_DIR = Path(__file__).resolve().parent.parent / "data" / "claim_shots"

# Candidate pages where a buyer's Item-Not-Received request/dispute may live.
DISPUTE_CANDIDATES = [
    "https://www.ebay.com/sh/ord?filter=status:ALL_ORDERS&q={order_id}",
    "https://resolutioncenter.ebay.com/",
]

# --- form fill (validated against the live PIP form) ------------------------
FILL_JS = r"""
(claim) => {
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const REQ = /^[\s(*]*required( field)?[\s).:]*$/i;
  const all = [...document.querySelectorAll('*')];
  const label = (input, longOK) => {
    const idx = all.indexOf(input);
    for (let j = idx - 1; j >= 0 && j > idx - 60; j--) {
      const el = all[j];
      if (/^(input|select|textarea|button)$/i.test(el.tagName)) continue;
      const t = clean(el.innerText || el.textContent);
      if (!t || t.length > 260) continue;
      if (t.length > 70 && !(longOK && /upload/i.test(t))) continue;
      if (REQ.test(t)) continue;
      return t;
    }
    return '';
  };
  const following = (el) => { let n = el.nextSibling; while (n) {
    const t = n.nodeType===3?clean(n.textContent):clean(n.innerText||n.textContent); if (t) return t; n = n.nextSibling; } return ''; };
  const setNative = (i, v) => { const d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(i), 'value');
    if (d && d.set) d.set.call(i, v); else i.value = v; };
  const fill = (i, v) => { i.focus(); setNative(i, v);
    i.dispatchEvent(new Event('input',{bubbles:true})); i.dispatchEvent(new Event('change',{bubbles:true})); i.blur(); };

  const SPECS = [
    { key:'ebay_username', matchers:[/ebay\s*id/i] },
    { key:'your_name', matchers:[/your\s*name/i] },
    { key:'paypal_email', matchers:[/paypal.*e-?mail/i], all:true },
    { key:'tracking_number', matchers:[/tracking/i] },
    { key:'recipient_first', matchers:[/recipient.*first/i, /ship\s*to.*first/i, /buyer.*first/i, /consignee.*first/i] },
    { key:'recipient_last', matchers:[/recipient.*last/i, /ship\s*to.*last/i, /buyer.*last/i, /consignee.*last/i] },
  ];
  const inputs = [...document.querySelectorAll('input[type="text"],input[type="email"],input[type="tel"],input:not([type]),textarea')]
    .filter(i => !i.disabled && i.offsetParent !== null);
  const labels = new Map(inputs.map(i => [i, label(i, false)]));
  const used = new Set(); const filled = []; const missed = [];
  for (const s of SPECS) { const v = claim[s.key]; if (!v) continue;
    const m = inputs.filter(i => !used.has(i) && s.matchers.some(rx => rx.test(labels.get(i))));
    if (m.length) { (s.all?m:[m[0]]).forEach(t => { used.add(t); fill(t, v); }); filled.push(s.key); }
    else missed.push(s.key); }
  let lossOK = false;
  for (const r of document.querySelectorAll('input[type="radio"]')) {
    const ft = following(r).toLowerCase();
    if (/\bloss\b/.test(ft) && !/\bdamage\b/.test(ft)) { r.click(); lossOK = true; break; } }
  // return file-input labels so Python can attach the right screenshot to each
  const fileInputs = [...document.querySelectorAll('input[type=file]')].map((f, i) => ({ i, label: label(f, true) }));
  return { filled, missed, lossOK, fileInputs };
}
"""


def _payload(order_id: str) -> dict:
    """Arm the claim in the backend and fetch its normalized autofill field map."""
    with httpx.Client(base_url=BACKEND, timeout=10) as c:
        r = c.post(f"/api/inventory/claims/shipcover/{order_id}/arm-autofill")
        r.raise_for_status()
        data = c.get("/api/inventory/claims/autofill/active").json()
    if not data.get("armed"):
        raise SystemExit(f"Backend has no autofill data for {order_id}.")
    return data


def _context(p, headless: bool):
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    # channel='chrome' uses the real installed Chrome → far less bot-flagging than
    # bundled chromium, which matters for the logged-in eBay pages.
    return p.chromium.launch_persistent_context(
        str(PROFILE_DIR), channel="chrome", headless=headless, viewport={"width": 1400, "height": 1700}
    )


def cmd_login() -> None:
    with sync_playwright() as p:
        ctx = _context(p, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.ebay.com/signin/")
        print("Log into eBay in the opened window (finish any 2FA). Then press Enter here…")
        input()
        ctx.close()
    print(f"Session saved to {PROFILE_DIR}")


def _screenshot(page, url: str, out: Path) -> Path:
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(3500)
    page.screenshot(path=str(out), full_page=True)
    return out


def cmd_run(order_id: str, discover: bool) -> None:
    payload = _payload(order_id)
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    order_png = SHOT_DIR / f"{order_id}_order.png"
    dispute_png = SHOT_DIR / f"{order_id}_dispute.png"

    with sync_playwright() as p:
        ctx = _context(p, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        # 1) order-details screenshot (URL is known + stable)
        _screenshot(page, order_url(order_id), order_png)
        print(f"Captured order details → {order_png}")

        # 2) dispute screenshot (best-effort; refine with --discover)
        got_dispute = False
        for tmpl in DISPUTE_CANDIDATES:
            try:
                _screenshot(page, tmpl.format(order_id=order_id), dispute_png)
                if discover:
                    print(f"[discover] {tmpl.format(order_id=order_id)} → {page.url}")
                got_dispute = True
                break
            except Exception as e:
                print(f"dispute candidate failed: {e}")
        if got_dispute:
            print(f"Captured (best-effort) dispute → {dispute_png} — verify it's the right page")

        # 3) PIP form: fill text + Loss, then attach the screenshots
        page.goto(PIP_CLAIM_URL, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_selector("input", timeout=20000)
        for sel in ("#onetrust-accept-btn-handler", "button:has-text('Accept All')"):
            try:
                page.click(sel, timeout=2000)
                break
            except Exception:
                continue
        page.wait_for_timeout(1000)

        result = page.evaluate(FILL_JS, payload)
        print(f"Filled: {result['filled']}  Missed: {result['missed']}  Loss: {result['lossOK']}")

        file_inputs = page.query_selector_all("input[type=file]")
        for meta, handle in zip(result["fileInputs"], file_inputs, strict=False):
            lbl = (meta.get("label") or "").lower()
            if "order details" in lbl and order_png.exists():
                handle.set_input_files(str(order_png))
                print("Attached order-details screenshot")
            elif ("not received" in lbl or "dispute" in lbl) and got_dispute and dispute_png.exists():
                handle.set_input_files(str(dispute_png))
                print("Attached dispute screenshot")

        print("\nReview every field + the attachments, then click 'File the Claim' yourself.")
        print("Press Enter here to close the browser when done…")
        input()
        ctx.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="eBay PIP lost-package claim assistant")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login", help="one-time eBay login into the persistent profile")
    run = sub.add_parser("run", help="capture screenshots + fill the PIP form for an order")
    run.add_argument("order_id")
    run.add_argument("--discover", action="store_true", help="print the dispute-page URLs it lands on")
    args = ap.parse_args()

    if args.cmd == "login":
        cmd_login()
    elif args.cmd == "run":
        cmd_run(args.order_id, args.discover)


if __name__ == "__main__":
    main()
