import type { AccountTimeseries, PerformanceEvent } from "@/types";
import { useMemo, useState } from "react";
import { Area, AreaChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChartCard } from "./ChartCard";
import { EmptyChart } from "./SalesRevenueChart";
import { chartColors, tooltipStyle } from "./chartTheme";
import { eventReferenceAreas, eventReferenceLines } from "./eventAnnotationElements";
import { EventLegend } from "./eventAnnotations";
import { buildTrendRows } from "./trendRows";

type Metric = "impressions" | "views" | "ctr" | "conversion" | "promoted_share";

const METRICS: { key: Metric; label: string }[] = [
  { key: "impressions", label: "Impressions" },
  { key: "views", label: "Views" },
  { key: "ctr", label: "CTR" },
  { key: "conversion", label: "Conv." },
  { key: "promoted_share", label: "Promoted %" },
];

const SUBTITLE: Record<Metric, string> = {
  impressions: "Daily search impressions — organic + promoted",
  views: "Daily listing views — organic + promoted (ad clicks)",
  ctr: "Click-through rate (views ÷ impressions)",
  conversion: "Sales conversion (sales ÷ views)",
  promoted_share: "Promoted share of daily impressions — collapses when the ad rate is cut",
};

// Tooltip series labels for the stacked views.
const SERIES_LABEL: Record<string, string> = {
  impressions: "Organic",
  promoted: "Promoted",
  views: "Views",
  organic_views: "Organic views",
  promoted_views: "Promoted views",
};

/**
 * Account-wide traffic over time — the in-app version of eBay Seller Hub's
 * impressions chart. Impressions stack organic (the __ACCOUNT__ series) over
 * promoted (ad_metrics_daily); views split organic/promoted when ad-click data
 * exists. Event markers (rate changes, mass relists, sync gaps) come from the
 * dashboard events feed. Filters the retained history client-side.
 */
export function ImpressionsTrendChart({
  data,
  range,
  events = [],
  adsThrough,
  className = "",
}: {
  data?: AccountTimeseries;
  range: number;
  events?: PerformanceEvent[];
  adsThrough?: string | null;
  className?: string;
}) {
  const [metric, setMetric] = useState<Metric>("impressions");
  const c = chartColors();

  const rows = useMemo(() => (data ? buildTrendRows(data, range, adsThrough) : []), [data, range, adsThrough]);
  const dates = useMemo(() => rows.map((r) => r.date), [rows]);
  const hasViewSplit = rows.some((r) => r.promoted_views !== null && r.promoted_views > 0);

  const toggle = (
    <div className="scrollbar-none flex max-w-full overflow-x-auto rounded-lg border border-border p-0.5">
      {METRICS.map((mt) => (
        <button
          key={mt.key}
          onClick={() => setMetric(mt.key)}
          className={`shrink-0 whitespace-nowrap rounded-md px-2 py-1.5 text-[11px] font-medium transition-colors md:py-0.5 ${
            metric === mt.key ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
          }`}
        >
          {mt.label}
        </button>
      ))}
    </div>
  );

  const isPct = metric === "ctr" || metric === "conversion" || metric === "promoted_share";
  let subtitle = SUBTITLE[metric];
  if (metric === "views" && !hasViewSplit) {
    subtitle = "Daily listing views — promoted/organic split needs an ad-metrics resync";
  }

  const annotations = (yAxisId?: string) => [
    ...eventReferenceAreas(events, dates, yAxisId ? { yAxisId } : undefined),
    ...eventReferenceLines(events, dates, yAxisId ? { yAxisId } : undefined),
  ];

  return (
    <ChartCard title="Traffic over time" subtitle={subtitle} right={toggle} height={280} className={className}>
      {!rows.length ? (
        <EmptyChart label="No traffic history yet — Sync eBay analytics to populate it." />
      ) : (
        <div className="flex h-full flex-col">
          <div className="min-h-0 flex-1">
            <ResponsiveContainer width="100%" height="100%">
              {isPct ? (
                <LineChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
                  <CartesianGrid stroke={c.grid} strokeDasharray="3 3" vertical={false} />
                  <XAxis
                    dataKey="date"
                    tick={{ fontSize: 10, fill: c.axis }}
                    tickLine={false}
                    axisLine={false}
                    minTickGap={28}
                  />
                  <YAxis tick={{ fontSize: 10, fill: c.axis }} tickLine={false} axisLine={false} width={40} unit="%" />
                  <Tooltip {...tooltipStyle()} formatter={(v: number) => `${Number(v).toFixed(2)}%`} />
                  {annotations()}
                  <Line type="monotone" dataKey={metric} stroke={c.accent} strokeWidth={2} dot={false} />
                </LineChart>
              ) : (
                <AreaChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
                  <CartesianGrid stroke={c.grid} strokeDasharray="3 3" vertical={false} />
                  <XAxis
                    dataKey="date"
                    tick={{ fontSize: 10, fill: c.axis }}
                    tickLine={false}
                    axisLine={false}
                    minTickGap={28}
                  />
                  <YAxis tick={{ fontSize: 10, fill: c.axis }} tickLine={false} axisLine={false} width={44} />
                  <Tooltip
                    {...tooltipStyle()}
                    formatter={(v: number, n: string) => [Number(v).toLocaleString(), SERIES_LABEL[n] ?? n]}
                  />
                  {annotations()}
                  {metric === "impressions" && (
                    <>
                      <Area
                        type="monotone"
                        dataKey="impressions"
                        stackId="1"
                        stroke={c.accent}
                        fill={c.accent}
                        fillOpacity={0.2}
                        strokeWidth={2}
                      />
                      <Area
                        type="monotone"
                        dataKey="promoted"
                        stackId="1"
                        stroke={c.blue}
                        fill={c.blue}
                        fillOpacity={0.2}
                        strokeWidth={2}
                      />
                    </>
                  )}
                  {metric === "views" && hasViewSplit && (
                    <>
                      <Area
                        type="monotone"
                        dataKey="organic_views"
                        stackId="1"
                        stroke={c.accent}
                        fill={c.accent}
                        fillOpacity={0.2}
                        strokeWidth={2}
                      />
                      <Area
                        type="monotone"
                        dataKey="promoted_views"
                        stackId="1"
                        stroke={c.blue}
                        fill={c.blue}
                        fillOpacity={0.2}
                        strokeWidth={2}
                      />
                    </>
                  )}
                  {metric === "views" && !hasViewSplit && (
                    <Area
                      type="monotone"
                      dataKey="views"
                      stroke={c.accent}
                      fill={c.accent}
                      fillOpacity={0.2}
                      strokeWidth={2}
                    />
                  )}
                </AreaChart>
              )}
            </ResponsiveContainer>
          </div>
          <EventLegend events={events} seriesDates={dates} />
        </div>
      )}
    </ChartCard>
  );
}
