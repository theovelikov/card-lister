import type { PerformanceEvent, SalesTimePoint } from "@/types";
import { Area, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { chartColors, tooltipStyle } from "./chartTheme";
import { eventReferenceLines } from "./eventAnnotationElements";
import { EventLegend } from "./eventAnnotations";

/** Revenue (area, left axis) + units sold (line, right axis) over time. */
export function SalesRevenueChart({ data, events = [] }: { data: SalesTimePoint[]; events?: PerformanceEvent[] }) {
  const c = chartColors();
  if (!data.length) {
    return <EmptyChart label="No sales in this range yet." />;
  }
  const dates = data.map((d) => d.date);
  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1">
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
            <CartesianGrid stroke={c.grid} strokeDasharray="3 3" vertical={false} />
            <XAxis
              dataKey="date"
              tick={{ fontSize: 10, fill: c.axis }}
              tickLine={false}
              axisLine={false}
              minTickGap={24}
            />
            <YAxis yAxisId="rev" tick={{ fontSize: 10, fill: c.axis }} tickLine={false} axisLine={false} width={48} />
            <YAxis
              yAxisId="units"
              orientation="right"
              tick={{ fontSize: 10, fill: c.axis }}
              tickLine={false}
              axisLine={false}
              width={28}
            />
            <Tooltip
              {...tooltipStyle()}
              formatter={(v: number, n: string) => (n === "revenue" ? `$${v.toFixed(2)}` : v)}
            />
            {eventReferenceLines(events, dates, { yAxisId: "rev" })}
            <Area
              yAxisId="rev"
              type="monotone"
              dataKey="revenue"
              stroke={c.accent}
              fill={c.accent}
              fillOpacity={0.15}
              strokeWidth={2}
            />
            <Line yAxisId="units" type="monotone" dataKey="units" stroke={c.green} strokeWidth={1.5} dot={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <EventLegend events={events} seriesDates={dates} />
    </div>
  );
}

export function EmptyChart({ label }: { label: string }) {
  return <div className="flex h-full items-center justify-center text-center text-xs text-content-faint">{label}</div>;
}
