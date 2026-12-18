import { ZoomThumb } from "@/components/review/ZoomThumb";
import type { TcgplayerInventoryLocation } from "@/types";
import { MapPin, RefreshCw } from "lucide-react";

interface TcgplayerLocationRowProps {
  loc: TcgplayerInventoryLocation;
  selected: boolean;
  onToggleSelect: () => void;
  sellingId: number | null;
  restoringId: number | null;
  onMarkSold: (e: React.MouseEvent, locId: number) => void;
  onMarkAvailable: (e: React.MouseEvent, locId: number) => void;
}

function statusBadgeClass(status: TcgplayerInventoryLocation["status"]): string {
  if (status === "available") return "bg-green-500/10 text-green-400";
  if (status === "sold") return "bg-orange-500/10 text-orange-400";
  return "bg-blue-500/10 text-blue-400";
}

export default function TcgplayerLocationRow({
  loc,
  selected,
  onToggleSelect,
  sellingId,
  restoringId,
  onMarkSold,
  onMarkAvailable,
}: TcgplayerLocationRowProps) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
      {loc.status === "available" && (
        <input type="checkbox" checked={selected} onChange={onToggleSelect} className="accent-purple-500" />
      )}
      {loc.status !== "available" && <span className="w-[13px]" />}
      {loc.has_scan && (
        <ZoomThumb
          src={`/api/inventory/scan-preview?location=${encodeURIComponent(loc.storage_location)}`}
          alt={`Scanned card at ${loc.storage_location}`}
          sizeClass="h-10 w-7"
        />
      )}
      <MapPin size={12} className="text-content-muted" />
      <span className="font-mono text-content-secondary">{loc.storage_location}</span>
      <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${statusBadgeClass(loc.status)}`}>
        {loc.status}
      </span>
      {loc.order_id && (
        <span className="min-w-0 max-w-[12rem] truncate text-content-muted" title={loc.order_id}>
          Order: {loc.order_id}
        </span>
      )}
      {loc.status === "available" && (
        <button
          onClick={(e) => onMarkSold(e, loc.id)}
          disabled={sellingId === loc.id}
          className="rounded bg-orange-500/10 px-1.5 py-0.5 text-[10px] font-medium text-orange-400 transition-colors hover:bg-orange-500/20 disabled:opacity-50"
        >
          {sellingId === loc.id ? "..." : "Mark Sold"}
        </button>
      )}
      {loc.status === "sold" && (
        <button
          onClick={(e) => onMarkAvailable(e, loc.id)}
          disabled={restoringId === loc.id}
          className="flex items-center gap-1 rounded bg-green-500/10 px-1.5 py-0.5 text-[10px] font-medium text-green-400 transition-colors hover:bg-green-500/20 disabled:opacity-50"
        >
          <RefreshCw size={10} />
          {restoringId === loc.id ? "..." : "Mark Available"}
        </button>
      )}
    </div>
  );
}
