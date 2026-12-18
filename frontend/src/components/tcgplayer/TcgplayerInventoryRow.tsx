import TcgplayerLocationRow from "@/components/tcgplayer/TcgplayerLocationRow";
import type { TcgplayerInventoryListing } from "@/types";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useState } from "react";

interface TcgplayerInventoryRowProps {
  listing: TcgplayerInventoryListing;
  expanded: boolean;
  selectedIds: Set<number>;
  onToggle: () => void;
  onToggleSelectSku: () => void;
  onToggleSelectLocation: (locId: number) => void;
  onMarkSold: (locId: number, orderId: string) => Promise<void>;
  onMarkAvailable: (locId: number) => Promise<void>;
}

export default function TcgplayerInventoryRow({
  listing,
  expanded,
  selectedIds,
  onToggle,
  onToggleSelectSku,
  onToggleSelectLocation,
  onMarkSold,
  onMarkAvailable,
}: TcgplayerInventoryRowProps) {
  const [sellingId, setSellingId] = useState<number | null>(null);
  const [restoringId, setRestoringId] = useState<number | null>(null);
  const [orderIdInput, setOrderIdInput] = useState("");
  const [pendingSellLocId, setPendingSellLocId] = useState<number | null>(null);

  const availableLocIds = listing.locations.filter((l) => l.status === "available").map((l) => l.id);
  const allChecked = availableLocIds.length > 0 && availableLocIds.every((id) => selectedIds.has(id));
  const someChecked = availableLocIds.some((id) => selectedIds.has(id));

  const handleMarkSold = (e: React.MouseEvent, locId: number) => {
    e.stopPropagation();
    setPendingSellLocId(locId);
    setOrderIdInput("");
  };

  const confirmMarkSold = async () => {
    if (pendingSellLocId === null) return;
    const locId = pendingSellLocId;
    setPendingSellLocId(null);
    setSellingId(locId);
    try {
      await onMarkSold(locId, orderIdInput);
    } finally {
      setSellingId(null);
    }
  };

  const cancelMarkSold = () => {
    setPendingSellLocId(null);
    setOrderIdInput("");
  };

  const handleMarkAvailable = async (e: React.MouseEvent, locId: number) => {
    e.stopPropagation();
    setRestoringId(locId);
    try {
      await onMarkAvailable(locId);
    } finally {
      setRestoringId(null);
    }
  };

  const chevron = expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />;
  const finishLabel = listing.finish && listing.finish !== "Normal" ? listing.finish : null;

  return (
    <>
      <tr className="cursor-pointer border-b border-overlay/[0.04] hover:bg-overlay/[0.02]" onClick={onToggle}>
        <td className="px-2 py-2 md:px-3" onClick={(e) => e.stopPropagation()}>
          <label className="flex h-11 w-8 items-center justify-center md:h-auto md:w-auto">
            <span className="sr-only">Select {listing.card_name || "SKU"}</span>
            <input
              type="checkbox"
              checked={allChecked}
              ref={(el) => {
                if (el) el.indeterminate = someChecked && !allChecked;
              }}
              onChange={onToggleSelectSku}
              className="h-5 w-5 accent-purple-500 md:h-auto md:w-auto"
            />
          </label>
        </td>
        <td className="hidden px-3 py-2 text-content-muted md:table-cell">{chevron}</td>
        <td className="w-full max-w-0 px-2 py-2 font-medium text-content-primary md:w-auto md:max-w-none md:px-3">
          <span className="flex items-center gap-1 md:block">
            <span className="text-content-muted md:hidden">{chevron}</span>
            <span className="min-w-0 truncate">
              {listing.card_name || "—"}
              {listing.card_number && <span className="ml-1.5 text-content-muted">#{listing.card_number}</span>}
            </span>
          </span>
          {/* At 390px the Set / Condition / SKU columns squeezed the card name
              to nothing and pushed the table into a nested horizontal scroll.
              On a phone they fold into this line instead. */}
          <span className="mt-0.5 block truncate text-xs font-normal text-content-muted md:hidden">
            {listing.set_name}
            {" · "}
            {listing.condition}
            {finishLabel && ` ${finishLabel}`}
          </span>
        </td>
        <td className="hidden px-3 py-2 text-content-secondary md:table-cell">{listing.set_name}</td>
        <td className="hidden px-3 py-2 text-content-secondary md:table-cell">
          {listing.condition}
          {finishLabel && <span className="ml-1 text-content-muted">{finishLabel}</span>}
        </td>
        <td className="hidden px-3 py-2 font-mono text-xs text-content-muted md:table-cell">
          {listing.tcgplayer_sku_id}
        </td>
        <td className="px-2 py-2 text-right md:px-3">
          <span className="text-green-400">{listing.available_count}</span>
        </td>
        <td className="hidden px-3 py-2 text-right md:table-cell">
          <span className="text-content-muted">{listing.sold_count}</span>
        </td>
      </tr>
      {expanded && (
        <tr>
          <td colSpan={8} className="bg-overlay/[0.01] px-3 py-3 md:px-6">
            <div className="space-y-1">
              {[...listing.locations]
                .sort((a, b) => a.storage_location.localeCompare(b.storage_location, undefined, { numeric: true }))
                .map((loc) => (
                  <TcgplayerLocationRow
                    key={loc.id}
                    loc={loc}
                    selected={selectedIds.has(loc.id)}
                    onToggleSelect={() => onToggleSelectLocation(loc.id)}
                    sellingId={sellingId}
                    restoringId={restoringId}
                    onMarkSold={handleMarkSold}
                    onMarkAvailable={handleMarkAvailable}
                  />
                ))}
            </div>
            {pendingSellLocId !== null && (
              <div className="mt-2 flex items-center gap-2">
                <input
                  type="text"
                  value={orderIdInput}
                  onChange={(e) => setOrderIdInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") confirmMarkSold();
                    if (e.key === "Escape") cancelMarkSold();
                  }}
                  placeholder="Order ID (optional)"
                  autoFocus
                  className="w-48 rounded border border-overlay/[0.08] bg-elevated px-2 py-1 text-xs text-content-primary placeholder:text-content-muted focus:border-purple-500/40 focus:outline-none"
                />
                <button
                  onClick={confirmMarkSold}
                  className="rounded bg-orange-500/10 px-2 py-1 text-[10px] font-medium text-orange-400 transition-colors hover:bg-orange-500/20"
                >
                  Confirm
                </button>
                <button
                  onClick={cancelMarkSold}
                  className="rounded px-2 py-1 text-[10px] text-content-muted transition-colors hover:text-content-primary"
                >
                  Cancel
                </button>
              </div>
            )}
          </td>
        </tr>
      )}
    </>
  );
}
