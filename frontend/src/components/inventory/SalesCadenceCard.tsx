import type { SalesCadence, SalesCadenceWeek } from "@/types";
import { ArrowDownRight, ArrowUpRight } from "lucide-react";

/** Compact ± delta chip, green up / red down, matching the KPI row. */
function Delta({ delta, title }: { delta: number | null; title?: string }) {
  if (delta == null) return <span className="text-[10px] text-content-faint">—</span>;
  const up = delta >= 0;
  return (
    <span
      className={`inline-flex items-center gap-0.5 text-[10px] font-semibold tabular-nums ${
        up ? "text-emerald-500" : "text-red-400"
      }`}
      title={title}
    >
      {up ? <ArrowUpRight size={11} /> : <ArrowDownRight size={11} />}
      {up ? "+" : ""}
      {delta}%
    </span>
  );
}

function weekLabel(w: SalesCadenceWeek): string {
  // "Jun 22" from the Monday week_start (parse as local, not UTC).
  const [y, m, d] = w.week_start.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** One big number in the headline strip: value, delta chip, caption. */
function Headline({
  label,
  value,
  delta,
  deltaTitle,
  caption,
}: {
  label: string;
  value: string;
  delta: number | null;
  deltaTitle?: string;
  caption: string;
}) {
  return (
    <div className="min-w-[8rem] flex-1">
      <p className="text-[10px] font-semibold uppercase tracking-wider text-content-faint">{label}</p>
      <p className="mt-0.5 flex items-baseline gap-1.5">
        <span className="font-mono text-xl font-bold tabular-nums text-content-primary">{value}</span>
        <Delta delta={delta} title={deltaTitle} />
      </p>
      <p className="text-[10px] text-content-faint">{caption}</p>
    </div>
  );
}

export function SalesCadenceCard({ cadence }: { cadence?: SalesCadence }) {
  if (!cadence?.has_data) return null;

  const weeks = [...cadence.weekly].reverse(); // newest first
  const maxWeekOrders = Math.max(1, ...weeks.map((w) => w.orders));

  // Headline strip: this week so far, last full week, and yesterday — each
  // against its honest comparison (same elapsed days / full week / same
  // weekday last week).
  const thisWeek = weeks.find((w) => w.partial);
  const lastFullWeek = weeks.find((w) => !w.partial);
  const completeDays = cadence.daily.filter((day) => !day.partial);
  const yesterday = completeDays[completeDays.length - 1];

  return (
    <div className="rounded-xl border border-border bg-surface p-4">
      <div className="mb-3">
        <h3 className="text-sm font-semibold text-content-primary">Sales momentum — this week vs last</h3>
        <p className="mt-0.5 text-xs text-content-faint">
          Same weekday vs last week, and week over week — the swings the long-range charts smooth out
        </p>
      </div>
      <div className="mb-4 flex flex-wrap gap-4 rounded-lg border border-border/60 bg-overlay/[0.02] px-3 py-2.5">
        {thisWeek && (
          <Headline
            label="This week"
            value={`${thisWeek.orders} orders`}
            delta={thisWeek.delta_pct}
            deltaTitle={`vs same ${thisWeek.days} days last week`}
            caption={`$${thisWeek.revenue.toFixed(0)} · vs same ${thisWeek.days} days last wk`}
          />
        )}
        {lastFullWeek && (
          <Headline
            label="Last full week"
            value={`${lastFullWeek.orders} orders`}
            delta={lastFullWeek.delta_pct}
            deltaTitle="vs the week before"
            caption={`$${lastFullWeek.revenue.toFixed(0)} · vs week before (${lastFullWeek.prev_orders})`}
          />
        )}
        {yesterday && (
          <Headline
            label={`Yesterday (${yesterday.name})`}
            value={`${yesterday.orders} orders`}
            delta={yesterday.delta_pct}
            deltaTitle={`vs last ${yesterday.name}`}
            caption={`vs last ${yesterday.name} (${yesterday.prev_orders})`}
          />
        )}
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        {/* Week over week */}
        <div>
          <div className="mb-2 flex items-center justify-between">
            <h4 className="text-[11px] font-semibold uppercase tracking-wider text-content-faint">Week over week</h4>
            <span className="text-[10px] text-content-faint">orders · vs prior week</span>
          </div>
          <div className="space-y-1.5">
            {weeks.map((w) => (
              <div key={w.week} className="flex items-center gap-2">
                <span className="w-12 shrink-0 text-[11px] tabular-nums text-content-tertiary">{weekLabel(w)}</span>
                <div className="h-4 flex-1 overflow-hidden rounded bg-overlay/5">
                  <div
                    className={`h-full rounded ${w.partial ? "bg-accent/40" : "bg-accent/70"}`}
                    style={{ width: `${(w.orders / maxWeekOrders) * 100}%` }}
                  />
                </div>
                <span className="w-7 shrink-0 text-right font-mono text-xs font-semibold tabular-nums text-content-primary">
                  {w.orders}
                </span>
                <span className="w-11 shrink-0 text-right font-mono text-[10px] tabular-nums text-content-faint">
                  ${w.revenue.toFixed(0)}
                </span>
                <span className="w-14 shrink-0 whitespace-nowrap text-right tabular-nums md:w-12">
                  <Delta delta={w.delta_pct} title={w.partial ? `vs same ${w.days} days last week` : "vs prior week"} />
                </span>
              </div>
            ))}
          </div>
          {weeks[0]?.partial && (
            <p className="mt-2 text-[10px] text-content-faint">
              Latest week in progress — compared to the same {weeks[0].days} days a week earlier.
            </p>
          )}
        </div>

        {/* Same weekday vs last week */}
        <div>
          <div className="mb-2 flex items-center justify-between">
            <h4 className="text-[11px] font-semibold uppercase tracking-wider text-content-faint">
              This day vs last week
            </h4>
            <span className="text-[10px] text-content-faint">last 14 days</span>
          </div>
          <div className="grid grid-cols-7 gap-1">
            {cadence.daily.map((day) => {
              const down = day.delta_pct != null && day.delta_pct < 0;
              const up = day.delta_pct != null && day.delta_pct >= 0;
              return (
                <div
                  key={day.date}
                  title={`${day.date}: ${day.orders} orders vs ${day.prev_orders} same weekday last week`}
                  className={`flex min-w-0 flex-col items-center overflow-hidden rounded-md border px-0.5 py-1.5 md:px-1 ${
                    day.partial
                      ? "border-dashed border-border"
                      : down
                        ? "border-red-400/30 bg-red-500/5"
                        : up
                          ? "border-emerald-500/30 bg-emerald-500/5"
                          : "border-border/60"
                  }`}
                >
                  <span className="text-[8px] uppercase tracking-tight text-content-faint md:text-[9px] md:tracking-wide">
                    {day.name}
                  </span>
                  <span className="font-mono text-xs font-bold tabular-nums text-content-primary md:text-sm">
                    {day.orders}
                  </span>
                  <span className="text-[8px] tabular-nums text-content-faint md:text-[9px]">/{day.prev_orders}</span>
                  <Delta delta={day.delta_pct} />
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
