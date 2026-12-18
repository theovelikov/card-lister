import { PendingMovesPanel } from "@/components/inventory/PendingMovesPanel";
import FinishCorrectionModal from "@/components/tcgplayer/FinishCorrectionModal";
import { MoveToEbayModal } from "@/components/tcgplayer/MoveToEbayModal";
import TcgplayerInventoryRow from "@/components/tcgplayer/TcgplayerInventoryRow";
import Select from "@/components/ui/Select";
import { useTcgplayerInventory } from "@/hooks/useTcgplayerInventory";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckSquare,
  Download,
  ExternalLink,
  FilterX,
  Loader2,
  Package,
  Search,
  Send,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";

const STATUS_FILTERS = [
  { key: "all", label: "All" },
  { key: "available", label: "Available" },
  { key: "sold", label: "Sold" },
  { key: "pending", label: "Pending" },
] as const;

const SORT_OPTIONS = [
  { label: "Card name", value: "name" },
  { label: "Set", value: "set" },
  { label: "Storage location", value: "location" },
  { label: "Available qty", value: "available" },
  { label: "Sold qty", value: "sold" },
];

export default function TcgplayerInventoryView({
  refreshKey,
  initialSections,
}: { refreshKey?: number; initialSections?: string[] } = {}) {
  const inv = useTcgplayerInventory(refreshKey, initialSections);

  // 983 SKU rows, each with expandable location sub-rows, is far too much DOM
  // for a phone. Render a window and let the user extend it; the filters above
  // are the intended way to narrow the list.
  const [filtersOpen, setFiltersOpen] = useState(false);
  const ROW_PAGE = 150;
  const [rowLimit, setRowLimit] = useState(ROW_PAGE);
  useEffect(() => setRowLimit(ROW_PAGE), [inv.filtered.length]);
  const [moveOpen, setMoveOpen] = useState(false);
  const [pendingMovesKey, setPendingMovesKey] = useState(0);

  if (inv.loading && inv.listings.length === 0) {
    return (
      <div className="flex items-center justify-center py-20">
        <Loader2 className="animate-spin text-content-muted" size={24} />
      </div>
    );
  }

  if (inv.listings.length === 0 && inv.locationFilters.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-20 text-content-muted">
        <Package size={48} className="mb-4 opacity-40" />
        <p className="text-lg font-medium">No TCGPlayer inventory yet</p>
        <p className="mt-1 text-sm">
          Export cards to TCGPlayer with &quot;Record to inventory&quot; enabled to start tracking.
        </p>
      </div>
    );
  }

  return (
    <div>
      <PendingMovesPanel onChanged={inv.reload} refreshKey={pendingMovesKey} />

      {/* Stats bar */}
      {inv.stats && (
        <div className="mb-4 flex gap-6">
          {[
            { label: "Total Cards", value: inv.stats.total },
            { label: "Available", value: inv.stats.available },
            { label: "Sold", value: inv.stats.sold },
            { label: "SKUs", value: inv.listings.length },
          ].map(({ label, value }) => (
            <div key={label}>
              <p className="text-xs text-content-muted">{label}</p>
              <p className="text-lg font-semibold text-content-primary">{value}</p>
            </div>
          ))}
        </div>
      )}

      {/* Filters */}
      <div className="mb-4 space-y-3">
        {/* Status pills + clear-all */}
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex gap-1">
            {STATUS_FILTERS.map(({ key, label }) => (
              <button
                key={key}
                onClick={() => inv.handleStatusFilterChange(key)}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                  inv.statusFilter === key
                    ? "bg-purple-500/15 text-purple-400"
                    : "text-content-tertiary hover:text-content-primary"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          {inv.hasActiveFilters && (
            <button
              onClick={inv.clearAllFilters}
              className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-content-muted transition-colors hover:text-content-primary"
            >
              <FilterX size={13} />
              Clear filters
            </button>
          )}
        </div>

        {/* Selects + sort + search */}
        <button
          onClick={() => setFiltersOpen((v) => !v)}
          className="flex min-h-11 w-full items-center justify-center gap-2 rounded-lg border border-overlay/[0.08] px-3 text-sm font-medium text-content-secondary md:hidden"
        >
          <SlidersHorizontal size={14} />
          {filtersOpen ? "Hide filters" : "Filters"}
        </button>
        <div className={`${filtersOpen ? "flex" : "hidden"} flex-wrap items-center gap-3 md:flex`}>
          <div className={"w-full sm:w-44"}>
            <Select
              isMulti
              options={inv.sections.map((s) => ({ label: s, value: s }))}
              value={inv.locationFilters}
              onChange={(v) => inv.handleLocationFilterChange(v)}
              placeholder="All sections"
              isClearable
              isSearchable
              compact
            />
          </div>
          <div className={"w-full sm:w-44"}>
            <Select
              options={inv.sets.map((s) => ({ label: `${s.name} (${s.count})`, value: s.name }))}
              value={inv.setFilter || null}
              onChange={(v) => inv.handleSetFilterChange(v)}
              placeholder="All sets"
              isClearable
              isSearchable
              compact
            />
          </div>
          <div className={"w-full sm:w-36"}>
            <Select
              options={inv.conditions.map((c) => ({ label: c, value: c }))}
              value={inv.conditionFilter || null}
              onChange={(v) => inv.handleConditionFilterChange(v)}
              placeholder="Any condition"
              isClearable
              isSearchable
              compact
            />
          </div>
          <div className={"w-full sm:w-40"}>
            <Select
              options={inv.finishes.map((f) => ({ label: f, value: f }))}
              value={inv.finishFilter || null}
              onChange={(v) => inv.handleFinishFilterChange(v)}
              placeholder="Any finish"
              isClearable
              isSearchable
              compact
            />
          </div>
          <div className="flex items-center gap-1">
            <div className={"w-full sm:w-44"}>
              <Select
                options={SORT_OPTIONS}
                value={inv.sortKey}
                onChange={(v) => inv.handleSortChange(v as typeof inv.sortKey)}
                placeholder="Sort by…"
                isSearchable={false}
                compact
              />
            </div>
            <button
              onClick={() => inv.setSortDir(inv.sortDir === "asc" ? "desc" : "asc")}
              title={inv.sortDir === "asc" ? "Ascending" : "Descending"}
              className="flex h-[30px] w-[30px] items-center justify-center rounded-md border border-border text-content-muted transition-colors hover:text-content-primary"
            >
              {inv.sortDir === "asc" ? <ArrowUp size={14} /> : <ArrowDown size={14} />}
            </button>
          </div>
          <div className="relative max-w-md flex-1">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
            <input
              type="text"
              value={inv.search}
              onChange={(e) => inv.setSearch(e.target.value)}
              placeholder="Search by name, set, number, or SKU..."
              className="w-full rounded-lg border border-overlay/[0.08] bg-elevated py-2 pl-9 pr-8 text-sm text-content-primary placeholder:text-content-muted focus:border-purple-500/40 focus:outline-none"
            />
            {inv.search && (
              <button
                onClick={() => inv.setSearch("")}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-content-muted hover:text-content-primary"
              >
                <X size={14} />
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Whole-set actions: move the entire filtered set to eBay, or remove it. */}
      {inv.setFilter && inv.setAvailableIds.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border border-blue-500/20 bg-blue-500/5 px-4 py-2">
          <span className="text-sm text-content-primary">
            {inv.setAvailableIds.length} available card{inv.setAvailableIds.length !== 1 ? "s" : ""} in{" "}
            <span className="font-medium">{inv.setFilter}</span>
          </span>
          <button
            onClick={() => {
              inv.setSelectedIds(new Set(inv.setAvailableIds));
              setMoveOpen(true);
            }}
            disabled={inv.actionLoading}
            className="ml-auto flex items-center gap-1 rounded bg-blue-500/10 px-3 py-1 text-xs font-medium text-blue-400 transition-colors hover:bg-blue-500/20 disabled:opacity-50"
          >
            <Send size={12} />
            Move all {inv.setAvailableIds.length} to eBay
          </button>
          <button
            onClick={inv.handleRemoveSet}
            disabled={inv.actionLoading}
            className="flex items-center gap-1 rounded bg-red-500/10 px-3 py-1 text-xs font-medium text-red-400 transition-colors hover:bg-red-500/20 disabled:opacity-50"
          >
            <Trash2 size={12} />
            Remove all
          </button>
        </div>
      )}

      {/* Selection toolbar */}
      {inv.selectedIds.size > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-purple-500/20 bg-purple-500/5 px-4 py-2">
          <span className="text-sm font-medium text-content-primary">{inv.selectedIds.size} selected</span>
          <button
            onClick={() => inv.setShowFinishModal(true)}
            disabled={inv.actionLoading}
            className="rounded bg-purple-500/10 px-3 py-1 text-xs font-medium text-purple-400 transition-colors hover:bg-purple-500/20 disabled:opacity-50"
          >
            Change Finish
          </button>
          <button
            onClick={() => setMoveOpen(true)}
            disabled={inv.actionLoading}
            className="flex items-center gap-1 rounded bg-blue-500/10 px-3 py-1 text-xs font-medium text-blue-400 transition-colors hover:bg-blue-500/20 disabled:opacity-50"
          >
            <Send size={12} />
            Move to eBay
          </button>
          <button
            onClick={inv.handleBulkRemove}
            disabled={inv.actionLoading}
            className="flex items-center gap-1 rounded bg-red-500/10 px-3 py-1 text-xs font-medium text-red-400 transition-colors hover:bg-red-500/20 disabled:opacity-50"
          >
            <Trash2 size={12} />
            Remove
          </button>
          <button
            onClick={() => inv.setSelectedIds(new Set())}
            className="ml-auto text-xs text-content-muted hover:text-content-primary"
          >
            Clear
          </button>
        </div>
      )}

      {/* CSV download banner */}
      {inv.pendingCsv && (
        <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-green-500/20 bg-green-500/5 px-4 py-2">
          <span className="text-sm text-green-400">{inv.pendingCsv.label}</span>
          <button
            onClick={inv.handleDownloadCsv}
            className="flex items-center gap-1 rounded bg-green-500/10 px-3 py-1 text-xs font-medium text-green-400 transition-colors hover:bg-green-500/20"
          >
            <Download size={12} />
            Download Correction CSV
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
            onClick={() => inv.setPendingCsv(null)}
            className="ml-auto text-content-muted hover:text-content-primary"
          >
            <X size={14} />
          </button>
        </div>
      )}

      {/* Results + select-all-filtered */}
      <div className="mb-2 flex items-center gap-3 text-xs text-content-muted">
        <span>
          {inv.filtered.length} of {inv.listings.length} SKUs
          {inv.selectableCount > 0 && ` · ${inv.selectableCount} card${inv.selectableCount !== 1 ? "s" : ""} available`}
        </span>
        {inv.selectableCount > 0 && !inv.allSelected && (
          <button
            onClick={inv.selectAllFiltered}
            className="flex items-center gap-1 font-medium text-purple-400 transition-colors hover:text-purple-300"
          >
            <CheckSquare size={12} />
            Select all {inv.selectableCount} filtered
          </button>
        )}
      </div>

      {/* Table */}
      <div className="overflow-x-auto rounded-lg border border-overlay/[0.06] bg-surface">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-overlay/[0.06] text-left text-xs text-content-muted">
              <th className="w-11 px-2 py-2 md:w-8 md:px-3">
                <label className="flex h-11 w-8 items-center justify-center md:h-auto md:w-auto">
                  <span className="sr-only">Select all</span>
                  <input
                    type="checkbox"
                    checked={inv.allSelected}
                    onChange={inv.toggleSelectAll}
                    className="h-5 w-5 accent-purple-500 md:h-auto md:w-auto"
                  />
                </label>
              </th>
              <th className="hidden w-8 px-3 py-2 md:table-cell" />
              <th
                className="cursor-pointer px-3 py-2 hover:text-content-primary"
                onClick={() => inv.handleSort("name")}
              >
                Card {inv.sortKey === "name" && (inv.sortDir === "asc" ? "↑" : "↓")}
              </th>
              <th
                className="hidden cursor-pointer px-3 py-2 hover:text-content-primary md:table-cell"
                onClick={() => inv.handleSort("set")}
              >
                Set {inv.sortKey === "set" && (inv.sortDir === "asc" ? "↑" : "↓")}
              </th>
              <th className="hidden px-3 py-2 md:table-cell">Condition</th>
              <th className="hidden px-3 py-2 md:table-cell">SKU ID</th>
              <th
                className="cursor-pointer px-2 py-2 text-right hover:text-content-primary md:px-3"
                onClick={() => inv.handleSort("available")}
              >
                Available {inv.sortKey === "available" && (inv.sortDir === "asc" ? "↑" : "↓")}
              </th>
              <th
                className="hidden cursor-pointer px-3 py-2 text-right hover:text-content-primary md:table-cell"
                onClick={() => inv.handleSort("sold")}
              >
                Sold {inv.sortKey === "sold" && (inv.sortDir === "asc" ? "↑" : "↓")}
              </th>
            </tr>
          </thead>
          <tbody>
            {inv.filtered.length === 0 && (
              <tr>
                <td colSpan={8} className="px-3 py-10 text-center text-sm text-content-muted">
                  No cards match your filters.
                  {inv.hasActiveFilters && (
                    <button
                      onClick={inv.clearAllFilters}
                      className="ml-1.5 font-medium text-purple-400 hover:text-purple-300"
                    >
                      Clear filters
                    </button>
                  )}
                </td>
              </tr>
            )}
            {inv.filtered.slice(0, rowLimit).map((listing) => {
              const key = listing.tcgplayer_sku_id;
              const expanded = inv.expandedIds.has(key);
              return (
                <TcgplayerInventoryRow
                  key={key}
                  listing={listing}
                  expanded={expanded}
                  selectedIds={inv.selectedIds}
                  onToggle={() => inv.toggleExpand(key)}
                  onToggleSelectSku={() => inv.toggleSelectSku(listing)}
                  onToggleSelectLocation={inv.toggleSelectLocation}
                  onMarkSold={inv.handleMarkSold}
                  onMarkAvailable={inv.handleMarkAvailable}
                />
              );
            })}
          </tbody>
        </table>
        {inv.filtered.length > rowLimit && (
          <div className="border-t border-overlay/[0.06] p-3 text-center">
            <button
              onClick={() => setRowLimit((n) => n + ROW_PAGE)}
              className="min-h-11 rounded-lg border border-border px-4 text-sm font-medium text-content-secondary hover:bg-elevated"
            >
              Show more ({(inv.filtered.length - rowLimit).toLocaleString()} remaining)
            </button>
          </div>
        )}
      </div>

      {/* Removal confirmation modal */}
      {inv.pendingRemoveIds && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
          <div className="w-full max-w-md rounded-xl border border-border bg-surface p-6 shadow-dropdown">
            <div className="mb-4 flex items-center gap-3">
              <AlertTriangle size={24} className="shrink-0 text-yellow-500" />
              <h3 className="text-content text-lg font-semibold">Confirm removal</h3>
            </div>
            <p className="mb-6 text-sm text-content-muted">
              Remove {inv.pendingRemoveIds.length} card{inv.pendingRemoveIds.length !== 1 ? "s" : ""} from local
              inventory and generate removal CSV?
            </p>
            <div className="flex justify-end gap-3">
              <button
                onClick={() => inv.setPendingRemoveIds(null)}
                className="text-content hover:bg-surface-hover rounded-lg border border-border px-4 py-2 text-sm font-medium transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={() => inv.executeBulkRemove(inv.pendingRemoveIds ?? [])}
                className="rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-red-700"
              >
                Remove
              </button>
            </div>
          </div>
        </div>
      )}

      {inv.showFinishModal && (
        <FinishCorrectionModal
          selectedIds={[...inv.selectedIds]}
          listings={inv.listings}
          onClose={() => inv.setShowFinishModal(false)}
          onComplete={inv.handleFinishComplete}
        />
      )}

      {moveOpen && (
        <MoveToEbayModal
          selectedLocationIds={inv.selectedIds}
          listings={inv.listings}
          onClose={() => setMoveOpen(false)}
          onComplete={() => {
            setMoveOpen(false);
            inv.setSelectedIds(new Set());
            inv.reload();
            setPendingMovesKey((k) => k + 1);
          }}
        />
      )}
    </div>
  );
}
