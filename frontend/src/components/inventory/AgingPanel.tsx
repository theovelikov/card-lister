import type { AgingData, ListingDiagnosis, ListingTrendPoint, RowAction } from "@/types";
import { Archive, ChevronDown, ChevronRight } from "lucide-react";
import { useState } from "react";
import { DiagnosisRow } from "./DiagnosisRow";
import { ACTION_META } from "./diagnosisActions";

/** Bulk-actionable groups, in the order their buttons should appear. */
const BULK_ACTIONS = ["drop_price", "reindex"] as const;

const SHOW_STEP = 25;

interface AgingPanelProps {
  aging?: AgingData;
  applying: boolean;
  trendCache: Record<string, ListingTrendPoint[]>;
  loadTrend: (itemId: string) => void;
  runAction: (action: RowAction, rows: ListingDiagnosis[]) => void;
}

export function AgingPanel({ aging, applying, trendCache, loadTrend, runAction }: AgingPanelProps) {
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState(SHOW_STEP);

  const buckets = aging?.buckets ?? [];
  const maxValue = Math.max(1, ...buckets.map((b) => b.value));
  const dead = aging?.dead_stock ?? [];
  const bulkGroups = BULK_ACTIONS.map((action) => ({
    action,
    rows: dead.filter((r) => r.recommended_action === action),
  })).filter((g) => g.rows.length > 0);

  return (
    <div className="rounded-xl border border-border bg-surface">
      <div className="flex items-center gap-2 border-b border-border px-4 py-3">
        <Archive size={14} className="text-accent" />
        <h3 className="text-sm font-semibold text-content-primary">Inventory aging</h3>
        <p className="text-xs text-content-faint">
          Time since listing (last relist) — old stock ties up capital and drags sell-through.
        </p>
      </div>

      {!aging?.has_data ? (
        <p className="px-4 py-8 text-center text-xs text-content-faint">No inventory cache yet — sync from eBay.</p>
      ) : (
        <>
          <div className="space-y-2 px-4 py-3">
            {buckets.map((b) => (
              <div key={b.label} className="flex items-center gap-3">
                <span className="w-14 shrink-0 text-right font-mono text-xs text-content-secondary">{b.label}</span>
                <div className="h-3 flex-1 overflow-hidden rounded-full bg-elevated">
                  <div
                    className={`h-full rounded-full ${b.label === "90d+" ? "bg-orange-500/80" : "bg-accent/70"}`}
                    style={{ width: `${(b.value / maxValue) * 100}%` }}
                  />
                </div>
                <span className="w-32 shrink-0 font-mono text-xs tabular-nums text-content-muted">
                  {b.count} · ${b.value.toFixed(0)}
                </span>
              </div>
            ))}
            {(aging.unknown_age_count ?? 0) > 0 && (
              <p className="text-[10px] text-content-faint">
                {aging.unknown_age_count} listings have no start time and aren't bucketed.
              </p>
            )}
          </div>

          {/* Dead stock drill-down */}
          <div className="border-t border-border">
            <div className="flex items-center justify-between gap-3 px-4 py-3">
              <button onClick={() => setOpen(!open)} className="flex items-center gap-2 text-left" aria-expanded={open}>
                <span className="text-content-faint">
                  {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                </span>
                <span className="text-sm font-semibold text-content-primary">
                  Dead stock
                  <span className="ml-2 font-mono text-xs text-content-faint">
                    {aging.dead_stock_count} · ${aging.dead_stock_value.toFixed(0)} idle
                  </span>
                </span>
                <span className="text-xs text-content-faint">90+ days, almost no views, no watchers</span>
              </button>
              {bulkGroups.length > 0 && (
                <div className="flex shrink-0 items-center gap-2">
                  {bulkGroups.map(({ action, rows }) => {
                    const meta = ACTION_META[action];
                    return (
                      <button
                        key={action}
                        onClick={() => runAction(action, rows)}
                        disabled={applying}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-accent-hover disabled:opacity-60"
                      >
                        <meta.icon size={12} />
                        {meta.label} ({rows.length})
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
            {open && (
              <div className="border-t border-border/40">
                {dead.slice(0, shown).map((row) => (
                  <DiagnosisRow
                    key={row.item_id}
                    row={row}
                    trend={trendCache[row.item_id]}
                    applying={applying}
                    onAction={runAction}
                    onExpand={loadTrend}
                  />
                ))}
                {dead.length > shown && (
                  <button
                    onClick={() => setShown(shown + SHOW_STEP)}
                    className="w-full border-t border-border/40 py-2.5 text-xs font-medium text-content-tertiary transition-colors hover:bg-elevated/40 hover:text-content-primary"
                  >
                    Show {Math.min(dead.length - shown, SHOW_STEP)} more ({dead.length - shown} remaining)
                  </button>
                )}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
