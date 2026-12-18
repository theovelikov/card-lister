import { finishFromTcgCondition, formatPickListLabel } from "@/lib/listingUtils";
import { compareNatural } from "@/lib/sort";
import type { PullSheetImportResult } from "@/types";

type Row = {
  boxKey: string;
  boxDisplay: string;
  pos: string;
  posNum: number;
  slot: string;
  slotNum: number;
  label: string;
  condition: string;
};

function parseLoc(raw: string) {
  const parts = raw.split(/\s*-\s*/);
  if (parts.length >= 3) {
    const boxDisplay = parts[0].trim();
    const boxKey = boxDisplay.toLowerCase().replace(/\s+/g, "");
    const pos = parts[1].trim();
    const posNum = parseInt(pos, 10);
    const slot = parts.slice(2).join("-").trim();
    const slotNum = parseInt(slot, 10);
    return {
      boxKey,
      boxDisplay,
      pos,
      posNum: isNaN(posNum) ? Infinity : posNum,
      slot,
      slotNum: isNaN(slotNum) ? Infinity : slotNum,
    };
  }
  if (parts.length === 2) {
    const boxDisplay = parts[0].trim();
    const boxKey = boxDisplay.toLowerCase().replace(/\s+/g, "");
    const pos = parts[1].trim();
    const posNum = parseInt(pos, 10);
    return {
      boxKey,
      boxDisplay,
      pos,
      posNum: isNaN(posNum) ? Infinity : posNum,
      slot: "",
      slotNum: 0,
    };
  }
  const boxKey = raw.toLowerCase().replace(/\s+/g, "");
  return { boxKey, boxDisplay: raw, pos: "", posNum: 0, slot: "", slotNum: 0 };
}

type Short = {
  label: string;
  ordered: number;
  available: number;
};

export function buildTcgPullSheetHtml(result: PullSheetImportResult): string {
  const rows: Row[] = [];
  const short: Short[] = [];

  for (const item of result.items) {
    const label = formatPickListLabel({
      name: item.product_name,
      finish: finishFromTcgCondition(item.condition),
      number: item.card_number,
      set: item.set_name,
      condition: item.condition,
    });
    const available = item.storage_locations.length;
    if (item.quantity > available) {
      short.push({ label, ordered: item.quantity, available });
    }

    const locs = item.storage_locations.length > 0 ? item.storage_locations : [""];
    for (const loc of locs) {
      if (!loc) {
        rows.push({
          boxKey: "",
          boxDisplay: "",
          pos: "",
          posNum: 0,
          slot: "",
          slotNum: 0,
          label,
          condition: item.condition,
        });
      } else {
        const p = parseLoc(loc);
        rows.push({ ...p, label, condition: item.condition });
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
    items.sort(
      (a, b) =>
        a.posNum - b.posNum || compareNatural(a.pos, b.pos) || a.slotNum - b.slotNum || compareNatural(a.slot, b.slot)
    );
  }

  const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  const totalMissing = short.reduce((s, x) => s + (x.ordered - x.available), 0);
  let shortageBody = "";
  if (short.length > 0) {
    const lines = short
      .map((s) => {
        const missing = s.ordered - s.available;
        const have = s.available === 0 ? "none in inventory" : `only ${s.available} in inventory`;
        return `<tr><td>${esc(s.label)} — order needs ${s.ordered}, ${have} <span class="miss">(short ${missing})</span></td></tr>`;
      })
      .join("");
    const lineLabel = `${short.length} line${short.length === 1 ? "" : "s"} short`;
    const copyLabel = `${totalMissing} cop${totalMissing === 1 ? "y" : "ies"} missing`;
    shortageBody = `<div class="group shortage"><div class="gh">⚠️ Inventory Shortage <span class="c">${lineLabel}, ${copyLabel}</span></div><table>${lines}</table></div>`;
  }

  let body = "";
  for (const key of boxOrder) {
    const items = boxGroups.get(key) ?? [];
    const isNoLoc = !key;
    const label = isNoLoc ? "No Location" : esc(boxDisplayNames.get(key) ?? key);
    const icon = isNoLoc ? "⚠️" : "📦";
    const cls = isNoLoc ? "group no-loc" : "group";
    body += `<div class="${cls}"><div class="gh">${icon} ${label} <span class="c">(Total Card Count: ${items.length})</span></div><table>`;

    const posGroups = new Map<string, Row[]>();
    const posOrder: string[] = [];
    for (const item of items) {
      if (!posGroups.has(item.pos)) {
        posOrder.push(item.pos);
        posGroups.set(item.pos, []);
      }
      posGroups.get(item.pos)?.push(item);
    }
    posOrder.sort((a, b) => {
      const aNum = parseInt(a, 10);
      const bNum = parseInt(b, 10);
      if (!isNaN(aNum) && !isNaN(bNum)) return aNum - bNum;
      return compareNatural(a, b);
    });

    for (const pos of posOrder) {
      const posItems = posGroups.get(pos) ?? [];
      body += `<tr class="sgh"><td colspan="2">${pos ? esc(pos) : "—"} <span class="c">(Total Section Count: ${posItems.length})</span></td></tr>`;
      for (const item of posItems) {
        const isHolo = /holo/i.test(item.condition);
        const trCls = isHolo ? ' class="holo"' : "";
        body += `<tr${trCls}><td class="chk">☐</td><td><span class="pos mono">${esc(item.slot || item.pos)}</span> ${esc(item.label)}</td></tr>`;
      }
    }

    body += `</table></div>`;
  }

  const now = new Date().toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  const totalCards = result.items.reduce((s, i) => s + i.quantity, 0);
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>TCGPlayer Pull Sheet</title><style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-size:13px;color:#1a1a1a;padding:20px;background:#fff}
h1{font-size:16px;font-weight:700;margin-bottom:2px}
.meta{font-size:11px;color:#888;margin-bottom:16px}
.group{margin-bottom:14px}
.gh{font-size:13px;font-weight:700;padding:5px 10px;background:#f0f0f0;border:1px solid #ddd;border-bottom:none;border-radius:4px 4px 0 0;display:flex;align-items:center;gap:6px}
.gh .c{font-size:10px;font-weight:400;color:#999;margin-left:auto}
.no-loc .gh{background:#fff3cd;border-color:#e0c36a}
.shortage .gh{background:#fbe3e3;border-color:#e0a0a0;color:#8a1f1f}
.shortage td{font-size:12px}
.miss{color:#c0392b;font-weight:700}
.meta-short{color:#c0392b;font-weight:700}
table{width:100%;border-collapse:collapse;border:1px solid #ddd}
th{text-align:left;font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.3px;color:#777;padding:3px 8px;border-bottom:1px solid #ddd;background:#fafafa}
td{padding:4px 8px;border-bottom:1px solid #eee;font-size:12px}
.chk{width:22px;text-align:center;font-size:14px}
.pos{width:60px;color:#555}
.mono{font-family:"SF Mono",Consolas,monospace;font-size:11px}
.num{color:#999;font-size:11px}
.set{color:#666;font-size:11px}
.sgh td{padding:5px 10px;font-size:12px;background:#f8f8f8;border-bottom:1px solid #ddd}
.sgh .c{font-size:10px;font-weight:400;color:#999;float:right}
.sgh.holo td{font-weight:700}
.holo td{font-weight:700}
tr:last-child td{border-bottom:none}
@media print{
@page{margin:.4in}
body{padding:0;font-size:11px}
h1{font-size:14px}
.group{margin-bottom:10px}
tr{break-inside:avoid}
.gh{break-after:avoid}
.gh{background:#f0f0f0!important;-webkit-print-color-adjust:exact;print-color-adjust:exact;font-size:11px;padding:3px 8px}
.no-loc .gh{background:#fff3cd!important}
.shortage .gh{background:#fbe3e3!important;-webkit-print-color-adjust:exact;print-color-adjust:exact}
th{background:#fafafa!important;-webkit-print-color-adjust:exact;print-color-adjust:exact;padding:2px 6px;font-size:8px}
td{padding:2px 6px;font-size:10px}
}
</style></head><body>
<h1>TCGPlayer Pull Sheet</h1>
<div class="meta">${esc(now)} &middot; ${result.orders_processed} orders &middot; ${totalCards} cards &middot; ${result.total_matched} matched &middot; ${result.total_unmatched} unmatched${totalMissing > 0 ? ` &middot; <span class="meta-short">${totalMissing} short</span>` : ""}</div>
${rows.length === 0 ? '<p style="color:#888;text-align:center;padding:32px 0">No items to pull.</p>' : shortageBody + body}
</body></html>`;
}
