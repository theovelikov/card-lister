import Select from "@/components/ui/Select";
import type { SortDir } from "@/hooks/useListSort";
import type { InventoryStats, LocalFilter, LocalSortKey } from "@/types";
import { HelpCircle, Loader2, Package, Search, SlidersHorizontal, X } from "lucide-react";
import { useState } from "react";

interface InventoryToolbarProps {
  filter: LocalFilter;
  setFilter: (f: LocalFilter) => void;
  setSortKey: (k: LocalSortKey | null) => void;
  setSortDir: (d: SortDir) => void;
  storageGroups: string[];
  storageGroupsSelected: string[];
  setStorageGroupsSelected: (v: string[]) => void;
  supertypeFilter: string | null;
  setSupertypeFilter: (v: string | null) => void;
  search: string;
  setSearch: (v: string) => void;
  stats: InventoryStats | null;
  repairing: boolean;
  importing: boolean;
  repairAction: "idle" | "confirming" | "queueing-relist";
  onRepairPreview: () => void;
}

export function InventoryToolbar({
  filter,
  setFilter,
  setSortKey,
  setSortDir,
  storageGroups,
  storageGroupsSelected,
  setStorageGroupsSelected,
  supertypeFilter,
  setSupertypeFilter,
  search,
  setSearch,
  stats,
  repairing,
  importing,
  repairAction,
  onRepairPreview,
}: InventoryToolbarProps) {
  // At 390px this toolbar wrapped to ~5 rows (~220px) before any inventory was
  // visible. Keep search reachable and collapse the rest behind a toggle;
  // desktop is unchanged.
  const [filtersOpen, setFiltersOpen] = useState(false);
  const activeFilterCount = (filter !== "available" ? 1 : 0) + storageGroupsSelected.length + (supertypeFilter ? 1 : 0);

  return (
    <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
      <div className="relative w-full md:hidden">
        <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-content-muted" />
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Filter by title, card, set, SKU, or location..."
          className="input-field w-full py-1.5 pl-8 pr-8 text-xs sm:w-64"
        />
        {search && (
          <button
            onClick={() => setSearch("")}
            className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-content-muted hover:text-content-secondary"
          >
            <X size={12} />
          </button>
        )}
      </div>
      <button
        onClick={() => setFiltersOpen((v) => !v)}
        className="flex min-h-11 w-full items-center justify-center gap-2 rounded-lg border border-border px-3 text-sm font-medium text-content-secondary md:hidden"
      >
        <SlidersHorizontal size={14} />
        Filters
        {activeFilterCount > 0 && (
          <span className="rounded bg-accent/15 px-1.5 py-0.5 text-xs font-semibold text-accent">
            {activeFilterCount}
          </span>
        )}
      </button>
      <div className={`${filtersOpen ? "flex" : "hidden"} min-w-0 flex-wrap items-center gap-3 md:flex`}>
        <div className="flex flex-wrap gap-1">
          {[
            { key: "available" as const, label: "Available", count: stats?.available ?? 0 },
            { key: "sold" as const, label: "Sold", count: stats?.sold ?? 0 },
            { key: "shipped" as const, label: "Shipped", count: stats?.shipped ?? 0 },
            { key: "ended" as const, label: "Ended", count: stats?.ended ?? 0 },
            { key: "all" as const, label: "All", count: stats?.total ?? 0 },
          ].map(({ key, label, count }) => (
            <button
              key={key}
              onClick={() => {
                setFilter(key);
                if (key === "shipped" || key === "sold") {
                  setSortKey("sold_at");
                  setSortDir("desc");
                }
              }}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                filter === key ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
              }`}
            >
              {label}
              {count > 0 && <span className="ml-1.5 font-mono text-[10px] opacity-70">{count}</span>}
            </button>
          ))}
        </div>
        <div className="min-w-48">
          <Select
            isMulti
            value={storageGroupsSelected}
            onChange={setStorageGroupsSelected}
            options={storageGroups.map((g) => ({ label: g, value: g }))}
            placeholder="All locations"
            compact
          />
        </div>
        <div className="min-w-36">
          <Select
            value={supertypeFilter}
            onChange={setSupertypeFilter}
            options={[
              { label: "Pokémon", value: "Pokémon" },
              { label: "Trainer", value: "Trainer" },
              { label: "Energy", value: "Energy" },
            ]}
            placeholder="Card type"
            compact
            isClearable
          />
        </div>
        <div className="relative hidden sm:w-auto md:relative md:block">
          <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-content-muted" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter by title, card, set, SKU, or location..."
            className="input-field w-full py-1.5 pl-8 pr-8 text-xs sm:w-64"
          />
          {search && (
            <button
              onClick={() => setSearch("")}
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-content-muted hover:text-content-secondary"
            >
              <X size={12} />
            </button>
          )}
        </div>
      </div>
      <div className={`${filtersOpen ? "flex" : "hidden"} items-center gap-2 md:flex`}>
        <div className="group relative flex items-center">
          <button
            onClick={onRepairPreview}
            disabled={repairing || importing || repairAction !== "idle"}
            className="inline-flex flex-shrink-0 items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
          >
            {repairing ? <Loader2 size={12} className="animate-spin" /> : <Package size={12} />}
            {repairing ? "Opening..." : "Repair Orphans"}
          </button>
          <div className="ml-1">
            <HelpCircle size={13} className="peer cursor-help text-content-muted" />
            <div className="pointer-events-none absolute right-0 top-full z-50 mt-1.5 hidden w-56 rounded-lg border border-border bg-surface p-2.5 text-xs leading-relaxed text-content-secondary opacity-0 shadow-lg transition-opacity peer-hover:opacity-100 md:block">
              Opens the last nightly audit. Ended listings can be queued for a fee-safe relist without changing local
              inventory.
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
