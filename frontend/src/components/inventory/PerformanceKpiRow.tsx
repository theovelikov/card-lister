import type { PortfolioKpis, WowDeltas } from "@/types";
import {
  ArrowDownRight,
  ArrowUpRight,
  BarChart3,
  CircleDollarSign,
  Clock,
  MousePointerClick,
  Target,
  TrendingUp,
} from "lucide-react";

type Bench = "good" | "ok" | "poor";

// eBay rule-of-thumb ranges so a bare percentage reads as good/ok/poor at a
// glance. Deliberately conservative and only applied to traffic rates whose
// healthy bands are roughly known — not to store-specific metrics.
function benchOf(metric: "ctr" | "conversion", v: number | null | undefined): Bench | null {
  if (v == null) return null;
  if (metric === "ctr") return v >= 2 ? "good" : v >= 1 ? "ok" : "poor";
  return v >= 3 ? "good" : v >= 1 ? "ok" : "poor"; // conversion
}

const BENCH_COLOR: Record<Bench, string> = {
  good: "bg-emerald-500",
  ok: "bg-amber-500",
  poor: "bg-red-500",
};
const BENCH_TIP = {
  ctr: "eBay rule of thumb: good ≥2%, ok ≥1%",
  conversion: "eBay rule of thumb: good ≥3%, ok ≥1%",
} as const;

/** Compact week-over-week delta shown under a KPI value. */
function DeltaText({ delta }: { delta: number | null }) {
  if (delta == null) return null;
  const up = delta >= 0;
  return (
    <span
      className={`inline-flex items-center gap-0.5 text-[10px] font-medium ${up ? "text-emerald-500" : "text-red-400"}`}
      title="vs previous 7 days"
    >
      {up ? <ArrowUpRight size={11} /> : <ArrowDownRight size={11} />}
      {up ? "+" : ""}
      {delta}%
    </span>
  );
}

export function PerformanceKpiRow({ kpis, wow }: { kpis: PortfolioKpis; wow?: WowDeltas }) {
  // WoW deltas are a fixed last-7-vs-prior-7 trend, surfaced here so the
  // most-viewed panel reads as a signal ("CTR down 30% this week") not a
  // context-free number. Only metrics WoW actually tracks get a delta.
  const delta = wow?.has_data ? wow.delta_pct : undefined;
  const cards = [
    {
      label: "Sales",
      value: (kpis.total_sales ?? 0).toLocaleString(),
      icon: BarChart3,
      cls: "text-content-primary",
      bg: "bg-overlay/5",
      delta: delta?.units ?? null,
    },
    {
      label: "Revenue",
      value: `$${(kpis.revenue ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`,
      icon: CircleDollarSign,
      cls: "text-amber-400",
      bg: "bg-amber-500/8",
      delta: delta?.revenue ?? null,
    },
    {
      label: "Sell-through",
      value: `${Math.round((kpis.avg_sell_through ?? 0) * 100)}%`,
      icon: TrendingUp,
      cls: "text-emerald-500",
      bg: "bg-emerald-500/8",
      delta: null,
    },
    {
      label: "Avg days to sell",
      value: kpis.avg_days_to_sell ? `${kpis.avg_days_to_sell}d` : "—",
      icon: Clock,
      cls: "text-blue-400",
      bg: "bg-blue-500/8",
      delta: null,
    },
    {
      label: "CTR",
      value: kpis.portfolio_ctr ? `${kpis.portfolio_ctr.toFixed(1)}%` : "—",
      icon: MousePointerClick,
      cls: "text-accent",
      bg: "bg-accent/8",
      delta: delta?.ctr ?? null,
      bench: benchOf("ctr", kpis.portfolio_ctr),
      benchTip: BENCH_TIP.ctr,
    },
    {
      label: "Conversion",
      value: kpis.portfolio_conversion ? `${kpis.portfolio_conversion.toFixed(1)}%` : "—",
      icon: Target,
      cls: "text-purple-400",
      bg: "bg-purple-500/8",
      delta: null,
      bench: benchOf("conversion", kpis.portfolio_conversion),
      benchTip: BENCH_TIP.conversion,
    },
  ];

  return (
    <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
      {cards.map((s) => (
        <div key={s.label} className={`rounded-lg border border-border/60 ${s.bg} px-4 py-3`}>
          <div className="mb-1 flex items-center gap-1.5">
            <s.icon size={12} className={s.cls} />
            <span className="text-[10px] font-medium uppercase tracking-wider text-content-faint">{s.label}</span>
          </div>
          <p className={`font-mono text-lg font-bold tabular-nums ${s.cls}`}>{s.value}</p>
          {(s.delta != null || s.bench) && (
            <div className="mt-1 flex items-center gap-1.5">
              <DeltaText delta={s.delta} />
              {s.bench && (
                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${BENCH_COLOR[s.bench]}`} title={s.benchTip} />
              )}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
