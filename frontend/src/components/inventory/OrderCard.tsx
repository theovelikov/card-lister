import { getOrderLabelJob, LabelNotSaved } from "@/lib/api";
import { printHtml } from "@/lib/browserPrint";
import { fileToBase64 } from "@/lib/fileBase64";
import { ensureLabelPrinter, printLabelJobs } from "@/lib/labelPrinter";
import type { Order } from "@/types";
import { FileText, Loader2, MapPin, Printer } from "lucide-react";
import { useRef, useState } from "react";
import { buildPackingSlipHtml } from "./buildPackingSlipHtml";

const STATUS_STYLES: Record<string, string> = {
  AWAITING_SHIPMENT: "bg-yellow-500/10 text-yellow-500",
  SHIPPED: "bg-green-500/10 text-green-500",
  CANCELLED: "bg-red-500/10 text-red-500",
  PAYMENT_PENDING: "bg-blue-500/10 text-blue-400",
  UNKNOWN: "bg-content-muted/10 text-content-muted",
};

interface OrderCardProps {
  order: Order;
  showToast: (message: string, type: "success" | "error") => void;
  selected: boolean;
  onToggleSelected: () => void;
}

export function OrderCard({ order, showToast, selected, onToggleSelected }: OrderCardProps) {
  const [printing, setPrinting] = useState(false);
  const [printingDocs, setPrintingDocs] = useState(false);
  const cardCount = order.line_items.reduce((total, item) => total + (item.quantity || 1), 0);

  const [needsLabelPdf, setNeedsLabelPdf] = useState(false);
  const labelPdfInput = useRef<HTMLInputElement>(null);

  const handlePrintDocs = async () => {
    setPrintingDocs(true);
    try {
      await printHtml(buildPackingSlipHtml([order]));
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Could not print the packing slip", "error");
    } finally {
      setPrintingDocs(false);
    }
  };

  const printOrderLabel = async (labelPdf?: File) => {
    setPrinting(true);
    try {
      await ensureLabelPrinter();
      const labelPdfBase64 = labelPdf ? await fileToBase64(labelPdf) : undefined;
      const { job, page } = await getOrderLabelJob(order.ship_to_name, order.ship_to_postal_code, labelPdfBase64);
      const outcome = await printLabelJobs([job]);
      setNeedsLabelPdf(false);
      if (outcome.warning) showToast(outcome.warning, "error");
      else showToast(`Label printed (page ${page} of the saved label PDF)`, "success");
    } catch (e) {
      if (e instanceof LabelNotSaved) setNeedsLabelPdf(true);
      showToast(e instanceof Error ? e.message : "Could not print the label", "error");
    } finally {
      setPrinting(false);
    }
  };

  let labelButtonText = needsLabelPdf ? "Choose label PDF" : "Label";
  if (printing) labelButtonText = "Printing…";

  const handlePrintLabel = () => {
    if (needsLabelPdf) {
      labelPdfInput.current?.click();
      return;
    }
    void printOrderLabel();
  };

  return (
    <div
      className={`rounded-xl border bg-surface p-4 transition-colors ${selected ? "border-blue-500/60 bg-blue-500/[0.03]" : "border-border"}`}
    >
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
        <div className="flex min-w-0 items-start gap-3">
          {(order.status === "AWAITING_SHIPMENT" || order.status === "SHIPPED") && (
            <label className="-m-2 flex h-11 w-11 flex-shrink-0 cursor-pointer items-center justify-center sm:h-auto sm:w-auto sm:p-2">
              <input
                type="checkbox"
                checked={selected}
                onChange={onToggleSelected}
                aria-label={`Select order ${order.order_id}`}
                className="h-5 w-5 cursor-pointer rounded border-border accent-blue-600 sm:h-4 sm:w-4"
              />
            </label>
          )}
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="truncate text-sm font-medium text-content-primary">{order.buyer_name}</span>
              <span
                className={`inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-[10px] font-medium ${STATUS_STYLES[order.status] ?? STATUS_STYLES.UNKNOWN}`}
              >
                {order.status.replace(/_/g, " ")}
              </span>
            </div>
            <p className="mt-0.5 text-xs text-content-muted">
              {new Date(order.creation_date).toLocaleDateString()} &middot; {order.ship_to_name}
              {order.ship_to_city && `, ${order.ship_to_city}`}
              {order.ship_to_state && `, ${order.ship_to_state}`}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="whitespace-nowrap text-xs font-medium tabular-nums text-content-muted">
            {cardCount} {cardCount === 1 ? "card" : "cards"}
          </span>
          <span className="font-mono text-sm font-semibold text-content-primary">${order.total.toFixed(2)}</span>
          <button
            onClick={handlePrintLabel}
            disabled={printing}
            title="Print this order's purchased label to the label printer"
            className="inline-flex min-h-9 items-center gap-1.5 rounded-md bg-blue-500/15 px-3 text-xs font-medium text-blue-400 transition-colors hover:bg-blue-500/25 disabled:opacity-50 sm:min-h-0 sm:gap-1 sm:px-2 sm:py-1 sm:text-[10px]"
          >
            {printing ? (
              <Loader2 size={11} className="animate-spin" />
            ) : (
              <Printer size={13} className="sm:h-[11px] sm:w-[11px]" />
            )}
            {labelButtonText}
          </button>
          <input
            ref={labelPdfInput}
            type="file"
            accept="application/pdf,.pdf"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file) void printOrderLabel(file);
            }}
          />
          {(order.status === "AWAITING_SHIPMENT" || order.status === "SHIPPED") && (
            <button
              onClick={handlePrintDocs}
              disabled={printingDocs}
              title="Print this order's packing slip"
              className="inline-flex min-h-9 items-center gap-1.5 rounded-md bg-green-500/15 px-3 text-xs font-medium text-green-600 transition-colors hover:bg-green-500/25 disabled:opacity-50 dark:text-green-400 sm:min-h-0 sm:gap-1 sm:px-2 sm:py-1 sm:text-[10px]"
            >
              {printingDocs ? (
                <Loader2 size={11} className="animate-spin" />
              ) : (
                <FileText size={13} className="sm:h-[11px] sm:w-[11px]" />
              )}
              {printingDocs ? "Printing…" : "Slip"}
            </button>
          )}
        </div>
      </div>

      <div className="mt-3 space-y-2">
        {order.line_items.map((li, i) => (
          <div
            key={`${order.order_id}-${i}`}
            className="flex flex-col gap-1.5 rounded-lg border border-border/50 bg-inset/50 px-3 py-2 sm:flex-row sm:items-center sm:gap-3"
          >
            <div className="min-w-0 flex-1">
              {/* Two lines on a phone rather than one truncated one: the half
                  that gets cut is the set and number, which is exactly what
                  you're matching against while pulling the card. */}
              <p className="line-clamp-2 text-xs text-content-secondary sm:truncate">{li.title}</p>
              <div className="mt-0.5 flex items-center gap-2 text-[10px] text-content-muted">
                <span>qty {li.quantity}</span>
                <span>${li.price.toFixed(2)}</span>
                {li.sku && <span className="truncate font-mono">{li.sku}</span>}
              </div>
            </div>
            {/* `flex-shrink-0` here meant the location chips never had a width
                to wrap inside, so a multi-copy line item stretched the row to
                1132px and the whole page scrolled sideways. */}
            <div className="flex min-w-0 flex-wrap items-center gap-2 sm:justify-end">
              {/* A location chip is a promise that a card is sitting in that
                  slot. When the sale couldn't be tied to inventory rows, say so
                  instead of letting a partial (or SKU-derived) location read as
                  the whole pull. */}
              {li.location_unresolved && (
                <span className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-[10px] font-medium text-amber-600 dark:text-amber-400">
                  {li.storage_locations?.length
                    ? `only ${li.storage_locations.length} of ${li.quantity} located`
                    : "location unresolved"}
                </span>
              )}
              {li.storage_locations?.length > 0 ? (
                <div className="flex flex-wrap gap-1">
                  {li.storage_locations.map((loc, j) => (
                    <div
                      key={j}
                      className="flex items-center gap-1.5 rounded-lg border border-green-500/20 bg-green-500/10 px-2.5 py-1"
                    >
                      <MapPin size={11} className="text-green-500" />
                      <span className="font-mono text-xs text-green-600 dark:text-green-400">{loc}</span>
                    </div>
                  ))}
                </div>
              ) : li.storage_location ? (
                <div className="flex items-center gap-1.5 rounded-lg border border-green-500/20 bg-green-500/10 px-2.5 py-1">
                  <MapPin size={11} className="text-green-500" />
                  <span className="font-mono text-xs text-green-600 dark:text-green-400">{li.storage_location}</span>
                </div>
              ) : (
                <span className="text-[10px] text-content-faint">No location</span>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
