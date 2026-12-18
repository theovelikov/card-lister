import { ZoomThumb } from "@/components/review/ZoomThumb";
import type { PriceAuditItem } from "@/types";
import { ExternalLink, EyeOff, Loader2, Pencil } from "lucide-react";

const RAW_CONDITION_CLS: Record<string, string> = {
  DMG: "bg-red-500/15 text-red-400",
  HP: "bg-orange-500/15 text-orange-400",
  MP: "bg-yellow-500/15 text-yellow-500",
};

// Graded slab → purple "PSA 10" badge; raw card → condition pill (hidden for NM).
function GradeOrConditionBadge({ item }: { item: PriceAuditItem }) {
  if (item.is_graded) {
    const grade = item.grading?.grade ?? "";
    const label = item.grading?.company ? `${item.grading.company} ${grade}`.trim() : "Graded";
    return (
      <span className="ml-1 inline-block rounded bg-purple-500/15 px-1 py-px text-[9px] font-semibold text-purple-400">
        {label}
      </span>
    );
  }
  if (!item.condition || item.condition === "NM") return null;
  const cls = RAW_CONDITION_CLS[item.condition] ?? "bg-blue-500/10 text-blue-400";
  return (
    <span className={`ml-1 inline-block rounded px-1 py-px text-[9px] font-semibold ${cls}`}>{item.condition}</span>
  );
}

function DiffBadge({ diff, direction }: { diff: number | null; direction: string }) {
  if (direction === "graded_unpriced") {
    return (
      <span className="inline-block rounded-full bg-purple-500/10 px-2.5 py-0.5 text-[10px] font-medium text-purple-300/80">
        no comps
      </span>
    );
  }
  if (diff === null || direction === "unknown") {
    return (
      <span className="inline-block rounded-full bg-overlay/5 px-2.5 py-0.5 text-[10px] font-medium tabular-nums text-content-faint">
        N/A
      </span>
    );
  }
  if (direction === "correct") {
    return (
      <span className="bg-emerald-500/12 inline-block rounded-full px-2.5 py-0.5 text-[10px] font-medium tabular-nums text-emerald-500">
        =$0.00
      </span>
    );
  }
  const sign = diff > 0 ? "+" : "";
  const cls = direction === "underpriced" ? "bg-red-500/12 text-red-400" : "bg-blue-500/12 text-blue-400";
  return (
    <span className={`inline-block rounded-full px-2.5 py-0.5 text-[10px] font-medium tabular-nums ${cls}`}>
      {sign}${diff.toFixed(2)}
    </span>
  );
}

interface Props {
  item: PriceAuditItem;
  isSelected: boolean;
  queueStatus: "queued" | "processing" | undefined;
  gridCols: string;
  style: React.CSSProperties;
  measureRef: (el: HTMLElement | null) => void;
  dataIndex: number;
  onToggleSelect: (itemId: string) => void;
  onEnqueueUpdate: (itemIds: string[]) => void;
  onHide: (itemIds: string[]) => void;
  onEdit: (item: PriceAuditItem) => void;
}

export function PriceAuditRow({
  item,
  isSelected,
  queueStatus,
  gridCols,
  style,
  measureRef,
  dataIndex,
  onToggleSelect,
  onEnqueueUpdate,
  onHide,
  onEdit,
}: Props) {
  let rowBg = "hover:bg-elevated/40";
  if (queueStatus === "processing") rowBg = "bg-accent/[0.06]";
  else if (queueStatus === "queued") rowBg = "bg-accent/[0.03]";
  else if (isSelected) rowBg = "bg-accent/8";
  else if (item.direction === "underpriced") rowBg = "bg-red-500/[0.03] hover:bg-red-500/[0.06]";
  else if (item.direction === "overpriced") rowBg = "bg-blue-500/[0.02] hover:bg-blue-500/[0.04]";

  return (
    <div
      data-index={dataIndex}
      ref={measureRef}
      className={`grid items-center border-b border-border/30 transition-colors ${rowBg}`}
      style={{ gridTemplateColumns: gridCols, ...style }}
    >
      {/* Checkbox */}
      <div className="flex items-center justify-center">
        {item.needs_update && item.target_price != null ? (
          <input
            type="checkbox"
            checked={isSelected}
            onChange={() => onToggleSelect(item.item_id)}
            className="accent-accent"
          />
        ) : (
          <div className="w-[13px]" />
        )}
      </div>

      {/* Image */}
      <div className="py-1">
        {item.image_url && <ZoomThumb src={item.image_url} alt={item.title} sizeClass="h-12 w-12" />}
      </div>

      {/* Card info */}
      <div className="min-w-0 px-3">
        <p className="truncate text-xs text-content-secondary">{item.title}</p>
        <p className="truncate text-[10px] text-content-faint">
          {item.set_name || ""}
          {item.finish && item.set_name ? " · " : ""}
          {item.finish || ""}
          <GradeOrConditionBadge item={item} />
        </p>
      </div>

      {/* eBay Price */}
      <div className="px-3 text-right font-mono text-xs tabular-nums text-content-secondary">
        ${item.ebay_price.toFixed(2)}
      </div>

      {/* Market Price */}
      <div className="px-3 text-right font-mono text-xs tabular-nums">
        {item.market_price != null ? (
          item.tcgplayer_url ? (
            <a
              href={item.tcgplayer_url}
              target="_blank"
              rel="noopener noreferrer"
              className="text-green-500 hover:underline"
            >
              ${item.market_price.toFixed(2)}
            </a>
          ) : (
            <span className="text-content-faint">${item.market_price.toFixed(2)}</span>
          )
        ) : (
          "—"
        )}
      </div>

      {/* Target Price */}
      <div className="px-3 text-right font-mono text-xs font-semibold tabular-nums text-content-primary">
        {item.target_price != null ? `$${item.target_price.toFixed(2)}` : "—"}
      </div>

      {/* Difference badge */}
      <div className="px-2">
        <DiffBadge diff={item.difference} direction={item.direction} />
      </div>

      {/* Row update */}
      <div className="flex items-center justify-center">
        {item.needs_update && item.target_price != null && queueStatus === "processing" && (
          <Loader2 size={13} className="animate-spin text-accent" />
        )}
        {item.needs_update && item.target_price != null && queueStatus === "queued" && (
          <span className="rounded bg-overlay/5 px-1.5 py-0.5 text-[10px] font-medium text-content-faint">Queued</span>
        )}
        {item.needs_update && item.target_price != null && !queueStatus && (
          <button
            onClick={() => onEnqueueUpdate([item.item_id])}
            className="rounded px-1.5 py-0.5 text-[10px] font-medium text-accent transition-colors hover:bg-accent/10"
          >
            Update
          </button>
        )}
      </div>

      {/* External link */}
      <div className="flex items-center justify-center">
        <a
          href={`https://www.ebay.com/itm/${item.item_id}`}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex rounded p-1 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
        >
          <ExternalLink size={12} />
        </a>
      </div>

      {/* Edit */}
      <div className="flex items-center justify-center">
        <button
          onClick={() => onEdit(item)}
          className="inline-flex rounded p-1 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
          title="Edit listing"
        >
          <Pencil size={12} />
        </button>
      </div>

      {/* Hide */}
      <div className="flex items-center justify-center">
        <button
          onClick={() => onHide([item.item_id])}
          className="inline-flex rounded p-1 text-content-faint transition-colors hover:bg-orange-400/10 hover:text-orange-400"
          title="Hide from audit"
        >
          <EyeOff size={12} />
        </button>
      </div>
    </div>
  );
}
