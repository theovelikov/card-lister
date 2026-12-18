import { ZoomThumb } from "@/components/review/ZoomThumb";
import type { SortDir } from "@/hooks/useListSort";
import type { InventoryListing, LocalSortKey } from "@/types";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Loader2,
  MapPin,
  Pencil,
} from "lucide-react";
import { type RefObject, useMemo } from "react";

/** Short human date (e.g. "Jul 18, 2026") for a copy's sold/shipped timestamp. */
function formatCopyDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

/** eBay Seller Hub order-details URL for a sold copy's order id. */
function ebayOrderUrl(orderId: string): string {
  return `https://www.ebay.com/sh/ord/details?orderid=${encodeURIComponent(orderId)}`;
}

/**
 * Price cell that says which of three things it is showing.
 *
 * A listing absent from the eBay cache used to render a bare "—", identical to a
 * listing with no price — so a live $1.99 listing our sync had merely dropped
 * looked broken. When eBay's ActiveList still vouches for the listing we show its
 * last known price, dimmed, and mark the row as a sync gap.
 */
function PriceCell({ listing, className }: { listing: InventoryListing; className: string }) {
  const stale = listing.price_is_last_known === true;
  const title = listing.sync_gap
    ? "Live on eBay, missing from our cache — last known price"
    : stale
      ? "Last known price (listing not in the current eBay cache)"
      : undefined;

  return (
    <div className={className} title={title}>
      <span className={stale ? "text-content-faint" : undefined}>
        {listing.price != null ? `$${listing.price.toFixed(2)}` : "—"}
      </span>
      {listing.sync_gap && (
        <span className="ml-1 rounded bg-amber-500/10 px-1 py-px text-[9px] font-medium text-amber-500">
          not synced
        </span>
      )}
    </div>
  );
}

interface InventoryTableProps {
  filtered: InventoryListing[];
  search: string;
  sortKey: LocalSortKey | null;
  sortDir: SortDir;
  onSort: (key: LocalSortKey) => void;
  expandedIds: Set<string>;
  onToggleExpand: (id: string) => void;
  onStartEditing: (listing: InventoryListing) => void;
  scrollRef: RefObject<HTMLDivElement | null>;
  selectedLocationIds?: Set<number>;
  onToggleLocationSelect?: (locationId: number) => void;
  onSelectAll?: (locationIds: number[]) => void;
  onDeselectAll?: () => void;
  bulkProcessing?: boolean;
  onBulkMarkSold?: () => void;
  onBulkMarkAvailable?: () => void;
  onBulkMove?: () => void;
  onBulkMoveToTcg?: () => void;
}

const GRID_COLS = "32px 48px 1fr 80px 56px 56px 56px 68px";
const GRID_COLS_MOBILE = "28px 40px 1fr 64px 28px";

function SortIcon({ col, sortKey, sortDir }: { col: LocalSortKey; sortKey: LocalSortKey | null; sortDir: SortDir }) {
  if (sortKey !== col) return <ArrowUpDown size={12} className="text-content-faint" />;
  return sortDir === "asc" ? (
    <ArrowUp size={12} className="text-accent" />
  ) : (
    <ArrowDown size={12} className="text-accent" />
  );
}

export function InventoryTable({
  filtered,
  search,
  sortKey,
  sortDir,
  onSort,
  expandedIds,
  onToggleExpand,
  onStartEditing,
  scrollRef,
  selectedLocationIds,
  onToggleLocationSelect,
  onSelectAll,
  onDeselectAll,
  bulkProcessing,
  onBulkMarkSold,
  onBulkMarkAvailable,
  onBulkMove,
  onBulkMoveToTcg,
}: InventoryTableProps) {
  const selectionCount = selectedLocationIds?.size ?? 0;

  const allLocationIds = useMemo(() => filtered.flatMap((l) => l.locations.map((loc) => loc.id)), [filtered]);
  const allSelected = allLocationIds.length > 0 && selectionCount === allLocationIds.length;
  const someSelected = selectionCount > 0 && !allSelected;

  const localVirtualizer = useVirtualizer({
    count: filtered.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 52,
    overscan: 10,
  });

  return (
    <div className="mt-4 rounded-xl border border-border bg-surface">
      {/* Bulk action bar */}
      {selectionCount > 0 && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-border bg-accent/5 px-4 py-2">
          <span className="text-xs font-medium text-content-secondary">{selectionCount} selected</span>
          {bulkProcessing ? (
            <Loader2 size={14} className="animate-spin text-content-muted" />
          ) : (
            <>
              {onBulkMarkSold && (
                <button
                  onClick={onBulkMarkSold}
                  className="rounded-md bg-yellow-500/15 px-2.5 py-1 text-[11px] font-medium text-yellow-500 transition-colors hover:bg-yellow-500/25"
                >
                  Mark Sold
                </button>
              )}
              {onBulkMarkAvailable && (
                <button
                  onClick={onBulkMarkAvailable}
                  className="rounded-md bg-green-500/15 px-2.5 py-1 text-[11px] font-medium text-green-500 transition-colors hover:bg-green-500/25"
                >
                  Mark Available
                </button>
              )}
              {onBulkMove && (
                <button
                  onClick={onBulkMove}
                  className="rounded-md bg-blue-500/15 px-2.5 py-1 text-[11px] font-medium text-blue-500 transition-colors hover:bg-blue-500/25"
                >
                  Move Location
                </button>
              )}
              {onBulkMoveToTcg && (
                <button
                  onClick={onBulkMoveToTcg}
                  className="rounded-md bg-purple-500/15 px-2.5 py-1 text-[11px] font-medium text-purple-400 transition-colors hover:bg-purple-500/25"
                >
                  Move to TCGplayer
                </button>
              )}
            </>
          )}
        </div>
      )}

      {/* Desktop header */}
      <div className="hidden items-center border-b border-border md:grid" style={{ gridTemplateColumns: GRID_COLS }}>
        <div className="flex items-center justify-center">
          {onSelectAll && (
            <input
              type="checkbox"
              checked={allSelected}
              ref={(el) => {
                if (el) el.indeterminate = someSelected;
              }}
              onChange={() => (allSelected || someSelected ? onDeselectAll?.() : onSelectAll(allLocationIds))}
              className="h-3.5 w-3.5 cursor-pointer rounded border-border accent-accent"
              title={allSelected ? "Deselect all" : "Select all"}
            />
          )}
        </div>
        <div />
        <button
          onClick={() => onSort("title")}
          className="flex select-none items-center gap-1 px-3 py-2.5 text-left text-xs font-medium text-content-muted"
        >
          Title <SortIcon col="title" sortKey={sortKey} sortDir={sortDir} />
        </button>
        <button
          onClick={() => onSort("price")}
          className="flex select-none items-center justify-end gap-1 px-3 py-2.5 text-xs font-medium text-content-muted"
        >
          Price <SortIcon col="price" sortKey={sortKey} sortDir={sortDir} />
        </button>
        <button
          onClick={() => onSort("available")}
          className="flex select-none items-center justify-end gap-1 px-3 py-2.5 text-xs font-medium text-content-muted"
        >
          Avail <SortIcon col="available" sortKey={sortKey} sortDir={sortDir} />
        </button>
        <button
          onClick={() => onSort("sold")}
          className="flex select-none items-center justify-end gap-1 px-3 py-2.5 text-xs font-medium text-content-muted"
        >
          Sold <SortIcon col="sold" sortKey={sortKey} sortDir={sortDir} />
        </button>
        <button
          onClick={() => onSort("shipped")}
          className="flex select-none items-center justify-end gap-1 px-3 py-2.5 text-xs font-medium text-content-muted"
        >
          Ship <SortIcon col="shipped" sortKey={sortKey} sortDir={sortDir} />
        </button>
        <div />
      </div>
      {/* Mobile header */}
      <div
        className="grid items-center border-b border-border md:hidden"
        style={{ gridTemplateColumns: GRID_COLS_MOBILE }}
      >
        <div className="flex items-center justify-center">
          {onSelectAll && (
            <input
              type="checkbox"
              checked={allSelected}
              ref={(el) => {
                if (el) el.indeterminate = someSelected;
              }}
              onChange={() => (allSelected || someSelected ? onDeselectAll?.() : onSelectAll(allLocationIds))}
              className="h-3.5 w-3.5 cursor-pointer rounded border-border accent-accent"
            />
          )}
        </div>
        <div />
        <button
          onClick={() => onSort("title")}
          className="flex select-none items-center gap-1 px-2 py-2.5 text-left text-xs font-medium text-content-muted"
        >
          Title <SortIcon col="title" sortKey={sortKey} sortDir={sortDir} />
        </button>
        <button
          onClick={() => onSort("price")}
          className="flex select-none items-center justify-end gap-1 px-2 py-2.5 text-xs font-medium text-content-muted"
        >
          Price <SortIcon col="price" sortKey={sortKey} sortDir={sortDir} />
        </button>
        <div />
      </div>
      <div ref={scrollRef} className="max-h-[calc(100dvh-380px)] overflow-auto">
        {filtered.length === 0 ? (
          <div className="px-4 py-12 text-center text-sm text-content-muted">No items match your search</div>
        ) : (
          <div style={{ height: localVirtualizer.getTotalSize(), position: "relative" }}>
            {localVirtualizer.getVirtualItems().map((vRow) => {
              const listing = filtered[vRow.index];
              const key = listing.ebay_item_id || `unlinked-${listing.card_name}-${listing.card_number}`;
              const isExpanded = expandedIds.has(key);
              const displayTitle = listing.title || listing.card_name || listing.ebay_item_id || "Unknown";

              return (
                <div
                  key={vRow.key}
                  data-index={vRow.index}
                  ref={localVirtualizer.measureElement}
                  className="border-b border-border/40"
                  style={{
                    position: "absolute",
                    top: 0,
                    left: 0,
                    width: "100%",
                    transform: `translateY(${vRow.start}px)`,
                  }}
                >
                  {/* Desktop row */}
                  <div
                    onClick={() => onToggleExpand(key)}
                    className="hidden cursor-pointer items-center transition-colors hover:bg-elevated/40 md:grid"
                    style={{ gridTemplateColumns: GRID_COLS }}
                  >
                    <div className="flex items-center justify-center text-content-faint">
                      {isExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </div>

                    <div className="py-1">
                      {listing.image_url && (
                        <ZoomThumb src={listing.image_url} alt={listing.title || ""} sizeClass="h-10 w-10" />
                      )}
                    </div>

                    <div className="min-w-0 px-3 py-1.5">
                      <p className="truncate text-xs text-content-secondary">{displayTitle}</p>
                      {listing.sku && (
                        <p className="mt-0.5 truncate font-mono text-[10px] text-content-faint">{listing.sku}</p>
                      )}
                    </div>

                    <PriceCell
                      listing={listing}
                      className="px-3 text-right font-mono text-xs tabular-nums text-content-secondary"
                    />

                    <div className="px-3 text-right font-mono text-xs tabular-nums text-green-500">
                      {listing.available_count}
                    </div>

                    <div className="px-3 text-right font-mono text-xs tabular-nums text-content-muted">
                      {listing.sold_count}
                    </div>

                    <div className="px-3 text-right font-mono text-xs tabular-nums text-blue-400">
                      {listing.shipped_count}
                    </div>

                    <div className="flex items-center justify-center gap-1">
                      {listing.ebay_item_id && (
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            onStartEditing(listing);
                          }}
                          className="inline-flex rounded p-1.5 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
                          title="Edit listing"
                        >
                          <Pencil size={14} />
                        </button>
                      )}
                      {listing.ebay_item_id && (
                        <a
                          href={`https://www.ebay.com/itm/${listing.ebay_item_id}`}
                          target="_blank"
                          rel="noreferrer"
                          onClick={(e) => e.stopPropagation()}
                          className="inline-flex rounded p-1.5 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
                          title="View on eBay"
                        >
                          <ExternalLink size={14} />
                        </a>
                      )}
                    </div>
                  </div>
                  {/* Mobile row */}
                  <div
                    onClick={() => onToggleExpand(key)}
                    className="grid cursor-pointer items-center transition-colors hover:bg-elevated/40 md:hidden"
                    style={{ gridTemplateColumns: GRID_COLS_MOBILE }}
                  >
                    <div className="flex items-center justify-center text-content-faint">
                      {isExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </div>

                    <div className="py-1">
                      {listing.image_url && (
                        <ZoomThumb src={listing.image_url} alt={listing.title || ""} sizeClass="h-9 w-9" />
                      )}
                    </div>

                    <div className="min-w-0 px-2 py-1.5">
                      <p className="truncate text-xs text-content-secondary">{displayTitle}</p>
                      <div className="mt-0.5 flex items-center gap-2">
                        <span className="font-mono text-[10px] text-green-500">{listing.available_count} avail</span>
                        <span className="font-mono text-[10px] text-content-muted">{listing.sold_count} sold</span>
                      </div>
                    </div>

                    <PriceCell
                      listing={listing}
                      className="px-2 text-right font-mono text-xs tabular-nums text-content-secondary"
                    />

                    <div className="flex items-center justify-center">
                      {listing.ebay_item_id && (
                        <a
                          href={`https://www.ebay.com/itm/${listing.ebay_item_id}`}
                          target="_blank"
                          rel="noreferrer"
                          onClick={(e) => e.stopPropagation()}
                          className="inline-flex rounded p-1.5 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
                          title="View on eBay"
                        >
                          <ExternalLink size={14} />
                        </a>
                      )}
                    </div>
                  </div>

                  {isExpanded && (
                    <div className="border-t border-border/30 bg-inset/50">
                      {listing.locations.map((loc) => {
                        const isShipped = loc.status === "shipped";
                        const dateLabel = isShipped ? "Shipped" : "Sold";
                        const dateValue = formatCopyDate(isShipped ? (loc.shipped_at ?? loc.sold_at) : loc.sold_at);
                        const showDate = (isShipped || loc.status === "sold") && !!dateValue;
                        let badgeClass = "bg-blue-500/10 text-blue-400"; // shipped / other
                        if (loc.status === "available") badgeClass = "bg-green-500/10 text-green-500";
                        else if (loc.status === "sold") badgeClass = "bg-yellow-500/10 text-yellow-500";
                        return (
                          <div
                            key={loc.id}
                            className="flex items-center gap-2 border-b border-border/20 px-3 py-2 last:border-b-0 md:pl-[88px]"
                          >
                            {onToggleLocationSelect && (
                              <input
                                type="checkbox"
                                checked={selectedLocationIds?.has(loc.id) ?? false}
                                onChange={(e) => {
                                  e.stopPropagation();
                                  onToggleLocationSelect(loc.id);
                                }}
                                onClick={(e) => e.stopPropagation()}
                                className="h-3.5 w-3.5 flex-shrink-0 cursor-pointer rounded border-border accent-accent"
                              />
                            )}
                            {loc.has_scan && (
                              <ZoomThumb
                                src={`/api/inventory/scan-preview?location=${encodeURIComponent(loc.storage_location)}`}
                                alt={`Scanned card at ${loc.storage_location}`}
                                sizeClass="h-12 w-9"
                              />
                            )}
                            <MapPin size={11} className="flex-shrink-0 text-content-faint" />
                            <span className="font-mono text-xs text-content-muted">{loc.storage_location}</span>
                            <div className="ml-auto flex items-center gap-2">
                              {showDate && (
                                <span className="text-[10px] tabular-nums text-content-faint" title={dateValue}>
                                  {dateLabel} {dateValue}
                                </span>
                              )}
                              {loc.order_id && (
                                <a
                                  href={ebayOrderUrl(loc.order_id)}
                                  target="_blank"
                                  rel="noreferrer"
                                  onClick={(e) => e.stopPropagation()}
                                  className="inline-flex items-center gap-0.5 text-[10px] text-content-faint transition-colors hover:text-accent"
                                  title={`View eBay order ${loc.order_id}`}
                                >
                                  Order
                                  <ExternalLink size={10} />
                                </a>
                              )}
                              <span
                                className={`inline-flex rounded-full px-1.5 py-0.5 text-[10px] font-medium ${badgeClass}`}
                              >
                                {loc.status}
                              </span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="border-t border-border px-4 py-2">
        <p className="text-xs text-content-faint">
          {filtered.length.toLocaleString()} listings
          {search && ` matching "${search}"`}
        </p>
      </div>
    </div>
  );
}
