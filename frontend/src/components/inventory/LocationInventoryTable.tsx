import { ConditionBadge } from "@/components/inventory/badges";
import { ZoomThumb } from "@/components/review/ZoomThumb";
import type { SortDir } from "@/hooks/useListSort";
import type { InventoryListing, InventoryLocation } from "@/types";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp, ExternalLink, MapPin, Pencil } from "lucide-react";
import { type RefObject, useMemo } from "react";

/** One physical slot paired with its parent listing. */
export interface LocationRow {
  loc: InventoryLocation;
  listing: InventoryListing;
}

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

const CONDITION_CODES = /^(NM|LP|MP|HP|DMG)$/;

function rowCondition(listing: InventoryListing): string | null {
  if (listing.condition && CONDITION_CODES.test(listing.condition)) return listing.condition;
  const m = (listing.title ?? "").match(/\((NM|LP|MP|HP|DMG)\)/i);
  return m ? m[1].toUpperCase() : null;
}

// checkbox | thumb | location | card | cond | price | status | actions
const GRID_COLS = "32px 44px 150px 1fr 56px 72px 132px 68px";
const GRID_COLS_MOBILE = "28px 40px 120px 1fr 28px";

interface LocationInventoryTableProps {
  rows: LocationRow[];
  search: string;
  sortDir: SortDir;
  onToggleSortDir: () => void;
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

export function LocationInventoryTable({
  rows,
  search,
  sortDir,
  onToggleSortDir,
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
}: LocationInventoryTableProps) {
  const selectionCount = selectedLocationIds?.size ?? 0;

  const allLocationIds = useMemo(() => rows.map((r) => r.loc.id), [rows]);
  const allSelected = allLocationIds.length > 0 && selectionCount === allLocationIds.length;
  const someSelected = selectionCount > 0 && !allSelected;

  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 52,
    overscan: 10,
  });

  const SortArrow = sortDir === "asc" ? ArrowUp : ArrowDown;

  return (
    <div className="mt-4 rounded-xl border border-border bg-surface">
      {/* Bulk action bar */}
      {selectionCount > 0 && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-border bg-accent/5 px-4 py-2">
          <span className="text-xs font-medium text-content-secondary">{selectionCount} selected</span>
          {bulkProcessing ? (
            <span className="text-xs text-content-muted">Processing…</span>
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
          onClick={onToggleSortDir}
          className="flex select-none items-center gap-1 px-3 py-2.5 text-left text-xs font-medium text-content-muted"
          title="Sort by storage location"
        >
          Location <SortArrow size={12} className="text-accent" />
        </button>
        <div className="px-3 py-2.5 text-left text-xs font-medium text-content-muted">Card</div>
        <div className="px-1 py-2.5 text-center text-xs font-medium text-content-muted">Cond</div>
        <div className="px-3 py-2.5 text-right text-xs font-medium text-content-muted">Price</div>
        <div className="px-3 py-2.5 text-left text-xs font-medium text-content-muted">Status</div>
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
          onClick={onToggleSortDir}
          className="flex select-none items-center gap-1 px-2 py-2.5 text-left text-xs font-medium text-content-muted"
        >
          Location <SortArrow size={12} className="text-accent" />
        </button>
        <div className="px-2 py-2.5 text-left text-xs font-medium text-content-muted">Card</div>
        <div />
      </div>

      <div ref={scrollRef} className="max-h-[calc(100dvh-380px)] overflow-auto">
        {rows.length === 0 ? (
          <div className="px-4 py-12 text-center text-sm text-content-muted">
            No slots match your filters
            <p className="mt-1 text-xs text-content-faint">
              Tip: pick a single box in the location filter to walk one shelf in order and spot gaps.
            </p>
          </div>
        ) : (
          <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
            {virtualizer.getVirtualItems().map((vRow) => {
              const { loc, listing } = rows[vRow.index];
              const displayTitle = listing.title || listing.card_name || listing.ebay_item_id || "Unknown";
              const isShipped = loc.status === "shipped";
              const dateLabel = isShipped ? "Shipped" : "Sold";
              const dateValue = formatCopyDate(isShipped ? (loc.shipped_at ?? loc.sold_at) : loc.sold_at);
              const showDate = (isShipped || loc.status === "sold") && !!dateValue;
              let badgeClass = "bg-blue-500/10 text-blue-400"; // shipped / other
              if (loc.status === "available") badgeClass = "bg-green-500/10 text-green-500";
              else if (loc.status === "sold") badgeClass = "bg-yellow-500/10 text-yellow-500";
              else if (loc.status === "ended") badgeClass = "bg-content-faint/10 text-content-muted";
              const thumbSrc = loc.has_scan
                ? `/api/inventory/scan-preview?location=${encodeURIComponent(loc.storage_location)}`
                : listing.image_url;

              return (
                <div
                  key={vRow.key}
                  data-index={vRow.index}
                  ref={virtualizer.measureElement}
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
                    className="hidden items-center transition-colors hover:bg-elevated/40 md:grid"
                    style={{ gridTemplateColumns: GRID_COLS }}
                  >
                    <div className="flex items-center justify-center">
                      {onToggleLocationSelect && (
                        <input
                          type="checkbox"
                          checked={selectedLocationIds?.has(loc.id) ?? false}
                          onChange={() => onToggleLocationSelect(loc.id)}
                          className="h-3.5 w-3.5 cursor-pointer rounded border-border accent-accent"
                        />
                      )}
                    </div>

                    <div className="py-1">
                      {thumbSrc && <ZoomThumb src={thumbSrc} alt={displayTitle} sizeClass="h-10 w-10" />}
                    </div>

                    <div className="flex min-w-0 items-center gap-1 px-3">
                      <MapPin size={11} className="flex-shrink-0 text-content-faint" />
                      <span className="truncate font-mono text-xs text-content-secondary">{loc.storage_location}</span>
                    </div>

                    <div className="min-w-0 px-3 py-1.5">
                      <p className="truncate text-xs text-content-secondary">{displayTitle}</p>
                      {listing.sku && (
                        <p className="mt-0.5 truncate font-mono text-[10px] text-content-faint">{listing.sku}</p>
                      )}
                    </div>

                    <div className="flex justify-center px-1">
                      <ConditionBadge condition={rowCondition(listing)} />
                    </div>

                    <div className="px-3 text-right font-mono text-xs tabular-nums text-content-secondary">
                      {listing.price != null ? `$${listing.price.toFixed(2)}` : "—"}
                    </div>

                    <div className="flex min-w-0 items-center gap-1.5 px-3">
                      <span className={`inline-flex rounded-full px-1.5 py-0.5 text-[10px] font-medium ${badgeClass}`}>
                        {loc.status}
                      </span>
                      {showDate && (
                        <span className="truncate text-[10px] tabular-nums text-content-faint" title={dateValue}>
                          {dateLabel} {dateValue}
                        </span>
                      )}
                      {loc.order_id && (
                        <a
                          href={ebayOrderUrl(loc.order_id)}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-0.5 text-[10px] text-content-faint transition-colors hover:text-accent"
                          title={`View eBay order ${loc.order_id}`}
                        >
                          Order
                          <ExternalLink size={10} />
                        </a>
                      )}
                    </div>

                    <div className="flex items-center justify-center gap-1">
                      {listing.ebay_item_id && (
                        <button
                          onClick={() => onStartEditing(listing)}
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
                    className="grid items-center transition-colors hover:bg-elevated/40 md:hidden"
                    style={{ gridTemplateColumns: GRID_COLS_MOBILE }}
                  >
                    <div className="flex items-center justify-center">
                      {onToggleLocationSelect && (
                        <input
                          type="checkbox"
                          checked={selectedLocationIds?.has(loc.id) ?? false}
                          onChange={() => onToggleLocationSelect(loc.id)}
                          className="h-3.5 w-3.5 cursor-pointer rounded border-border accent-accent"
                        />
                      )}
                    </div>
                    <div className="py-1">
                      {thumbSrc && <ZoomThumb src={thumbSrc} alt={displayTitle} sizeClass="h-9 w-9" />}
                    </div>
                    <div className="flex min-w-0 items-center gap-1 px-2">
                      <MapPin size={10} className="flex-shrink-0 text-content-faint" />
                      <span className="truncate font-mono text-[11px] text-content-secondary">
                        {loc.storage_location}
                      </span>
                    </div>
                    <div className="min-w-0 px-2 py-1.5">
                      <p className="truncate text-xs text-content-secondary">{displayTitle}</p>
                      <span
                        className={`mt-0.5 inline-flex rounded-full px-1.5 py-0.5 text-[10px] font-medium ${badgeClass}`}
                      >
                        {loc.status}
                      </span>
                    </div>
                    <div className="flex items-center justify-center">
                      {listing.ebay_item_id && (
                        <a
                          href={`https://www.ebay.com/itm/${listing.ebay_item_id}`}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex rounded p-1.5 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
                          title="View on eBay"
                        >
                          <ExternalLink size={14} />
                        </a>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="border-t border-border px-4 py-2">
        <p className="text-xs text-content-faint">
          {rows.length.toLocaleString()} slots
          {search && ` matching "${search}"`}
        </p>
      </div>
    </div>
  );
}
