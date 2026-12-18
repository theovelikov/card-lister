import type { ListingDiagnosis, RecommendedAction, SlowDayInsights, SlowDayRecommendation, WowDeltas } from "@/types";
import { ArrowDownRight, ArrowUpRight, CalendarClock, Zap } from "lucide-react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChartCard } from "./charts/ChartCard";
import { chartColors, tooltipStyle } from "./charts/chartTheme";

const WOW_LABELS: { key: string; label: string }[] = [
  { key: "revenue", label: "Revenue" },
  { key: "units", label: "Units" },
  { key: "impressions", label: "Impressions" },
  { key: "views", label: "Views" },
  { key: "ctr", label: "CTR" },
];

function WowChip({ label, delta }: { label: string; delta: number | null }) {
  if (delta == null) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-elevated px-2.5 py-1 text-xs text-content-faint">
        {label} —
      </span>
    );
  }
  const up = delta >= 0;
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium ${
        up ? "bg-emerald-500/10 text-emerald-500" : "bg-red-500/10 text-red-400"
      }`}
    >
      {up ? <ArrowUpRight size={12} /> : <ArrowDownRight size={12} />}
      {label} {up ? "+" : ""}
      {delta}%
    </span>
  );
}

interface SlowDayPanelProps {
  slow?: SlowDayInsights;
  wow?: WowDeltas;
  recs?: SlowDayRecommendation[];
  applying: boolean;
  runAction: (action: RecommendedAction, rows: ListingDiagnosis[]) => void;
  onAdBoost: (rows: ListingDiagnosis[]) => void;
  onMarkdown: (rows: ListingDiagnosis[]) => void;
}

export function SlowDayPanel({ slow, wow, recs, applying, runAction, onAdBoost, onMarkdown }: SlowDayPanelProps) {
  const applyRec = (rec: SlowDayRecommendation) => {
    if (rec.action === "ad_boost") return onAdBoost(rec.items);
    if (rec.action === "markdown") return onMarkdown(rec.items);
    if (rec.action) return runAction(rec.action, rec.items);
  };
  const c = chartColors();
  const slowSet = new Set(slow?.slow_days ?? []);
  const dowData = (slow?.by_dow ?? []).map((d) => ({ ...d, short: d.name.slice(0, 3) }));

  return (
    <div className="space-y-4">
      {/* Week-over-week pulse */}
      {wow?.has_data && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium uppercase tracking-wider text-content-faint">vs last week</span>
          {WOW_LABELS.map(({ key, label }) => (
            <WowChip key={key} label={label} delta={wow.delta_pct?.[key] ?? null} />
          ))}
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCard
          title="Revenue by day of week"
          subtitle={
            slow?.has_data
              ? `Weekday avg $${slow.weekday_avg.toFixed(2)}/day · weekend avg $${slow.weekend_avg.toFixed(2)}/day · ${slow.timezone}`
              : undefined
          }
        >
          {!slow?.has_data ? (
            <p className="py-10 text-center text-xs text-content-faint">No sales in this window yet.</p>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={dowData} margin={{ top: 8, right: 8, bottom: 0, left: -16 }}>
                <CartesianGrid stroke={c.grid} strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="short" tick={{ fontSize: 10, fill: c.axis }} tickLine={false} axisLine={false} />
                <YAxis tick={{ fontSize: 10, fill: c.axis }} tickLine={false} axisLine={false} />
                <Tooltip
                  {...tooltipStyle()}
                  cursor={{ fill: c.grid, opacity: 0.3 }}
                  formatter={(v: number) => [`$${Number(v).toFixed(2)}/day`, "Revenue per day"]}
                />
                <Bar dataKey="rev_per_day" radius={[4, 4, 0, 0]}>
                  {dowData.map((d) => (
                    <Cell key={d.dow} fill={slowSet.has(d.dow) ? "rgb(239 68 68)" : c.accent} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          )}
        </ChartCard>

        {/* Recommendations */}
        <div className="rounded-xl border border-border bg-surface">
          <div className="flex items-center gap-2 border-b border-border px-4 py-3">
            <CalendarClock size={14} className="text-accent" />
            <h3 className="text-sm font-semibold text-content-primary">Slow-day playbook</h3>
            {slowSet.size > 0 && slow && (
              <span className="text-xs text-content-faint">
                Slow:{" "}
                {slow.by_dow
                  .filter((d) => slowSet.has(d.dow))
                  .map((d) => d.name.slice(0, 3))
                  .join(", ")}
              </span>
            )}
          </div>
          {!recs?.length ? (
            <p className="px-4 py-8 text-center text-xs text-content-faint">
              No recommendations yet — sync analytics and run a price audit to light this up.
            </p>
          ) : (
            <div className="divide-y divide-border/40">
              {recs.map((rec) => (
                <div key={rec.id} className="flex items-start justify-between gap-3 px-4 py-3">
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-content-primary">{rec.title}</p>
                    <p className="mt-0.5 text-xs text-content-muted">{rec.detail}</p>
                  </div>
                  {rec.enabled && rec.action ? (
                    <button
                      onClick={() => applyRec(rec)}
                      disabled={applying || !rec.items.length}
                      className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-accent-hover disabled:opacity-60"
                    >
                      <Zap size={12} />
                      Apply ({rec.count})
                    </button>
                  ) : (
                    <span className="shrink-0 rounded-full bg-elevated px-2.5 py-1 text-[10px] font-medium uppercase tracking-wider text-content-faint">
                      Coming soon
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
