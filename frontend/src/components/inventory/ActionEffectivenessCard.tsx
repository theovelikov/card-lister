import type { ActionEffectivenessData } from "@/types";
import { Target } from "lucide-react";

const ACTION_LABEL: Record<string, string> = {
  reindex: "Re-index",
  optimize: "Optimize",
  drop_price: "Price drop",
  send_offer: "Send offer",
  ad_boost: "Ad boost",
  markdown: "Markdown sale",
};

export function ActionEffectivenessCard({ data }: { data?: ActionEffectivenessData }) {
  return (
    <div className="rounded-xl border border-border bg-surface">
      <div className="flex items-center gap-2 border-b border-border px-4 py-3">
        <Target size={14} className="text-accent" />
        <h3 className="text-sm font-semibold text-content-primary">Which actions actually work</h3>
        <p className="text-xs text-content-faint">
          Sold within the action's window vs would-have-sold-anyway baseline.
        </p>
      </div>

      {!data?.has_data ? (
        <p className="px-4 py-8 text-center text-xs text-content-faint">
          No measurable actions yet — every re-index, price drop, and offer you apply is logged, and its hit rate shows
          up here once the attribution window passes.
        </p>
      ) : (
        <div className="divide-y divide-border/40">
          {data.actions.map((a) => {
            const winPct = Math.round(a.win_rate * 100);
            const basePct = Math.min(100, Math.round(a.baseline * 100));
            const liftPct = Math.round(a.lift * 100);
            return (
              <div key={a.action} className="px-4 py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-content-primary">
                      {ACTION_LABEL[a.action] ?? a.action}
                    </span>
                    <span className="font-mono text-[10px] text-content-faint">
                      {a.wins}/{a.attempts} in {a.window_days}d
                    </span>
                    {a.small_sample ? (
                      <span className="rounded-full bg-elevated px-2 py-0.5 text-[10px] text-content-faint">
                        not enough data yet
                      </span>
                    ) : (
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                          liftPct > 0 ? "bg-emerald-500/10 text-emerald-500" : "bg-red-500/10 text-red-400"
                        }`}
                      >
                        {liftPct > 0 ? "+" : ""}
                        {liftPct}pt vs baseline
                      </span>
                    )}
                  </div>
                  <div className="text-right">
                    <span className="font-mono text-xs tabular-nums text-content-primary">
                      ${a.revenue_recovered.toFixed(2)}
                    </span>
                    <span className="ml-1 text-[10px] text-content-faint">recovered</span>
                    {a.avg_discount_pct != null && (
                      <span className="ml-2 text-[10px] text-content-faint">avg cut {a.avg_discount_pct}%</span>
                    )}
                  </div>
                </div>
                {/* Win-rate bar with the baseline marker */}
                <div className="relative mt-2 h-2 overflow-hidden rounded-full bg-elevated">
                  <div
                    className={`h-full rounded-full ${a.small_sample ? "bg-content-faint/40" : "bg-accent"}`}
                    style={{ width: `${Math.min(100, winPct)}%` }}
                  />
                  <div
                    className="absolute top-0 h-full w-0.5 bg-content-secondary/70"
                    style={{ left: `${basePct}%` }}
                    title={`Baseline: ${basePct}% chance of selling anyway`}
                  />
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
