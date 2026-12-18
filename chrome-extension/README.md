# Pokemon Card Lister — TCGplayer Inventory Loader (Chrome extension)

A small Manifest V3 Chrome extension that makes updating your **TCGplayer Seller
Portal** inventory from the CSV exported by Pokemon Card Lister fast and
low-friction.

It injects a clearly-labeled panel onto the Seller Portal's pricing page. One
click drives the portal's own **Import Prices** dialog end to end: opens it via
**Import To Staged**, attaches the CSV, clicks **Continue**, waits for the
portal's validation, clicks **Continue** again, and opens **View Staged
Inventory**. **That's where it stops.**

## Human-in-the-loop (ToS-safe)

The extension only walks the portal's own import dialog — the same visible
buttons you'd click by hand, driven by their on-screen labels, with a timeout at
every step. If anything looks unexpected it stops and tells you where it got
stuck instead of guessing. If the portal reports **validation errors, it stops
immediately** and surfaces the count.

It **never** clicks **Save** or **Move To Live**. You review the staged rows and
commit the change yourself. This keeps a human in the loop, matching the same
human-in-the-loop posture we use for eBay agent work.

It also reads **no cookies** and uses **no private/internal endpoints** — it
relies entirely on your existing logged-in browser session and the portal's own
upload UI.

## What it does, step by step

1. You export `tcgplayer_pokemon_inventory.csv` from the Pokemon Card Lister app
   (the app's `POST /api/export/tcgplayer/csv`).
2. You open the Seller Portal **Pricing** page.
3. You click **Load inventory CSV** in the injected panel (bottom-right).
4. The extension gets the CSV (see "How the CSV gets in" below), opens the
   Import Prices dialog, attaches the file, and clicks through validation.
5. On success it opens **View Staged Inventory**; on validation errors it stops
   and shows the error count.
6. **You** review the staged rows, then click the portal's **Save** /
   **Move To Live**.

## How the CSV gets into the portal

There are two paths; the primary is always available, the second is a
convenience:

1. **File picker (primary, always works).** Clicking **Choose a file instead**
   (or **Load inventory CSV** when the local app isn't running) opens a native
   file picker. You select the exported CSV; the extension injects that exact
   `File` into the portal input. No backend required.

2. **Localhost bridge (optional convenience).** Clicking **Load inventory CSV**
   first asks the background service worker to fetch the most recent export from
   your locally running app at `GET http://127.0.0.1:8000/api/export/tcgplayer/csv/latest`.
   If it's reachable and has a CSV, that CSV is loaded automatically — no file
   picker needed. If it's unreachable, the extension falls back to the file
   picker. The fetch runs in the background service worker (which has the
   `127.0.0.1` host permission), so it isn't blocked by page CORS, and it never
   reads cookies or credentials.

The localhost endpoint returns whatever you last exported from the app's
TCGplayer export. If you've never exported, it returns 404 and the extension
just uses the file picker.

## Removal CSVs (section dumps / bulk remove)

When the app generates a removal CSV (dumping a churn section, bulk-removing
inventory, or moving cards to eBay), it queues the CSV at
`GET http://127.0.0.1:8000/api/tcgplayer/removal-csv/latest`. The on-page panel
checks this bridge when it loads: if a removal CSV is queued, a **Load removal
CSV (N SKUs)** button appears and the status line shows what was removed and
when. One click runs the Import Prices dialog through validation and opens the
staged view — same human-in-the-loop posture, you still review and commit. The
app's post-dump banner also has an **Open TCGplayer Import** link that takes
you straight to the pricing page.

### Submission handshake

After a removal reaches staged, the extension keeps watching (surviving the
staged-view navigation) for the portal's own "successfully submitted"
confirmation that appears once **you** click Move To Live. When it sees it, it
notifies the local app (`POST /api/tcgplayer/removal-csv/{id}/submitted`), the
removal is marked submitted in the app's DB, and the panel stops offering that
CSV. It still never clicks Move To Live itself — it only observes the result.
The watch expires after 2 hours so an abandoned removal is never confirmed by a
later, unrelated import.

## Load it unpacked in Chrome

1. Go to `chrome://extensions`.
2. Toggle **Developer mode** (top right).
3. Click **Load unpacked**.
4. Select this `chrome-extension/` directory.
5. Pin the extension if you like. Click its toolbar icon for quick instructions
   and a live status of the localhost bridge.

## Permissions (and why)

- `host_permissions: https://store.tcgplayer.com/*`, `https://seller.tcgplayer.com/*`
  — the Seller Portal lives on these hosts. The legacy pricing import UI is
  served under `store.tcgplayer.com/admin/...`; the newer Seller Portal is on
  `seller.tcgplayer.com`. Both are included and the content script detects the
  upload control by DOM, so it works wherever TCGplayer serves the Import page.
- `host_permissions: http://127.0.0.1:8000/*` — only for the optional localhost
  bridge above. Remove this line from `manifest.json` if you only ever want the
  file picker.
- `permissions: activeTab` — lets the popup talk to the page. No `tabs`,
  `cookies`, `downloads`, or `<all_urls>`.

## Robustness

- If it can't find the portal's file-upload control, it tells you to open the
  **Pricing → Import** page (and warns the layout may have changed) instead of
  silently failing.
- If you appear signed out, it asks you to log in and retry.
- It surfaces the portal's own validation message (row count / error) when it
  can read it, clearly labeled `Portal: …`.
- It never retry-spams: one action per click.

## One-button fulfillment downloads

The fulfillment flow asks TCGPlayer for two files in quick succession: the pull-sheet
CSV and the #10 packing-slip PDF. Chrome can treat the PDF as a second automatic
download and show a **Multiple automatic downloads** permission prompt for
`sellerportal.tcgplayer.com`. Choose **Allow** for that site if you want both files
saved in Downloads; Chrome normally remembers the site permission.

## eBay bulk labels

The Orders view opens eBay Bulk Shipping with a `#pcl=1` fragment marker. On those links,
the extension drives eBay's visible controls through this review-safe sequence:

1. Combine orders per buyer.
2. Select all.
3. Open Edit labels.
4. Set Standard Envelope and 1 oz.
5. Apply the options to all selected labels.

It stops before review/purchase. When the user purchases or downloads the labels,
the MAIN-world capture hook tees the resulting PDF to the local app, which sends
it to the configured FlashLabel/CUPS label printer. The normal eBay label flow is
not blocked or replaced.

Printing does not depend on the second download being saved. The MAIN-world capture
hook tees the packing-slip PDF before Chrome handles the download and sends a copy to
the local app for immediate printing to the system default document printer.

## SKU catalog refresh ("Export & merge SKUs")

The local app's Seller Portal export needs a SKU catalog
(`backend/app/db/tcgplayer_skus.csv`) that goes stale whenever a new set
releases. The panel's **Export & merge SKUs** button fixes that in one click:

1. It arms a capture hook (`src/export-capture.js`, MAIN world) that wraps
   `URL.createObjectURL` / `fetch` / XHR — armed for 60 seconds, inert
   otherwise.
2. It clicks the portal's own **Export Filtered CSV** button (filter to the
   new set first — smaller export, faster merge).
3. The hook tees the CSV on its way to becoming a download (the download
   itself still happens normally) and pushes it to the local app
   (`POST /api/tcgplayer/sku-catalog/merge`), which merges new/changed SKUs
   into the catalog — English and Japanese rows are routed automatically by
   the export's `Product Line` column.
4. If the capture misses (portal used a plain navigation download), the panel
   falls back to a file picker: pick the CSV that just landed in Downloads.

Same posture as everything else here: no cookies read, no private endpoints,
the portal's own export button does the exporting.

## Files

- `manifest.json` — MV3 manifest, tightly scoped.
- `src/content.js` — injects the panel, picks/fetches the CSV, sets the file
  input via `DataTransfer`, mirrors portal validation.
- `src/export-capture.js` — MAIN-world capture hook for the SKU export
  (armed-only, never blocks or alters page requests).
- `src/content.css` — panel styling (namespaced `.pcl-`).
- `src/background.js` — service worker; localhost-bridge fetch (CORS-free).
- `popup.html` / `popup.css` / `popup.js` — toolbar popup with instructions and
  live bridge status.
- `icons/` — placeholder icons (16/48/128).

## Notes / future enhancements

- If TCGplayer changes the Import page DOM, update `findFileInput()` in
  `src/content.js`.
- The mirrored validation text is best-effort heuristic; treat the portal's own
  on-page result as the source of truth.
