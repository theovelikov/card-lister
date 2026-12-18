import { useTcgplayerSectionChurn, type ChurnSortKey } from "@/hooks/useTcgplayerSectionChurn";
import type { TcgplayerSectionChurn, TcgplayerSectionChurnComponents } from "@/types";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Download,
  ExternalLink,
  Loader2,
  Package,
  Trash2,
  X,
} from "lucide-react";
import { Fragment, useState } from "react";

interface Props {
  onViewSections: (sections: string[]) => void;
  onInventoryChange?: () => void;
}

const COMPONENT_ORDER: { key: keyof TcgplayerSectionChurnComponents; label: string }[] = [
  { key: "cheap", label: "Cheap cards" },
  { key: "value", label: "Low avg value" },
  { key: "stale", label: "Staleness" },
  { key: "sell_through", label: "Poor sell-through" },
];

function scorePillClass(score: number): string {
  if (score >= 70) return "bg-red-500/10 text-red-500";
  if (score >= 40) return "bg-yellow-500/10 text-yellow-500";
  return "bg-elevated text-content-muted";
}

function lastSaleLabel(s: TcgplayerSectionChurn): string {
  if (s.days_since_last_sale == null) return "Never";
  if (s.days_since_last_sale <= 0) return "Today";
  return `${s.days_since_last_sale}d ago`;
}

function DumpConfirmModal({
  targets,
  actionLoading,
  onCancel,
  onConfirm,
}: {
  targets: TcgplayerSectionChurn[];
  actionLoading: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const available = targets.reduce((sum, s) => sum + s.available, 0);
  const value = targets.reduce((sum, s) => sum + s.total_value, 0);
  const unpriced = targets.reduce((sum, s) => sum + s.unpriced_count, 0);
  const single = targets.length === 1;
  const title = single ? `Dump section ${targets[0].section}?` : `Dump ${targets.length} sections?`;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-xl border border-border bg-surface p-6 shadow-dropdown">
        <div className="mb-4 flex items-center gap-3">
          <AlertTriangle size={24} className="shrink-0 text-yellow-500" />
          <h3 className="text-content text-lg font-semibold">{title}</h3>
        </div>
        <p className="mb-4 text-sm text-content-muted">
          Remove all{" "}
          <span className="font-medium text-content-primary">
            {available} available card{available !== 1 ? "s" : ""}
          </span>{" "}
          in{" "}
          <span className="font-medium text-content-primary">
            {single ? targets[0].section : `these ${targets.length} sections`}
          </span>{" "}
          from local inventory and generate one TCGplayer removal CSV. Sold cards are kept.
        </p>
        {!single && (
          <div className="mb-4 flex flex-wrap gap-1.5">
            {targets.map((s) => (
              <span
                key={s.section}
                className="rounded bg-overlay/[0.06] px-2 py-0.5 text-xs tabular-nums text-content-secondary"
              >
                {s.section} · {s.available}
              </span>
            ))}
          </div>
        )}
        <div className="mb-4 flex gap-6 rounded-lg border border-overlay/[0.06] bg-overlay/[0.02] px-4 py-3">
          <div>
            <p className="text-xs text-content-muted">Sections</p>
            <p className="text-sm font-semibold text-content-primary">{targets.length}</p>
          </div>
          <div>
            <p className="text-xs text-content-muted">Available</p>
            <p className="text-sm font-semibold text-content-primary">{available}</p>
          </div>
          <div>
            <p className="text-xs text-content-muted">Total value</p>
            <p className="text-sm font-semibold text-content-primary">${value.toFixed(2)}</p>
          </div>
        </div>
        {unpriced > 0 && (
          <p className="mb-4 flex items-start gap-2 rounded-lg border border-yellow-500/20 bg-yellow-500/5 px-3 py-2 text-xs text-yellow-600 dark:text-yellow-400">
            <AlertTriangle size={14} className="mt-0.5 shrink-0" />
            {unpriced} card{unpriced !== 1 ? "s" : ""} have no catalog price — their value is not reflected above.
          </p>
        )}
        <div className="flex justify-end gap-3">
          <button
            onClick={onCancel}
            className="text-content hover:bg-surface-hover rounded-lg border border-border px-4 py-2 text-sm font-medium transition-colors"
          >
            Cancel
          </button>
          <button
            onClick={onConfirm}
            disabled={actionLoading}
            className="flex items-center gap-1.5 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-red-700 disabled:opacity-50"
          >
            {actionLoading && <Loader2 size={14} className="animate-spin" />}
            Remove {available} card{available !== 1 ? "s" : ""}
          </button>
        </div>
      </div>
    </div>
  );
}

export default function TcgplayerChurnView({ onViewSections, onInventoryChange }: Props) {
  const churn = useTcgplayerSectionChurn(onInventoryChange);
  const [thresholdText, setThresholdText] = useState(() => String(churn.threshold));

  const selected = churn.selectedStats;
  const selectedTotals = {
    available: selected.reduce((sum, s) => sum + s.available, 0),
    value: selected.reduce((sum, s) => sum + s.total_value, 0),
    unpriced: selected.reduce((sum, s) => sum + s.unpriced_count, 0),
  };

  const onThresholdChange = (v: string) => {
    setThresholdText(v);
    const parsed = parseFloat(v);
    if (!Number.isNaN(parsed) && parsed >= 0) churn.setThreshold(parsed);
  };

  const arrow = (k: ChurnSortKey) => (churn.sortKey === k ? (churn.sortDir === "asc" ? " ↑" : " ↓") : "");
  const renderSortHeader = (label: string, k: ChurnSortKey, right = false) => (
    <th
      className={`cursor-pointer px-3 py-2 hover:text-content-primary ${right ? "text-right" : "text-left"}`}
      onClick={() => churn.handleSort(k)}
    >
      {label}
      {arrow(k)}
    </th>
  );

  if (churn.loading && !churn.data) {
    return (
      <div className="flex items-center justify-center py-20">
        <Loader2 className="animate-spin text-content-muted" size={24} />
      </div>
    );
  }

  if (churn.error && !churn.data) {
    return (
      <div className="flex flex-col items-center justify-center py-20 text-content-muted">
        <AlertTriangle size={40} className="mb-4 text-yellow-500 opacity-70" />
        <p className="text-lg font-medium">Couldn&apos;t load section stats</p>
        <p className="mt-1 text-sm text-red-400">{churn.error}</p>
        <button
          onClick={churn.refresh}
          className="mt-4 rounded-md bg-overlay/[0.06] px-3 py-1.5 text-sm font-medium text-content-primary hover:bg-overlay/[0.1]"
        >
          Retry
        </button>
      </div>
    );
  }

  const summary = churn.data?.summary;
  const weights = churn.data?.weights;
  const sections = churn.sorted;
  const isEmpty = !churn.loading && sections.length === 0;
  const dumpTarget = churn.pendingDump;

  const tiles = [
    { label: "Sections", value: String(summary?.section_count ?? 0) },
    { label: "Available cards", value: String(summary?.total_available ?? 0) },
    { label: "Total value", value: `$${(summary?.total_value ?? 0).toFixed(2)}` },
    { label: `Cheap (< $${churn.threshold.toFixed(2)})`, value: String(summary?.cheap_available ?? 0) },
    { label: "Unpriced", value: String(summary?.unpriced_available ?? 0) },
  ];

  return (
    <div>
      {/* Stat tiles */}
      <div className="mb-4 flex flex-wrap gap-6">
        {tiles.map(({ label, value }) => (
          <div key={label}>
            <p className="text-xs text-content-muted">{label}</p>
            <p className="text-lg font-semibold text-content-primary">{value}</p>
          </div>
        ))}
      </div>

      {/* Controls */}
      <div className="mb-4 flex flex-wrap items-end gap-4">
        <div>
          <label className="mb-1 block text-xs text-content-muted">Cheap threshold</label>
          <div className="relative w-32">
            <span className="absolute left-3 top-1/2 -translate-y-1/2 text-sm text-content-muted">$</span>
            <input
              type="number"
              step="0.05"
              min="0"
              value={thresholdText}
              onChange={(e) => onThresholdChange(e.target.value)}
              className="w-full rounded-lg border border-overlay/[0.08] bg-elevated py-2 pl-6 pr-3 text-sm text-content-primary focus:border-purple-500/40 focus:outline-none"
            />
          </div>
        </div>
        {churn.loading && churn.data && <Loader2 className="mb-2 animate-spin text-content-muted" size={16} />}
      </div>

      {/* Selection action bar */}
      {selected.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border border-purple-500/20 bg-purple-500/5 px-4 py-2">
          <span className="text-sm text-content-primary">
            <span className="font-semibold">{selected.length}</span> section{selected.length !== 1 ? "s" : ""} selected
            <span className="text-content-muted">
              {" "}
              — {selectedTotals.available} card{selectedTotals.available !== 1 ? "s" : ""} · $
              {selectedTotals.value.toFixed(2)}
            </span>
          </span>
          <button
            onClick={() => onViewSections(selected.map((s) => s.section))}
            className="flex items-center gap-1 rounded bg-blue-500/10 px-3 py-1 text-xs font-medium text-blue-400 transition-colors hover:bg-blue-500/20"
          >
            <ExternalLink size={12} />
            View in Inventory
          </button>
          <button
            onClick={() => churn.setPendingDump(selected)}
            disabled={selectedTotals.available === 0 || churn.actionLoading}
            className="flex items-center gap-1 rounded bg-red-500/10 px-3 py-1 text-xs font-medium text-red-400 transition-colors hover:bg-red-500/20 disabled:opacity-50"
          >
            <Trash2 size={12} />
            Dump {selected.length} section{selected.length !== 1 ? "s" : ""}…
          </button>
          <button
            onClick={churn.clearSelection}
            className="ml-auto text-content-muted hover:text-content-primary"
            title="Clear selection"
          >
            <X size={14} />
          </button>
        </div>
      )}

      {/* CSV download banner */}
      {churn.pendingCsv && (
        <div className="mb-4 flex items-center gap-3 rounded-lg border border-green-500/20 bg-green-500/5 px-4 py-2">
          <span className="text-sm text-green-400">{churn.pendingCsv.label}</span>
          <button
            onClick={churn.handleDownloadCsv}
            className="flex items-center gap-1 rounded bg-green-500/10 px-3 py-1 text-xs font-medium text-green-400 transition-colors hover:bg-green-500/20"
          >
            <Download size={12} />
            Download removal CSV
          </button>
          <a
            href="https://store.tcgplayer.com/admin/pricing"
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1 rounded bg-green-500/10 px-3 py-1 text-xs font-medium text-green-400 transition-colors hover:bg-green-500/20"
            title="The browser extension picks up this removal CSV automatically on the import page"
          >
            <ExternalLink size={12} />
            Open TCGplayer Import
          </a>
          <button
            onClick={() => churn.setPendingCsv(null)}
            className="ml-auto text-content-muted hover:text-content-primary"
          >
            <X size={14} />
          </button>
        </div>
      )}

      {/* Empty state */}
      {isEmpty ? (
        <div className="flex flex-col items-center justify-center py-20 text-content-muted">
          <Package size={48} className="mb-4 opacity-40" />
          <p className="text-lg font-medium">No sections to rank</p>
          <p className="mt-1 text-sm">
            Record cards to numbered TCGplayer storage locations to see churn eligibility here.
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-overlay/[0.06] bg-surface">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-overlay/[0.06] text-left text-xs text-content-muted">
                <th className="w-8 px-3 py-2">
                  <input
                    type="checkbox"
                    checked={churn.allSelected}
                    onChange={churn.toggleSelectAll}
                    className="accent-purple-500"
                    title="Select all sections with available cards"
                  />
                </th>
                <th className="w-8 px-3 py-2" />
                <th className="px-3 py-2 text-right">Rank</th>
                {renderSortHeader("Section", "section")}
                {renderSortHeader("Cards", "available", true)}
                {renderSortHeader("Value", "total_value", true)}
                {renderSortHeader("Median", "median_price", true)}
                {renderSortHeader("% Cheap", "cheap_pct", true)}
                {renderSortHeader("Sell-through", "sell_through_pct", true)}
                {renderSortHeader("Last sale", "days_since_last_sale", true)}
                {renderSortHeader("Score", "churn_score", true)}
              </tr>
            </thead>
            <tbody>
              {sections.map((s) => {
                const expanded = churn.expandedSections.has(s.section);
                const rank = churn.rankBySection.get(s.section) ?? 0;
                const medianLabel = s.median_price != null ? `$${s.median_price.toFixed(2)}` : "—";
                const cheapLabel = s.cheap_pct != null ? `${s.cheap_pct.toFixed(0)}%` : "—";
                return (
                  <Fragment key={s.section}>
                    <tr
                      onClick={() => churn.toggleSection(s.section)}
                      className="cursor-pointer border-b border-overlay/[0.04] transition-colors hover:bg-overlay/[0.02]"
                    >
                      <td className="px-3 py-2" onClick={(e) => e.stopPropagation()}>
                        <input
                          type="checkbox"
                          checked={churn.selectedSections.has(s.section)}
                          onChange={() => churn.toggleSelected(s.section)}
                          disabled={s.available === 0}
                          className="accent-purple-500 disabled:opacity-30"
                        />
                      </td>
                      <td className="px-3 py-2 text-content-muted">
                        {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-content-muted">{rank}</td>
                      <td className="px-3 py-2 font-medium text-content-primary">{s.section}</td>
                      <td className="px-3 py-2 text-right tabular-nums text-content-primary">
                        {s.available}
                        <span className="text-content-faint"> / {s.sold}</span>
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-content-primary">
                        ${s.total_value.toFixed(2)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-content-secondary">{medianLabel}</td>
                      <td className="px-3 py-2 text-right tabular-nums text-content-secondary">{cheapLabel}</td>
                      <td className="px-3 py-2 text-right tabular-nums text-content-secondary">
                        {s.sell_through_pct.toFixed(0)}%
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-content-secondary">{lastSaleLabel(s)}</td>
                      <td className="px-3 py-2 text-right">
                        <span
                          className={`inline-block rounded-full px-2 py-0.5 text-xs font-bold tabular-nums ${scorePillClass(
                            s.churn_score
                          )}`}
                        >
                          {Math.round(s.churn_score)}
                        </span>
                      </td>
                    </tr>
                    {expanded && (
                      <tr className="border-b border-overlay/[0.04] bg-overlay/[0.01]">
                        <td colSpan={11} className="px-6 py-4">
                          <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
                            {/* Score component breakdown */}
                            <div className="flex-1 space-y-2.5">
                              <p className="text-xs font-medium uppercase tracking-wide text-content-muted">
                                Churn score {Math.round(s.churn_score)} — how it breaks down
                              </p>
                              {COMPONENT_ORDER.map(({ key, label }) => {
                                const raw = s.score_components[key];
                                const weight = weights ? weights[key] : 0;
                                const contribution = raw * weight;
                                return (
                                  <div key={key}>
                                    <div className="mb-0.5 flex items-center justify-between text-xs">
                                      <span className="text-content-secondary">{label}</span>
                                      <span className="tabular-nums text-content-muted">
                                        {raw.toFixed(0)} × {weight.toFixed(2)} = {contribution.toFixed(1)}
                                      </span>
                                    </div>
                                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-overlay/[0.06]">
                                      <div
                                        className="h-full rounded-full bg-purple-400"
                                        style={{ width: `${Math.max(0, Math.min(raw, 100))}%` }}
                                      />
                                    </div>
                                  </div>
                                );
                              })}
                              <p className="pt-1 text-xs text-content-faint">
                                {s.unpriced_count > 0
                                  ? `${s.unpriced_count} card${s.unpriced_count !== 1 ? "s" : ""} have no catalog price and are excluded from value math.`
                                  : "All available cards are priced from the catalog."}
                              </p>
                            </div>

                            {/* Actions */}
                            <div className="flex shrink-0 gap-2">
                              <button
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onViewSections([s.section]);
                                }}
                                className="flex items-center gap-1 rounded bg-blue-500/10 px-3 py-1.5 text-xs font-medium text-blue-400 transition-colors hover:bg-blue-500/20"
                              >
                                <ExternalLink size={12} />
                                View in Inventory
                              </button>
                              <button
                                onClick={(e) => {
                                  e.stopPropagation();
                                  churn.setPendingDump([s]);
                                }}
                                disabled={s.available === 0 || churn.actionLoading}
                                className="flex items-center gap-1 rounded bg-red-500/10 px-3 py-1.5 text-xs font-medium text-red-400 transition-colors hover:bg-red-500/20 disabled:opacity-50"
                              >
                                <Trash2 size={12} />
                                Dump section…
                              </button>
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Dump confirmation modal */}
      {dumpTarget && dumpTarget.length > 0 && (
        <DumpConfirmModal
          targets={dumpTarget}
          actionLoading={churn.actionLoading}
          onCancel={() => churn.setPendingDump(null)}
          onConfirm={() => churn.executeDump(dumpTarget.map((s) => s.section))}
        />
      )}
    </div>
  );
}
