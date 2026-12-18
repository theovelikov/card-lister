import type { ListingDiagnosis } from "@/types";
import { CalendarClock, Loader2 } from "lucide-react";
import { useState } from "react";

interface MarkdownScheduleModalProps {
  items: ListingDiagnosis[];
  /** Prefill: ISO date of the next slow day, if known. */
  defaultStartDate?: string;
  busy: boolean;
  onConfirm: (params: { pct: number; startDate: string; endDate: string }) => void;
  onCancel: () => void;
}

function isoDatePlus(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

export function MarkdownScheduleModal({
  items,
  defaultStartDate,
  busy,
  onConfirm,
  onCancel,
}: MarkdownScheduleModalProps) {
  const [pct, setPct] = useState(10);
  const [startDate, setStartDate] = useState(defaultStartDate ?? isoDatePlus(1));
  const [endDate, setEndDate] = useState(() => {
    const d = new Date(defaultStartDate ?? isoDatePlus(1));
    d.setDate(d.getDate() + 2);
    return d.toISOString().slice(0, 10);
  });

  const totalValue = items.reduce((s, r) => s + (r.price ?? 0), 0);
  const valid = pct >= 5 && pct <= 80 && startDate && endDate && endDate > startDate;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-xl border border-border bg-surface p-6 shadow-dropdown">
        <div className="mb-4 flex items-center gap-3">
          <CalendarClock size={24} className="shrink-0 text-accent" />
          <h3 className="text-lg font-semibold text-content-primary">Schedule markdown sale</h3>
        </div>
        <p className="mb-4 text-sm text-content-muted">
          {items.length} listings (${totalValue.toFixed(2)}) get a scheduled percentage-off sale. eBay starts and ends
          it automatically — buyers see strikethrough pricing.
        </p>

        <div className="mb-5 space-y-3">
          <label className="block">
            <span className="text-xs font-medium text-content-secondary">Discount %</span>
            <input
              type="number"
              min={5}
              max={80}
              value={pct}
              onChange={(e) => setPct(Number(e.target.value))}
              className="mt-1 w-full rounded-lg border border-border bg-inset px-3 py-2 text-sm text-content-primary"
            />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="text-xs font-medium text-content-secondary">Starts</span>
              <input
                type="date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border bg-inset px-3 py-2 text-sm text-content-primary"
              />
            </label>
            <label className="block">
              <span className="text-xs font-medium text-content-secondary">Ends</span>
              <input
                type="date"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border bg-inset px-3 py-2 text-sm text-content-primary"
              />
            </label>
          </div>
        </div>

        <p className="mb-5 text-xs text-content-faint">
          Requires an eBay Store subscription. The sale can be cancelled any time from this tab.
        </p>

        <div className="flex justify-end gap-3">
          <button
            onClick={onCancel}
            disabled={busy}
            className="rounded-lg border border-border px-4 py-2 text-sm font-medium text-content-primary transition-colors hover:bg-elevated disabled:opacity-60"
          >
            Cancel
          </button>
          <button
            onClick={() => onConfirm({ pct, startDate, endDate })}
            disabled={busy || !valid}
            className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white shadow-md shadow-accent/25 transition-colors hover:bg-accent-hover disabled:opacity-60"
          >
            {busy && <Loader2 size={14} className="animate-spin" />}
            Schedule sale
          </button>
        </div>
      </div>
    </div>
  );
}
