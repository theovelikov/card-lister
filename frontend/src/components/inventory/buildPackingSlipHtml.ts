import { formatPickListLabel } from "@/lib/listingUtils";
import { groupOrdersByBuyer, type OrderGroup } from "@/lib/orderGrouping";
import type { Order } from "@/types";
import { buildPullSheetHtml } from "./buildPullSheetHtml";

const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

interface SlipRow {
  label: string;
  qty: number;
}

function slipRows(orders: Order[]): SlipRow[] {
  const rows: SlipRow[] = [];
  for (const o of orders) {
    for (const li of o.line_items) {
      rows.push({
        label: formatPickListLabel({
          name: li.card_name,
          finish: li.finish,
          number: li.card_number,
          set: li.set_name,
          condition: li.condition,
          fallbackTitle: li.title,
        }),
        qty: li.quantity || 1,
      });
    }
  }
  return rows;
}

function renderSlip(group: OrderGroup): string {
  // Ship-to details are identical across a group (same normalized key); use the first order.
  const head = group.orders[0];
  const orderIds = group.orders.map((o) => o.order_id);
  const total = group.orders.reduce((sum, o) => sum + (o.total || 0), 0);
  const rows = slipRows(group.orders);
  const cardCount = rows.reduce((sum, row) => sum + row.qty, 0);

  const addrLines: string[] = [];
  if (head.ship_to_name) addrLines.push(esc(head.ship_to_name));
  if (head.ship_to_address1) addrLines.push(esc(head.ship_to_address1));
  if (head.ship_to_address2) addrLines.push(esc(head.ship_to_address2));
  const cityLine = [head.ship_to_city, head.ship_to_state].filter(Boolean).join(", ");
  const cityState = [cityLine, head.ship_to_postal_code].filter(Boolean).join(" ");
  if (cityState) addrLines.push(esc(cityState));
  if (head.ship_to_country) addrLines.push(esc(head.ship_to_country));

  const itemsBody = rows.length
    ? rows.map((r) => `<tr><td class="ps-qty">${r.qty}</td><td>${esc(r.label)}</td></tr>`).join("")
    : `<tr><td colspan="2" class="ps-empty">No line items</td></tr>`;

  const combinedTag = group.combinable
    ? `<span class="ps-combined">Combined &middot; ${orderIds.length} orders</span>`
    : "";

  return `<div class="ps-slip">
  <div class="ps-fold" aria-hidden="true"><span>Fold Line</span></div>
  <div class="ps-head">
    <div class="ps-title">Packing Slip</div>
    ${combinedTag}
  </div>
  <div class="ps-meta">
    <div class="ps-shipto">
      <div class="ps-lbl">Ship To</div>
      ${addrLines.map((l) => `<div>${l}</div>`).join("")}
    </div>
    <div class="ps-orderinfo">
      <div class="ps-lbl">Order${orderIds.length > 1 ? "s" : ""}</div>
      ${orderIds.map((id) => `<div class="ps-mono">${esc(id)}</div>`).join("")}
      ${head.buyer_phone ? `<div class="ps-phone">${esc(head.buyer_phone)}</div>` : ""}
    </div>
  </div>
  <table class="ps-table">
    <tr><th class="ps-qty">Qty</th><th>Item</th></tr>
    ${itemsBody}
  </table>
  <div class="ps-summary">
    <div class="ps-card-count">${cardCount} ${cardCount === 1 ? "card" : "cards"}</div>
    <div class="ps-total">Order Total <span>$${total.toFixed(2)}</span></div>
  </div>
  <div class="ps-thanks">
    <div class="ps-thanks-title">Thank you for your order! &#9786;</div>
    <div>We truly appreciate your support and hope these cards bring something special to your collection.</div>
  </div>
</div>`;
}

const SLIP_STYLE = `<style>
.ps-doc{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;color:#1a1a1a;font-size:13px}
.ps-doc .ps-slip{position:relative;padding:24px 20px;page-break-after:always;break-after:page}
.ps-doc .ps-slip:last-child{page-break-after:auto;break-after:auto}
.ps-doc .ps-fold{display:none}
.ps-doc .ps-head{display:flex;align-items:baseline;justify-content:space-between;border-bottom:2px solid #1a1a1a;padding-bottom:8px;margin-bottom:14px}
.ps-doc .ps-title{font-size:20px;font-weight:700}
.ps-doc .ps-combined{font-size:11px;font-weight:600;color:#7a5b00;background:#fff3cd;border:1px solid #e0c36a;border-radius:4px;padding:2px 8px}
.ps-doc .ps-meta{display:flex;gap:32px;margin-bottom:16px}
.ps-doc .ps-lbl{font-size:9px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#999;margin-bottom:4px}
.ps-doc .ps-shipto div,.ps-doc .ps-orderinfo div{line-height:1.45}
.ps-doc .ps-shipto{font-size:14px}
.ps-doc .ps-mono{font-family:"SF Mono",Consolas,monospace;font-size:11px;color:#555}
.ps-doc .ps-phone{margin-top:4px;font-size:10px;color:#777}
.ps-doc .ps-table{width:100%;border-collapse:collapse;border:1px solid #ddd;margin-bottom:14px}
.ps-doc .ps-table th{text-align:left;font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.3px;color:#777;padding:5px 10px;border-bottom:1px solid #ddd;background:#fafafa}
.ps-doc .ps-table td{padding:6px 10px;border-bottom:1px solid #eee;font-size:12px;vertical-align:top}
.ps-doc .ps-table tr:last-child td{border-bottom:none}
.ps-doc .ps-qty{width:44px;text-align:center;font-variant-numeric:tabular-nums}
.ps-doc .ps-empty{color:#999;text-align:center;font-style:italic}
.ps-doc .ps-summary{display:flex;align-items:baseline;justify-content:space-between}
.ps-doc .ps-card-count{font-size:13px;font-weight:700}
.ps-doc .ps-total{text-align:right;font-size:14px;font-weight:700}
.ps-doc .ps-total span{margin-left:12px}
.ps-doc .ps-thanks{margin-top:22px;padding:14px 16px;border:1px solid #d8d2c4;border-left:4px solid #b28a3e;background:#fcfaf5;color:#514938;line-height:1.45;text-align:center}
.ps-doc .ps-thanks-title{margin-bottom:3px;font-family:Georgia,"Times New Roman",serif;font-size:17px;font-weight:700;color:#2f2a20}
@media print{
@page{margin:.4in}
.ps-doc .ps-slip{box-sizing:border-box;min-height:10.2in;padding:0}
.ps-doc .ps-head{height:.42in;margin-bottom:0}
.ps-doc .ps-meta{box-sizing:border-box;height:3.1in;margin:0}
.ps-doc .ps-shipto{position:absolute;top:1.975in;left:.85in;box-sizing:border-box;width:3.625in;height:.95in;overflow:hidden;font-size:11pt;font-weight:500;line-height:1.12}
.ps-doc .ps-shipto .ps-lbl{display:none}
.ps-doc .ps-shipto div{line-height:1.12}
.ps-doc .ps-orderinfo{position:absolute;top:.58in;right:0;width:2.8in;text-align:right}
.ps-doc .ps-fold{position:absolute;top:3.35in;left:-.15in;right:-.15in;display:block;border-top:1px dashed #777;height:0;color:#333;font-size:7px;line-height:1;text-align:center}
.ps-doc .ps-fold span{position:relative;top:-4px;padding:0 4px;background:#fff}
.ps-doc .ps-combined{background:#fff3cd!important;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.ps-doc .ps-table th{background:#fafafa!important;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.ps-doc .ps-thanks{background:#fcfaf5!important;-webkit-print-color-adjust:exact;print-color-adjust:exact}
}
</style>`;

/**
 * Reusable packing-slip fragment: a `<style>` block plus a `.ps-doc`-scoped body
 * containing one slip per same-buyer group. All selectors are class-scoped under
 * `.ps-doc` so they survive being embedded alongside other documents' styles.
 */
export function buildPackingSlipFragment(
  orders: Order[],
  options: { awaitingOnly?: boolean } = {}
): { style: string; body: string } {
  const slipOrders = options.awaitingOnly !== false ? orders.filter((o) => o.status === "AWAITING_SHIPMENT") : orders;
  const groups = groupOrdersByBuyer(slipOrders);
  const slips = groups.map(renderSlip).join("");
  const body = `<div class="ps-doc">${
    slips || '<p style="color:#888;text-align:center;padding:32px 0">No pending orders to pack.</p>'
  }</div>`;
  return { style: SLIP_STYLE, body };
}

/**
 * Full standalone packing-slip document. Renders one slip per buyer/address
 * group, combining that buyer's orders and starting each group on its own page.
 * Print via the same iframe `srcDoc` + `contentWindow.print()` mechanism used by
 * the pull sheet.
 */
export function buildPackingSlipHtml(orders: Order[]): string {
  const { style, body } = buildPackingSlipFragment(orders, { awaitingOnly: false });
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><title>Packing Slips</title>${style}</head><body>${body}</body></html>`;
}

/**
 * One combined document for a single print dialog: the pull sheet first, a forced
 * page break, then the packing slips. Covers exactly the orders given — the
 * awaiting queue, or shipped orders whose label was bought before packing. Reuses the pull-sheet document as-is and
 * splices the (class-scoped) slip styles + slips into it.
 */
export function buildFulfillmentDocsHtml(orders: Order[]): string {
  const pull = buildPullSheetHtml(orders);
  const { style, body } = buildPackingSlipFragment(orders, { awaitingOnly: false });
  const pageBreak = '<div style="page-break-before:always;break-before:page"></div>';
  return pull.replace("</head>", `${style}</head>`).replace("</body></html>", `${pageBreak}${body}</body></html>`);
}
