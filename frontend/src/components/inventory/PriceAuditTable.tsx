import type { PriceAuditItem } from "@/types";
import { useVirtualizer } from "@tanstack/react-virtual";
import { AlertTriangle, ArrowDown, ArrowUp, ArrowUpDown, EyeOff, Loader2, TrendingDown } from "lucide-react";
import { useRef } from "react";
import { PriceAuditRow } from "./PriceAuditRow";

type SortKey = "title" | "ebay_price" | "market_price" | "target_price" | "difference";

interface Props {
  filteredItems: PriceAuditItem[];
  stats: { flagged: number; opportunity: number };
  selected: Set<string>;
  toggleSelect: (itemId: string) => void;
  toggleSelectAll: () => void;
  selectableFlagged: PriceAuditItem[];
  sortKey: SortKey | null;
  sortDir: "asc" | "desc";
  handleSort: (key: SortKey) => void;
  updateStatuses: Map<string, "queued" | "processing">;
  updateProgress: { done: number; total: number } | null;
  isQueueActive: boolean;
  onUpdate: (itemIds: string[]) => void;
  onEnqueueUpdate: (itemIds: string[]) => void;
  onHide: (itemIds: string[]) => void;
  onEdit: (item: PriceAuditItem) => void;
}

const GRID_COLS = "28px 48px 1fr 85px 85px 85px 90px 56px 32px 32px 32px";

export function PriceAuditTable({
  filteredItems,
  stats,
  selected,
  toggleSelect,
  toggleSelectAll,
  selectableFlagged,
  sortKey,
  sortDir,
  handleSort,
  updateStatuses,
  updateProgress,
  isQueueActive,
  onUpdate,
  onEnqueueUpdate,
  onHide,
  onEdit,
}: Props) {
  const scrollRef = useRef<HTMLDivElement>(null);

  const virtualizer = useVirtualizer({
    count: filteredItems.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 64,
    overscan: 12,
  });

  const SortIcon = ({ col }: { col: SortKey }) => {
    if (sortKey !== col) return <ArrowUpDown size={10} className="text-content-faint" />;
    return sortDir === "asc" ? (
      <ArrowUp size={10} className="text-accent" />
    ) : (
      <ArrowDown size={10} className="text-accent" />
    );
  };

  const SortHeader = ({ col, label, align }: { col: SortKey; label: string; align?: string }) => (
    <button
      onClick={() => handleSort(col)}
      className={`flex items-center gap-1 px-3 py-2.5 text-[10px] font-semibold uppercase tracking-wider text-content-muted transition-colors hover:text-content-secondary ${align === "right" ? "ml-auto flex-row-reverse" : ""}`}
    >
      {label}
      <SortIcon col={col} />
    </button>
  );

  return (
    <>
      {/* Bulk actions toolbar */}
      <div className="overflow-hidden rounded-xl border border-overlay/[0.07] bg-overlay/[0.03] shadow-panel backdrop-blur-md">
        <div className="h-0.5 bg-gradient-to-r from-yellow-500 to-accent" />
        <div className="flex flex-col gap-2 px-3 py-2.5 md:flex-row md:items-center md:gap-4 md:px-4">
          <div className="flex min-w-0 flex-1 items-center gap-3 md:gap-5">
            <div>
              <p className="text-[10px] font-medium text-content-muted">Flagged</p>
              <p className="font-mono text-base font-bold tabular-nums text-yellow-500 md:text-lg">{stats.flagged}</p>
            </div>
            <div className="hidden h-8 w-px bg-border md:block" />
            <div>
              <p className="text-[10px] font-medium text-content-muted">Opportunity</p>
              <p className="font-mono text-base font-bold tabular-nums text-amber-400 md:text-lg">
                ${stats.opportunity.toFixed(2)}
              </p>
            </div>
            {selected.size > 0 && (
              <>
                <div className="hidden h-8 w-px bg-border md:block" />
                <div>
                  <p className="text-[10px] font-medium text-content-muted">Selected</p>
                  <p className="font-mono text-base font-bold tabular-nums text-accent md:text-lg">{selected.size}</p>
                </div>
              </>
            )}
            {isQueueActive && updateProgress && (
              <>
                <div className="hidden h-8 w-px bg-border md:block" />
                <div className="flex items-center gap-1.5">
                  <Loader2 size={14} className="animate-spin text-accent" />
                  <div>
                    <p className="text-[10px] font-medium text-content-muted">Updating</p>
                    <p className="font-mono text-base font-bold tabular-nums text-accent md:text-lg">
                      {updateProgress.done}/{updateProgress.total}
                    </p>
                  </div>
                </div>
              </>
            )}
          </div>
          <div className="flex flex-shrink-0 items-center gap-2">
            <button
              onClick={() => onHide(Array.from(selected))}
              disabled={selected.size === 0}
              className="btn-secondary px-3 py-1.5 text-xs"
              title="Hide selected listings from audit"
            >
              <EyeOff size={13} />
              Hide Selected
            </button>
            <div className="mx-0.5 h-6 w-px bg-border" />
            <button
              onClick={() => onUpdate(Array.from(selected))}
              disabled={selected.size === 0}
              className="btn-secondary px-3 py-1.5 text-xs"
              title="Update selected listings to target prices"
            >
              <TrendingDown size={13} />
              Update Selected
            </button>
            <div className="mx-0.5 h-6 w-px bg-border" />
            <button
              onClick={() => onUpdate(selectableFlagged.map((i) => i.item_id))}
              disabled={selectableFlagged.length === 0}
              className="inline-flex items-center gap-1.5 rounded-lg bg-yellow-600 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-yellow-500 disabled:opacity-50"
              title="Update all flagged listings currently shown to target prices"
            >
              <AlertTriangle size={13} />
              Update All ({selectableFlagged.length})
            </button>
          </div>
        </div>
      </div>

      <div className="mt-3 overflow-x-auto rounded-xl border border-border bg-surface">
        {/* Table header */}
        <div
          className="grid min-w-[720px] items-center border-b border-border"
          style={{ gridTemplateColumns: GRID_COLS }}
        >
          <div className="flex items-center justify-center px-1 py-2.5">
            <input
              type="checkbox"
              checked={selectableFlagged.length > 0 && selectableFlagged.every((i) => selected.has(i.item_id))}
              onChange={toggleSelectAll}
              className="accent-accent"
            />
          </div>
          <div />
          <SortHeader col="title" label="Card" />
          <SortHeader col="ebay_price" label="eBay" align="right" />
          <SortHeader col="market_price" label="Market" align="right" />
          <SortHeader col="target_price" label="Target" align="right" />
          <SortHeader col="difference" label="Diff" />
          <div />
          <div />
          <div />
          <div />
        </div>

        {/* Virtual rows */}
        <div
          ref={scrollRef}
          className="min-w-[720px] overflow-auto"
          style={{ maxHeight: "calc(100dvh - 440px)", minHeight: 200 }}
        >
          <div
            style={{
              height: virtualizer.getTotalSize(),
              position: "relative",
            }}
          >
            {virtualizer.getVirtualItems().map((vRow) => {
              const item = filteredItems[vRow.index];
              return (
                <PriceAuditRow
                  key={`${item.item_id}-${item.sku}`}
                  item={item}
                  isSelected={selected.has(item.item_id)}
                  queueStatus={updateStatuses.get(item.item_id)}
                  gridCols={GRID_COLS}
                  style={{
                    position: "absolute",
                    top: 0,
                    left: 0,
                    width: "100%",
                    transform: `translateY(${vRow.start}px)`,
                  }}
                  measureRef={virtualizer.measureElement}
                  dataIndex={vRow.index}
                  onToggleSelect={toggleSelect}
                  onEnqueueUpdate={onEnqueueUpdate}
                  onHide={onHide}
                  onEdit={onEdit}
                />
              );
            })}
          </div>
        </div>

        {/* Footer */}
        <div className="border-t border-border px-4 py-2">
          <p className="text-xs text-content-faint">
            {filteredItems.length.toLocaleString()} listing{filteredItems.length !== 1 ? "s" : ""}
            {selected.size > 0 && ` · ${selected.size} selected`}
          </p>
        </div>
      </div>
    </>
  );
}
