import { COVERAGE_SCOPES, COVERAGE_SORTS, type useSetCoverage } from "@/hooks/useSetCoverage";
import type { SetCoverageRow } from "@/types";
import { AlertTriangle, ChevronRight, Layers, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { RefreshButton } from "./RefreshButton";
import { SetCardGridModal } from "./SetCardGridModal";

const SHOW_STEP = 30;

type SetCoveragePanelProps = ReturnType<typeof useSetCoverage>;

function barColor(pct: number): string {
  if (pct >= 80) return "bg-green-500/70";
  if (pct < 34) return "bg-orange-500/70";
  return "bg-accent/70";
}

function SetRow({ row, onSelect }: { row: SetCoverageRow; onSelect: () => void }) {
  const pct = Math.min(100, row.completion_pct);
  return (
    <button
      type="button"
      onClick={onSelect}
      className="flex w-full items-center gap-3 border-t border-border/40 px-4 py-2.5 text-left transition-colors hover:bg-elevated/40"
    >
      {row.set_symbol_url ? (
        <img src={row.set_symbol_url} alt="" className="h-6 w-6 shrink-0 object-contain" loading="lazy" />
      ) : (
        <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded bg-elevated">
          <Layers size={12} className="text-content-faint" />
        </div>
      )}
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline justify-between gap-2">
          <span className="truncate text-sm font-medium text-content-primary">
            {row.set_name}
            {row.set_series && <span className="ml-2 text-[11px] text-content-faint">{row.set_series}</span>}
          </span>
          <span className="shrink-0 font-mono text-xs tabular-nums text-content-muted">
            {row.listed_count}/{row.total_in_set} · {row.completion_pct}%
          </span>
        </div>
        <div className="mt-1.5 flex items-center gap-2">
          <div className="h-2 flex-1 overflow-hidden rounded-full bg-elevated">
            <div className={`h-full rounded-full ${barColor(pct)}`} style={{ width: `${pct}%` }} />
          </div>
          {row.missing_count > 0 && (
            <span className="shrink-0 text-[11px] tabular-nums text-content-faint">+{row.missing_count} to list</span>
          )}
        </div>
      </div>
      <ChevronRight size={14} className="shrink-0 text-content-faint" />
    </button>
  );
}

export function SetCoveragePanel({
  data,
  loading,
  refreshing,
  scope,
  setScope,
  sortKey,
  setSortKey,
  filterStarted,
  setFilterStarted,
  displaySets,
  handleRefresh,
}: SetCoveragePanelProps) {
  const [shown, setShown] = useState(SHOW_STEP);
  const [selectedSet, setSelectedSet] = useState<SetCoverageRow | null>(null);
  // Reset pagination whenever the visible list changes shape.
  useEffect(() => {
    setShown(SHOW_STEP);
  }, [scope, sortKey, filterStarted]);

  const summary = data?.summary;
  const scopeLabel = COVERAGE_SCOPES.find((s) => s.key === scope)?.label.toLowerCase() ?? "reverse holo";

  return (
    <div className="space-y-4">
      {/* Summary */}
      <div className="rounded-xl border border-border bg-surface p-4">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="flex items-center gap-2">
            <Layers size={16} className="text-accent" />
            <div>
              <div className="text-3xl font-bold leading-none text-content-primary">
                {summary ? `${summary.completion_pct}%` : "—"}
              </div>
              <div className="mt-1 text-xs text-content-muted">
                of {scopeLabel} cards listed
                {summary && <> across {summary.sets_total} sets</>}
              </div>
            </div>
          </div>
          <div className="flex gap-6 text-right">
            <div>
              <div className="font-mono text-lg tabular-nums text-content-primary">
                {summary ? `${summary.listed_cards}/${summary.total_cards}` : "—"}
              </div>
              <div className="text-[11px] text-content-faint">cards listed</div>
            </div>
            <div>
              <div className="font-mono text-lg tabular-nums text-content-primary">
                {summary ? `${summary.sets_started}/${summary.sets_total}` : "—"}
              </div>
              <div className="text-[11px] text-content-faint">sets started</div>
            </div>
          </div>
        </div>
        <div className="mt-3 h-3 overflow-hidden rounded-full bg-elevated">
          <div
            className="h-full rounded-full bg-accent transition-all"
            style={{ width: `${Math.min(100, summary?.completion_pct ?? 0)}%` }}
          />
        </div>
        {!!summary?.unmatched_listings && (
          <div className="mt-3 flex items-start gap-2 rounded-lg border border-yellow-500/30 bg-yellow-500/5 px-3 py-2 text-xs text-yellow-600 dark:text-yellow-400">
            <AlertTriangle size={14} className="mt-0.5 shrink-0" />
            <span>
              {summary.unmatched_listings.toLocaleString()} live listings couldn't be matched to a set in this scope —
              usually sealed product, lots, or English-named Japanese-set cards that aren't in the English catalog.
            </span>
          </div>
        )}
      </div>

      {/* Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-lg border border-border p-0.5">
            {COVERAGE_SCOPES.map((s) => (
              <button
                key={s.key}
                onClick={() => setScope(s.key)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                  scope === s.key ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
                }`}
              >
                {s.label}
              </button>
            ))}
          </div>
          <div className="flex rounded-lg border border-border p-0.5">
            {COVERAGE_SORTS.map((s) => (
              <button
                key={s.key}
                onClick={() => setSortKey(s.key)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                  sortKey === s.key ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
                }`}
              >
                {s.label}
              </button>
            ))}
          </div>
          <button
            onClick={() => setFilterStarted(!filterStarted)}
            className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors ${
              filterStarted
                ? "border-accent/40 bg-accent/15 text-accent"
                : "border-border text-content-tertiary hover:text-content-primary"
            }`}
          >
            {filterStarted ? "Started sets" : "All sets"}
          </button>
        </div>
        <RefreshButton
          onClick={handleRefresh}
          loading={refreshing}
          disabled={refreshing || loading}
          variant="secondary"
          size="sm"
        />
      </div>

      {/* List */}
      <div className="rounded-xl border border-border bg-surface">
        {loading && !data ? (
          <div className="flex items-center justify-center gap-2 py-20 text-sm text-content-muted">
            <Loader2 size={15} className="animate-spin" /> Loading set coverage…
          </div>
        ) : displaySets.length === 0 ? (
          <p className="px-4 py-16 text-center text-sm text-content-faint">
            {filterStarted
              ? "No sets with listed cards in this scope yet. Switch to “All sets” to see acquisition targets."
              : "No sets found for this scope."}
          </p>
        ) : (
          <>
            <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
              <h3 className="text-sm font-semibold text-content-primary">
                {filterStarted ? "Sets you've started" : "All sets"}
                <span className="ml-2 font-mono text-xs text-content-faint">{displaySets.length}</span>
              </h3>
              <span className="text-[11px] text-content-faint">listed / total · completion</span>
            </div>
            {displaySets.slice(0, shown).map((row) => (
              <SetRow key={row.set_id} row={row} onSelect={() => setSelectedSet(row)} />
            ))}
            {displaySets.length > shown && (
              <button
                onClick={() => setShown(shown + SHOW_STEP)}
                className="w-full border-t border-border/40 py-2.5 text-xs font-medium text-content-tertiary transition-colors hover:bg-elevated/40 hover:text-content-primary"
              >
                Show {Math.min(displaySets.length - shown, SHOW_STEP)} more ({displaySets.length - shown} remaining)
              </button>
            )}
          </>
        )}
      </div>

      {selectedSet && (
        <SetCardGridModal
          setId={selectedSet.set_id}
          setName={selectedSet.set_name}
          scope={scope}
          onClose={() => setSelectedSet(null)}
        />
      )}
    </div>
  );
}
