import type { SoldVsMarketData } from "@/types";
import { Loader2 } from "lucide-react";

const MAX_ROWS = 8;

interface SoldVsMarketChartProps {
  data?: SoldVsMarketData;
  backfilling: boolean;
  onBackfill: () => void;
}

/** Horizontal diverging bars: median sold-price premium vs market per set. */
export function SoldVsMarketChart({ data, backfilling, onBackfill }: SoldVsMarketChartProps) {
  if (!data?.has_data) {
    return (
      <div className="py-8 text-center">
        <p className="text-xs text-content-faint">
          No market snapshots on sold orders yet. New sales are stamped automatically at order sync; backfill stamps
          your historical sales with today's market as a proxy.
        </p>
        <button
          onClick={onBackfill}
          disabled={backfilling}
          className="mt-4 inline-flex items-center gap-2 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-accent-hover disabled:opacity-60"
        >
          {backfilling && <Loader2 size={12} className="animate-spin" />}
          {backfilling ? "Backfilling..." : "Backfill market history"}
        </button>
      </div>
    );
  }

  const sets = data.segments
    .filter((s) => s.dimension === "set" && s.n >= 2)
    .sort((a, b) => Math.abs(b.median_premium_pct) - Math.abs(a.median_premium_pct))
    .slice(0, MAX_ROWS);
  const maxAbs = Math.max(10, ...sets.map((s) => Math.abs(s.median_premium_pct)));
  // A proxy-heavy median just measures price drift, not realized premium — the
  // backend nulls the signal there, so only render pricing advice if at least
  // one segment carries a real (exact-snapshot-backed) signal.
  const anySignal = data.segments.some((s) => s.signal);

  return (
    <div className="h-full space-y-3 overflow-y-auto">
      <p className="text-xs text-content-muted">
        Overall your cards sell{" "}
        <span className={`font-semibold ${data.overall_median_premium_pct >= 0 ? "text-emerald-500" : "text-red-400"}`}>
          {data.overall_median_premium_pct >= 0 ? "+" : ""}
          {data.overall_median_premium_pct}%
        </span>{" "}
        vs market ({data.exact_covered ?? data.covered} sales{data.overall_estimated ? ", estimated" : ""}, cards worth
        $1+)
        {data.median_vs_target_pct != null && (
          <>
            {" "}
            and{" "}
            <span className={`font-semibold ${data.median_vs_target_pct >= 0 ? "text-emerald-500" : "text-red-400"}`}>
              {data.median_vs_target_pct >= 0 ? "+" : ""}
              {data.median_vs_target_pct}%
            </span>{" "}
            vs your own target prices
          </>
        )}
        .
      </p>

      <div className="space-y-1.5">
        {sets.map((s) => {
          const positive = s.median_premium_pct >= 0;
          const width = (Math.abs(s.median_premium_pct) / maxAbs) * 50;
          // Mostly-backfilled segments are low confidence — fade them and mark
          // the count so the eye trusts the exact-backed rows.
          const weak = s.estimated || s.proxy_share > 0.5;
          return (
            <div key={s.key} className={`flex items-center gap-2 text-xs ${weak ? "opacity-50" : ""}`}>
              <span
                className="w-36 shrink-0 truncate text-right text-content-secondary"
                title={weak ? `${s.key} — mostly backfilled market, low confidence` : s.key}
              >
                {s.key}
              </span>
              <div className="relative h-3.5 flex-1">
                <div className="absolute inset-y-0 left-1/2 w-px bg-border" />
                <div
                  className={`absolute inset-y-0 rounded ${positive ? "bg-emerald-500/70" : "bg-red-500/70"}`}
                  style={positive ? { left: "50%", width: `${width}%` } : { right: "50%", width: `${width}%` }}
                />
              </div>
              <span
                className={`w-16 shrink-0 font-mono tabular-nums ${positive ? "text-emerald-500" : "text-red-400"}`}
              >
                {positive ? "+" : ""}
                {s.median_premium_pct}%
              </span>
              <span className="w-12 shrink-0 font-mono text-[10px] text-content-faint">
                n={s.n_exact || s.n}
                {weak ? "~" : ""}
              </span>
            </div>
          );
        })}
      </div>

      {anySignal ? (
        <p className="text-[10px] text-content-faint">
          Sets in green realize above market — consider raising prices / stocking more. Red realizes below — tighten
          price-drop discipline there.
          {data.proxy_share > 0 &&
            ` ${Math.round(data.proxy_share * 100)}% of snapshots are backfilled vs today's market (faded rows — approximate).`}
        </p>
      ) : (
        <p className="text-[10px] text-content-faint">
          Not enough at-sale market snapshots to call pricing direction yet
          {data.proxy_share > 0 &&
            ` — ${Math.round(data.proxy_share * 100)}% of snapshots are backfilled vs today's market (approximate)`}
          . New sales are stamped exactly at order sync.
        </p>
      )}
    </div>
  );
}
