import { DIAGNOSIS_CHIPS } from "@/hooks/usePerformance";
import type { DiagnosisCode, ListingDiagnosis, ListingTrendPoint, RecommendedAction, RowAction } from "@/types";
import { CheckCircle2, ChevronDown, ChevronRight, Flame } from "lucide-react";
import { useState } from "react";
import { DiagnosisRow } from "./DiagnosisRow";

const GROUP_ORDER: DiagnosisCode[] = ["WATCHER_NO_BUY", "CONVERSION_PROBLEM", "CLICK_PROBLEM", "VISIBILITY_PROBLEM"];

const GROUP_META: Record<string, { title: string; blurb: string }> = {
  VISIBILITY_PROBLEM: {
    title: "Low visibility",
    blurb:
      "Few impressions — Cassini isn't surfacing these. Fill missing item specifics first (they suppress search), then re-index. Don't end-and-relist: use Sell Similar so you keep the listing's history.",
  },
  CLICK_PROBLEM: {
    title: "Low click-through",
    blurb: "Seen but not clicked — strip title fluff, front-load buyer keywords, improve the thumbnail.",
  },
  CONVERSION_PROBLEM: {
    title: "Low conversion",
    blurb: "Clicked but not bought — drop to the market-anchored target price.",
  },
  WATCHER_NO_BUY: {
    title: "Watchers, no buy",
    blurb: "Interested buyers are waiting — send a market-scaled offer (bigger when overpriced).",
  },
};

const ACTION_LABEL: Record<Exclude<RecommendedAction, "none">, string> = {
  reindex: "Re-index",
  optimize: "Optimize",
  drop_price: "Drop price",
  send_offer: "Send offer",
};

const PAGE_SIZE = 25;
const TOP_FIXES = 5;

/** Split a diagnosis group's rows by their (possibly differing) action so the
 * bulk buttons apply the right fix — a visibility group can mix re-index and
 * optimize once specifics-aware routing kicks in. */
function actionSubgroups(rows: ListingDiagnosis[]): [Exclude<RecommendedAction, "none">, ListingDiagnosis[]][] {
  const map = new Map<Exclude<RecommendedAction, "none">, ListingDiagnosis[]>();
  for (const r of rows) {
    if (r.recommended_action === "none") continue;
    const a = r.recommended_action;
    map.set(a, [...(map.get(a) ?? []), r]);
  }
  return Array.from(map);
}

function bySeverity(a: ListingDiagnosis, b: ListingDiagnosis): number {
  return (b.severity ?? 0) - (a.severity ?? 0);
}

function atStake(rows: ListingDiagnosis[]): string {
  const total = rows.reduce((sum, r) => sum + (r.price ?? 0), 0);
  return `$${total.toFixed(total >= 100 ? 0 : 2)}`;
}

interface NeedsAttentionPanelProps {
  diagnoses: ListingDiagnosis[];
  diagnosisFilter: DiagnosisCode | "all";
  setDiagnosisFilter: (f: DiagnosisCode | "all") => void;
  diagnosisCount: (key: DiagnosisCode | "all") => number;
  applying: boolean;
  trendCache: Record<string, ListingTrendPoint[]>;
  loadTrend: (itemId: string) => void;
  runAction: (action: RowAction, rows: ListingDiagnosis[]) => void;
}

export function NeedsAttentionPanel({
  diagnoses,
  diagnosisFilter,
  setDiagnosisFilter,
  diagnosisCount,
  applying,
  trendCache,
  loadTrend,
  runAction,
}: NeedsAttentionPanelProps) {
  const [expanded, setExpanded] = useState<Set<DiagnosisCode>>(new Set());
  const [visibleCount, setVisibleCount] = useState<Record<string, number>>({});

  const groups = GROUP_ORDER.map((code) => ({
    code,
    rows: diagnoses.filter((d) => d.diagnosis === code).sort(bySeverity),
  })).filter((g) => g.rows.length > 0);

  const topFixes = [...diagnoses].sort(bySeverity).slice(0, TOP_FIXES);

  const toggleGroup = (code: DiagnosisCode) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(code)) next.delete(code);
      else next.add(code);
      return next;
    });
  };

  return (
    <div className="space-y-4">
      {/* Filter chips */}
      <div className="flex flex-wrap items-center gap-1.5">
        {DIAGNOSIS_CHIPS.map((chip) => {
          const count = diagnosisCount(chip.key);
          return (
            <button
              key={chip.key}
              onClick={() => setDiagnosisFilter(chip.key)}
              className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                diagnosisFilter === chip.key
                  ? "bg-accent/15 text-accent"
                  : "text-content-tertiary hover:text-content-primary"
              }`}
            >
              {chip.label}
              {count > 0 && <span className="ml-1 font-mono text-[10px] opacity-60">{count}</span>}
            </button>
          );
        })}
      </div>

      {groups.length === 0 ? (
        <div className="mx-auto max-w-lg py-16 text-center">
          <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-emerald-500/10">
            <CheckCircle2 size={28} className="text-emerald-500" />
          </div>
          <h2 className="text-xl font-bold text-content-primary">Nothing needs attention</h2>
          <p className="mt-2 text-sm text-content-muted">
            No underperforming listings in this view. Sync analytics to refresh the diagnosis.
          </p>
        </div>
      ) : (
        <>
          {/* Top fixes — highest money-at-stake problems across every group */}
          {diagnosisFilter === "all" && topFixes.length > 0 && (
            <div className="rounded-xl border border-amber-500/30 bg-surface">
              <div className="flex items-center gap-2 border-b border-border px-4 py-3">
                <Flame size={14} className="text-amber-500" />
                <h3 className="text-sm font-semibold text-content-primary">Top fixes</h3>
                <p className="text-xs text-content-faint">Highest-value problems first — start here.</p>
              </div>
              <div>
                {topFixes.map((row) => (
                  <DiagnosisRow
                    key={row.item_id}
                    row={row}
                    trend={trendCache[row.item_id]}
                    applying={applying}
                    onAction={runAction}
                    onExpand={loadTrend}
                  />
                ))}
              </div>
            </div>
          )}

          {groups.map((group) => {
            const meta = GROUP_META[group.code];
            const subgroups = actionSubgroups(group.rows);
            const isOpen = expanded.has(group.code) || diagnosisFilter !== "all";
            const shown = visibleCount[group.code] ?? PAGE_SIZE;
            const visibleRows = group.rows.slice(0, shown);
            const remaining = group.rows.length - visibleRows.length;
            return (
              <div key={group.code} className="rounded-xl border border-border bg-surface">
                <div className="flex items-start justify-between gap-3 px-4 py-3">
                  <button
                    onClick={() => toggleGroup(group.code)}
                    className="flex min-w-0 items-start gap-2 text-left"
                    aria-expanded={isOpen}
                  >
                    <span className="mt-0.5 text-content-faint">
                      {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </span>
                    <span>
                      <h3 className="text-sm font-semibold text-content-primary">
                        {meta.title}
                        <span className="ml-2 font-mono text-xs text-content-faint">
                          {group.rows.length} · {atStake(group.rows)} at stake
                        </span>
                      </h3>
                      <p className="mt-0.5 text-xs text-content-faint">{meta.blurb}</p>
                    </span>
                  </button>
                  <div className="flex shrink-0 flex-wrap justify-end gap-2">
                    {subgroups.map(([act, rows]) => (
                      <button
                        key={act}
                        onClick={() => runAction(act, rows)}
                        disabled={applying}
                        className="rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-accent-hover disabled:opacity-60"
                      >
                        {ACTION_LABEL[act]} ({rows.length})
                      </button>
                    ))}
                  </div>
                </div>
                {isOpen && (
                  <div className="border-t border-border">
                    {visibleRows.map((row) => (
                      <DiagnosisRow
                        key={row.item_id}
                        row={row}
                        trend={trendCache[row.item_id]}
                        applying={applying}
                        onAction={runAction}
                        onExpand={loadTrend}
                      />
                    ))}
                    {remaining > 0 && (
                      <button
                        onClick={() => setVisibleCount((prev) => ({ ...prev, [group.code]: shown + PAGE_SIZE }))}
                        className="w-full border-t border-border/40 py-2.5 text-xs font-medium text-content-tertiary transition-colors hover:bg-elevated/40 hover:text-content-primary"
                      >
                        Show {Math.min(remaining, PAGE_SIZE)} more ({remaining} remaining)
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </>
      )}
    </div>
  );
}
