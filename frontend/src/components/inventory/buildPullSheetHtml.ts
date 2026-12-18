import { formatPickListLabel } from "@/lib/listingUtils";
import { compareNatural } from "@/lib/sort";
import type { Order } from "@/types";

/** Pull sheet for exactly the orders given: the awaiting queue, or shipped orders being re-pulled. */
export function buildPullSheetHtml(pending: Order[]): string {
  function parseLoc(raw: string) {
    const m = raw.match(/^(.+?)\s*-\s*(.+)$/);
    if (m) {
      const boxDisplay = m[1].trim();
      const boxKey = boxDisplay.toLowerCase().replace(/\s+/g, "");
      const pos = m[2].trim();
      const posNum = parseInt(pos, 10);
      return { boxKey, boxDisplay, pos, posNum: isNaN(posNum) ? Infinity : posNum };
    }
    const boxKey = raw.toLowerCase().replace(/\s+/g, "");
    return { boxKey, boxDisplay: raw, pos: "", posNum: 0 };
  }

  type Row = {
    boxKey: string;
    boxDisplay: string;
    pos: string;
    posNum: number;
    title: string;
    qty: number;
    img: string;
  };
  const rows: Row[] = [];
  for (const o of pending) {
    for (const li of o.line_items) {
      const locs = li.storage_locations?.length ? li.storage_locations : [li.storage_location || ""];
      const img = li.image_url || "";
      const label = formatPickListLabel({
        name: li.card_name,
        finish: li.finish,
        number: li.card_number,
        set: li.set_name,
        condition: li.condition,
        fallbackTitle: li.title,
      });
      const placed = locs.filter(Boolean);
      for (const loc of placed) {
        rows.push({ ...parseLoc(loc), title: label, qty: 1, img });
      }
      // One row per card owed, not per location resolved. A qty-3 line that
      // only resolved one slot used to print a single line — you'd pull one
      // card and ship the order short with nothing on the sheet saying so.
      const missing = Math.max(1, li.quantity) - placed.length;
      for (let n = 0; n < missing; n++) {
        rows.push({ boxKey: "", boxDisplay: "", pos: "", posNum: 0, title: label, qty: 1, img });
      }
    }
  }

  const boxOrder: string[] = [];
  const boxDisplayNames = new Map<string, string>();
  const boxGroups = new Map<string, Row[]>();
  for (const r of rows) {
    if (!boxGroups.has(r.boxKey)) {
      boxOrder.push(r.boxKey);
      boxDisplayNames.set(r.boxKey, r.boxDisplay);
      boxGroups.set(r.boxKey, []);
    }
    boxGroups.get(r.boxKey)?.push(r);
  }
  boxOrder.sort((a, b) => {
    if (!a && b) return 1;
    if (a && !b) return -1;
    return a.localeCompare(b);
  });
  for (const items of boxGroups.values()) {
    items.sort((a, b) => compareNatural(a.pos, b.pos) || a.title.localeCompare(b.title));
  }

  const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  let body = "";
  for (const key of boxOrder) {
    const items = boxGroups.get(key) ?? [];
    const isNoLoc = !key;
    const label = isNoLoc ? "No Location" : esc(boxDisplayNames.get(key) ?? key);
    const icon = isNoLoc ? "⚠️" : "📦";
    const cls = isNoLoc ? "group no-loc" : "group";
    body += `<div class="${cls}"><div class="gh">${icon} ${label} <span class="c">(Total Card Count: ${items.length})</span></div><table>`;
    body += `<tr><th class="chk"></th><th class="img"></th><th class="pos">Pos</th><th>Card</th></tr>`;
    for (const item of items) {
      const imgCell = item.img ? `<td class="img"><img src="${esc(item.img)}" alt=""></td>` : `<td class="img"></td>`;
      body += `<tr><td class="chk">☐</td>${imgCell}<td class="pos mono">${esc(item.pos)}</td><td>${esc(item.title)}</td></tr>`;
    }
    body += `</table></div>`;
  }

  const now = new Date().toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Pull Sheet</title><style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-size:13px;color:#1a1a1a;padding:20px;background:#fff}
h1{font-size:16px;font-weight:700;margin-bottom:2px}
.meta{font-size:11px;color:#888;margin-bottom:16px}
.group{margin-bottom:14px}
.gh{font-size:13px;font-weight:700;padding:5px 10px;background:#f0f0f0;border:1px solid #ddd;border-bottom:none;border-radius:4px 4px 0 0;display:flex;align-items:center;gap:6px}
.gh .c{font-size:10px;font-weight:400;color:#999;margin-left:auto}
.no-loc .gh{background:#fff3cd;border-color:#e0c36a}
table{width:100%;border-collapse:collapse;border:1px solid #ddd}
th{text-align:left;font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.3px;color:#777;padding:3px 8px;border-bottom:1px solid #ddd;background:#fafafa}
td{padding:4px 8px;border-bottom:1px solid #eee;font-size:12px}
.chk{width:22px;text-align:center;font-size:14px}
.img{width:36px;padding:2px 4px}
.img img{width:32px;height:auto;border-radius:2px;display:block}
.pos{width:60px;color:#555}
.mono{font-family:"SF Mono",Consolas,monospace;font-size:11px}
.sgh td{padding:5px 10px;font-size:12px;background:#f8f8f8;border-bottom:1px solid #ddd}
.sgh.holo td{font-weight:700}
.sgh-img{width:28px;height:auto;border-radius:2px;vertical-align:middle;margin-right:6px}
tr:last-child td{border-bottom:none}
@media print{
@page{margin:.4in}
body{padding:0;font-size:11px}
h1{font-size:14px}
.group{break-inside:avoid;margin-bottom:10px}
.gh{background:#f0f0f0!important;-webkit-print-color-adjust:exact;print-color-adjust:exact;font-size:11px;padding:3px 8px}
.no-loc .gh{background:#fff3cd!important}
th{background:#fafafa!important;-webkit-print-color-adjust:exact;print-color-adjust:exact;padding:2px 6px;font-size:8px}
td{padding:2px 6px;font-size:10px}
.img{width:28px;padding:1px 3px}
.img img{width:24px}
}
</style></head><body>
<h1>Pull Sheet</h1>
<div class="meta">${esc(now)} &middot; ${pending.length} orders &middot; ${rows.length} cards</div>
${rows.length === 0 ? '<p style="color:#888;text-align:center;padding:32px 0">No orders to pull.</p>' : body}
</body></html>`;
}
