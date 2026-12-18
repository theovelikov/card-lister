import { ZoomThumb } from "@/components/review/ZoomThumb";
import type { ListingDiagnosis, ListingTrendPoint, RowAction } from "@/types";
import { ChevronDown, ChevronRight, ExternalLink } from "lucide-react";
import { useState } from "react";
import { DiagnosisBadge, ScoreBadge } from "./badges";
import { Sparkline } from "./charts/Sparkline";
import { ACTION_META } from "./diagnosisActions";

/** A short, attention-drawing reason line: why this listing is flagged. */
function contextHint(row: ListingDiagnosis): string | null {
  if (row.pct_vs_market != null && row.pct_vs_market > 0) {
    const target = row.price_target != null ? ` · target $${row.price_target.toFixed(2)}` : "";
    return `${row.pct_vs_market}% over market${target}`;
  }
  if (row.missing_specifics && row.missing_specifics > 0) {
    return `${row.missing_specifics} specific${row.missing_specifics > 1 ? "s" : ""} missing`;
  }
  return null;
}

function keyMetric(row: ListingDiagnosis): { label: string; value: string } {
  switch (row.diagnosis) {
    case "VISIBILITY_PROBLEM":
      return { label: "impressions", value: (row.impressions ?? 0).toLocaleString() };
    case "CLICK_PROBLEM":
      return { label: "CTR", value: `${(row.ctr ?? 0).toFixed(1)}%` };
    case "CONVERSION_PROBLEM":
      return {
        label: "conv",
        value: `${(row.conversion ?? 0).toFixed(1)}% · ${(row.views ?? 0).toLocaleString()} views`,
      };
    case "WATCHER_NO_BUY":
      return { label: "watchers", value: `${row.watchers ?? 0}` };
    default:
      return { label: "score", value: `${row.performance_score ?? "—"}` };
  }
}

interface DiagnosisRowProps {
  row: ListingDiagnosis;
  trend?: ListingTrendPoint[];
  applying: boolean;
  onAction: (action: RowAction, rows: ListingDiagnosis[]) => void;
  onExpand: (itemId: string) => void;
}

export function DiagnosisRow({ row, trend, applying, onAction, onExpand }: DiagnosisRowProps) {
  const [open, setOpen] = useState(false);
  const metric = keyMetric(row);
  const hint = contextHint(row);
  // Inventory-API-managed listings can't be soft-reindexed. Substitute Relist
  // when the dead-stock guard allows it; otherwise there's no safe refresh —
  // show why instead of a dead-end button.
  const invManaged = !!row.inventory_managed && row.recommended_action === "reindex";
  const effectiveAction: RowAction | null = invManaged
    ? row.relist_eligible
      ? "relist"
      : null
    : row.recommended_action !== "none"
      ? row.recommended_action
      : null;
  const action = effectiveAction ? ACTION_META[effectiveAction] : null;
  const blockedReason = invManaged && !row.relist_eligible ? row.relist_block_reason || "can't refresh" : null;

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next) onExpand(row.item_id);
  };

  return (
    <div className="border-b border-border/40 last:border-0">
      <div className="flex items-center gap-3 px-3 py-2 hover:bg-elevated/40">
        <button onClick={toggle} className="text-content-faint hover:text-content-secondary" aria-label="Toggle trend">
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </button>

        {row.image_url ? (
          <ZoomThumb src={row.image_url} alt={row.card_name || ""} sizeClass="h-10 w-10" />
        ) : (
          <span className="h-10 w-10 shrink-0 rounded bg-inset" />
        )}

        <div className="min-w-0 flex-1">
          <p className="truncate text-xs text-content-secondary">{row.card_name || row.title || row.item_id}</p>
          {row.set_name && <p className="truncate text-[10px] text-content-faint">{row.set_name}</p>}
          {hint && <p className="truncate text-[10px] font-medium text-amber-500">{hint}</p>}
        </div>

        <DiagnosisBadge diagnosis={row.diagnosis} />

        <div className="w-28 text-right">
          <p className="font-mono text-xs tabular-nums text-content-primary">{metric.value}</p>
          <p className="text-[9px] uppercase tracking-wider text-content-faint">{metric.label}</p>
        </div>

        {row.health_score != null && <ScoreBadge score={row.health_score} />}

        {action && effectiveAction && (
          <button
            onClick={() => onAction(effectiveAction, [row])}
            disabled={applying}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
            title={
              effectiveAction === "relist"
                ? "eBay-managed — end + relist for a fresh listing (resets history)"
                : row.action_detail || action.label
            }
          >
            <action.icon size={12} />
            {effectiveAction === "relist" ? action.label : row.action_detail || action.label}
          </button>
        )}
        {blockedReason && (
          <span
            className="max-w-[170px] text-right text-[10px] leading-tight text-content-faint"
            title={`eBay-managed and ${blockedReason} — fill specifics or adjust price instead`}
          >
            eBay-managed · {blockedReason}
          </span>
        )}

        <a
          href={`https://www.ebay.com/itm/${row.item_id}`}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex rounded p-1 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
        >
          <ExternalLink size={12} />
        </a>
      </div>

      {open && (
        <div className="px-12 pb-3">
          {trend ? <Sparkline series={trend} /> : <p className="text-[10px] text-content-faint">Loading trend…</p>}
        </div>
      )}
    </div>
  );
}
