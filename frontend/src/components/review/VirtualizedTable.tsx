import type { SelectOption } from "@/components/ui/Select";
import type { Action } from "@/hooks/useAppState";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { warmCardImages } from "@/lib/cardImage";
import type { DisplayRow, SortDir, SortKey } from "@/pages/reviewUtils";
import type { CardEntry, EbayPriceResult } from "@/types";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp, ArrowUpDown, Calendar, X } from "lucide-react";
import { memo, useCallback, useEffect, useRef } from "react";
import { BulkActionsToolbar } from "./BulkActionsToolbar";
import { MobileReviewCard } from "./MobileReviewCard";
import { TableRow } from "./TableRow";

export const VirtualizedTable = memo(function VirtualizedTable({
  rows,
  selectedCardIds,
  sidebarCardId,
  ebayPrices,
  fetchingEbay,
  publishingCardIds,
  cardkingdomQueuedIds,
  conditionOptions,
  dispatch,
  floorPrice,
  titleTemplate,
  setSidebarCardId,
  fetchEbayPrice,
  openPopoverCardId,
  setOpenPopoverCardId,
  tdClass,
  thClass,
  defaultCondition,
  defaultFinish,
  chaosSortEnabled,
  allSelected,
  filteredCardIds,
  selectedCount,
  selectedCards,
  handleSort,
  sortKey,
  sortDir,
  sessionLanguage,
  onRescan,
  onSwapSides,
  swapEligibleCount,
  isSwapping,
  rescanStatuses,
  activeRescanCount,
  queuedRescanCount,
  rescanEligibleCount,
}: {
  rows: DisplayRow[];
  selectedCardIds: Set<string>;
  sidebarCardId: string | null;
  ebayPrices: Record<string, EbayPriceResult>;
  fetchingEbay: Set<string>;
  publishingCardIds: Set<string>;
  /** Entry ids waiting on the Card Kingdom buylist queue — spoken for, not listable elsewhere. */
  cardkingdomQueuedIds: Set<string>;
  conditionOptions: SelectOption[];
  dispatch: React.Dispatch<Action>;
  floorPrice: number;
  titleTemplate: string;
  setSidebarCardId: (id: string | null) => void;
  fetchEbayPrice: (card: CardEntry) => void;
  openPopoverCardId: string | null;
  setOpenPopoverCardId: (id: string | null) => void;
  tdClass: string;
  thClass: string;
  defaultCondition: string;
  defaultFinish: string;
  chaosSortEnabled: boolean;
  allSelected: boolean;
  filteredCardIds: string[];
  selectedCount: number;
  selectedCards: CardEntry[];
  handleSort: (key: SortKey) => void;
  sortKey: SortKey | null;
  sortDir: SortDir;
  sessionLanguage: string;
  onRescan: () => void;
  onSwapSides: () => void;
  swapEligibleCount: number;
  isSwapping: boolean;
  rescanStatuses: Map<string, "queued" | "active">;
  activeRescanCount: number;
  queuedRescanCount: number;
  rescanEligibleCount: number;
}) {
  const parentRef = useRef<HTMLDivElement>(null);
  // Phones get a card list instead of the table — see MobileReviewCard for why
  // the table cannot be made to fit. Cards are roughly 2.5x the height of a
  // table row, so the virtualizer needs a matching estimate or it renders a
  // wildly wrong window on first paint.
  const isMobile = !useMediaQuery("(min-width: 768px)");
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => (isMobile ? 186 : 85),
    // Modest overscan: image prefetch is handled by warming the disk cache (see
    // the warm effect below), so we don't need a large overscan window — which
    // would re-measure many rows per scroll frame and make scrolling fall behind.
    overscan: 6,
    measureElement: (el) => el.getBoundingClientRect().height,
    getItemKey: (index) => rows[index]?.representative.id ?? index,
  });

  // Pre-warm the backend disk cache with every match thumbnail in the table, so
  // scrolling never waits on a cold CDN fetch. Only URLs not warmed before are
  // sent; the backend skips anything already cached.
  const warmedRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const fresh: string[] = [];
    for (const r of rows) {
      const url = r.representative.result?.top_match?.card?.image_url_small;
      if (url && !warmedRef.current.has(url)) {
        warmedRef.current.add(url);
        fresh.push(url);
      }
    }
    if (fresh.length) warmCardImages(fresh);
  }, [rows]);

  useEffect(() => {
    if (!sidebarCardId) return;
    const idx = rows.findIndex((r) => r.representative.id === sidebarCardId);
    if (idx < 0) return;
    // Bring the row into the virtual window, then let the browser handle
    // precise scroll positioning (which respects the sticky header).
    virtualizer.scrollToIndex(idx, { align: "auto" });
    requestAnimationFrame(() => {
      parentRef.current?.querySelector(`tr[data-card-id="${sidebarCardId}"]`)?.scrollIntoView({ block: "nearest" });
    });
  }, [sidebarCardId, rows, virtualizer]);

  const lastSelectedIndex = useRef<number | null>(null);
  const lastSelectedAction = useRef<"SELECT_IDS" | "DESELECT_IDS">("SELECT_IDS");

  const handleRowSelect = useCallback(
    (rowIndex: number, shiftKey: boolean) => {
      const row = rows[rowIndex];
      if (!row) return;

      const rowSelected = row.cardIds.every((id) => selectedCardIds.has(id));

      if (shiftKey && lastSelectedIndex.current !== null) {
        const start = Math.min(lastSelectedIndex.current, rowIndex);
        const end = Math.max(lastSelectedIndex.current, rowIndex);
        const rangeIds = rows.slice(start, end + 1).flatMap((r) => r.cardIds);
        dispatch({ type: lastSelectedAction.current, ids: rangeIds });
      } else {
        const action = rowSelected ? "DESELECT_IDS" : "SELECT_IDS";
        lastSelectedAction.current = action;
        dispatch({ type: action, ids: row.cardIds });
      }

      lastSelectedIndex.current = rowIndex;
    },
    [rows, selectedCardIds, dispatch]
  );

  const SortIcon = ({ col }: { col: SortKey }) => {
    if (sortKey !== col) return <ArrowUpDown size={12} className="text-content-faint" />;
    return sortDir === "asc" ? (
      <ArrowUp size={12} className="text-accent" />
    ) : (
      <ArrowDown size={12} className="text-accent" />
    );
  };

  // One per <col> below, including the trailing actions column. Previously 10
  // against 11 columns, so the bulk toolbar's colSpan left the last column out.
  const colCount = 11;

  const virtualRows = virtualizer.getVirtualItems();

  const rowPropsFor = (index: number) => {
    const row = rows[index];
    if (!row) return null;
    const card = row.representative;
    const rescanStatus = row.cardIds.some((id) => rescanStatuses.get(id) === "active")
      ? ("active" as const)
      : row.cardIds.some((id) => rescanStatuses.get(id) === "queued")
        ? ("queued" as const)
        : undefined;
    return {
      key: card.id,
      card,
      cardIds: row.cardIds,
      isSelected: row.cardIds.every((id) => selectedCardIds.has(id)),
      isSidebarOpen: sidebarCardId === card.id,
      ebay: ebayPrices[card.id],
      isFetchingEbay: fetchingEbay.has(card.id),
      conditionOptions,
      dispatch,
      floorPrice,
      titleTemplate,
      setSidebarCardId,
      fetchEbayPrice,
      openPopoverCardId,
      setOpenPopoverCardId,
      tdClass,
      defaultCondition,
      defaultFinish,
      showQuantity: false,
      displayQuantity: row.quantity,
      isCardPublishing: publishingCardIds.has(card.id),
      isCardkingdomQueued: row.cardIds.some((id) => cardkingdomQueuedIds.has(id)),
      sessionLanguage,
      rowIndex: index,
      onRowSelect: handleRowSelect,
      rescanStatus,
    };
  };

  if (isMobile) {
    return (
      <div ref={parentRef} className="max-h-[calc(100dvh-13.5rem)] overflow-auto overscroll-contain">
        {/* Select-all is one 36px strip. The bulk toolbar underneath it used to
            sit here permanently as a row of greyed-out 21px icons — 44px of
            screen spent telling you what you couldn't do yet — so it now
            appears only once something is selected. */}
        <div className="sticky top-0 z-[5] bg-surface">
          <div className="flex items-center justify-between border-b border-border px-3">
            <label className="flex min-h-9 items-center gap-2.5 py-1 text-sm text-content-secondary">
              <input
                type="checkbox"
                checked={allSelected}
                onChange={() =>
                  allSelected
                    ? dispatch({ type: "DESELECT_ALL" })
                    : dispatch({ type: "SELECT_ALL", ids: filteredCardIds })
                }
                className="h-5 w-5 rounded border-border-input bg-transparent text-accent focus:ring-accent focus:ring-offset-surface"
              />
              Select all
            </label>
            {selectedCount > 0 && (
              <button
                onClick={() => dispatch({ type: "DESELECT_ALL" })}
                className="flex min-h-9 items-center gap-1 text-sm font-medium tabular-nums text-accent"
              >
                {selectedCount} selected <X size={14} />
              </button>
            )}
          </div>
          {selectedCount > 0 && (
            <BulkActionsToolbar
              selectedCount={selectedCount}
              selectedCards={selectedCards}
              dispatch={dispatch}
              conditionOptions={conditionOptions}
              chaosSortEnabled={chaosSortEnabled}
              floorPrice={floorPrice}
              onRescan={onRescan}
              onSwapSides={onSwapSides}
              swapEligibleCount={swapEligibleCount}
              isSwapping={isSwapping}
              activeRescanCount={activeRescanCount}
              queuedRescanCount={queuedRescanCount}
              rescanEligibleCount={rescanEligibleCount}
            />
          )}
        </div>

        <div className="relative px-2 pt-2" style={{ height: virtualizer.getTotalSize() }}>
          {virtualRows.map((virtualRow) => {
            const props = rowPropsFor(virtualRow.index);
            if (!props) return null;
            const { key, ...rest } = props;
            return (
              <div
                key={key}
                data-index={virtualRow.index}
                ref={virtualizer.measureElement}
                className="absolute inset-x-2 top-0 pb-2"
                style={{ transform: `translateY(${virtualRow.start}px)` }}
              >
                <MobileReviewCard {...rest} />
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div ref={parentRef} className="max-h-[calc(100dvh-280px)] scroll-pt-20 overflow-auto">
      <table className="w-full text-sm" style={{ tableLayout: "fixed" }}>
        <colgroup>
          <col style={{ width: 28 }} />
          <col style={{ width: 72 }} />
          <col />
          <col style={{ width: 95 }} />
          <col className="hidden md:table-column" style={{ width: 210 }} />
          <col className="hidden md:table-column" style={{ width: 85 }} />
          <col className="hidden md:table-column" style={{ width: 90 }} />
          <col style={{ width: 150 }} />
          <col className="hidden md:table-column" style={{ width: 75 }} />
          <col className="hidden md:table-column" style={{ width: 100 }} />
          <col style={{ width: 36 }} />
        </colgroup>
        <thead className="sticky top-0 z-[5]">
          {/* Bulk actions row */}
          <tr className="bg-surface">
            <th colSpan={colCount} className="p-0">
              <BulkActionsToolbar
                selectedCount={selectedCount}
                selectedCards={selectedCards}
                dispatch={dispatch}
                conditionOptions={conditionOptions}
                chaosSortEnabled={chaosSortEnabled}
                floorPrice={floorPrice}
                onRescan={onRescan}
                onSwapSides={onSwapSides}
                swapEligibleCount={swapEligibleCount}
                isSwapping={isSwapping}
                activeRescanCount={activeRescanCount}
                queuedRescanCount={queuedRescanCount}
                rescanEligibleCount={rescanEligibleCount}
              />
            </th>
          </tr>
          {/* Column headers */}
          <tr className="border-b border-border bg-surface">
            <th className="px-1 py-2">
              <input
                type="checkbox"
                checked={allSelected}
                onChange={() =>
                  allSelected
                    ? dispatch({ type: "DESELECT_ALL" })
                    : dispatch({ type: "SELECT_ALL", ids: filteredCardIds })
                }
                className="h-3.5 w-3.5 rounded border-border-input bg-transparent text-accent focus:ring-accent focus:ring-offset-surface"
              />
            </th>
            <th className="cursor-default px-2 py-2">
              <div
                className={`flex items-center gap-1 transition-opacity ${selectedCount > 0 ? "opacity-100" : "pointer-events-none opacity-0"}`}
              >
                <span className="cursor-default select-none whitespace-nowrap text-[11px] font-medium tabular-nums text-accent">
                  {selectedCount} sel
                </span>
                <button
                  onClick={() => dispatch({ type: "DESELECT_ALL" })}
                  className="rounded p-0.5 text-content-faint transition-colors hover:text-content-secondary"
                  title="Clear selection"
                  tabIndex={selectedCount > 0 ? 0 : -1}
                >
                  <X size={11} />
                </button>
              </div>
            </th>
            <th className={thClass} onClick={() => handleSort("name")}>
              <span className="flex items-center justify-center gap-1">
                Listing Title <SortIcon col="name" />
              </span>
            </th>
            <th className={thClass} onClick={() => handleSort("price")}>
              <span className="flex items-center justify-center gap-1">
                List $ <SortIcon col="price" />
              </span>
            </th>
            <th className={`${thClass} hidden md:table-cell`} onClick={() => handleSort("finish")}>
              <span className="flex items-center justify-center gap-1">
                Finish <SortIcon col="finish" />
              </span>
            </th>
            <th className={`${thClass} hidden md:table-cell`} onClick={() => handleSort("market_price")}>
              <span className="flex items-center justify-center gap-1">
                TCG Mkt <SortIcon col="market_price" />
              </span>
            </th>
            <th className={`${thClass} hidden md:table-cell`}>eBay</th>
            <th className={thClass} onClick={() => handleSort("condition")}>
              <span className="flex items-center justify-center gap-1">
                Cond <SortIcon col="condition" />
              </span>
            </th>
            <th className={`${thClass} hidden md:table-cell`} onClick={() => handleSort("confidence")}>
              <span className="flex items-center justify-center gap-1">
                Conf <SortIcon col="confidence" />
              </span>
            </th>
            <th className={`${thClass} hidden md:table-cell`} onClick={() => handleSort("scheduled")}>
              <span className="flex items-center justify-center gap-1">
                <Calendar size={12} className="text-content-muted" />
                Scheduled <SortIcon col="scheduled" />
              </span>
            </th>
            <th className="px-2 py-2.5" />
          </tr>
        </thead>
        <tbody className="select-none">
          {virtualizer.getVirtualItems().length > 0 && (
            <tr aria-hidden style={{ height: virtualizer.getVirtualItems()[0].start }}>
              <td />
            </tr>
          )}
          {virtualRows.map((virtualRow) => {
            const props = rowPropsFor(virtualRow.index);
            if (!props) return null;
            const { key, ...rest } = props;
            return <TableRow key={key} data-index={virtualRow.index} ref={virtualizer.measureElement} {...rest} />;
          })}
          {virtualizer.getVirtualItems().length > 0 &&
            (() => {
              const items = virtualizer.getVirtualItems();
              const last = items[items.length - 1];
              return (
                <tr
                  aria-hidden
                  style={{
                    height: virtualizer.getTotalSize() - (last.start + last.size),
                  }}
                >
                  <td />
                </tr>
              );
            })()}
        </tbody>
      </table>
    </div>
  );
});
