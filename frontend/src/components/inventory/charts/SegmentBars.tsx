import type { SegmentRow } from "@/types";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { SEGMENT_PALETTE, chartColors, tooltipStyle } from "./chartTheme";
import { EmptyChart } from "./SalesRevenueChart";

/** Horizontal bars of revenue per segment (top 8). */
export function SegmentBars({ rows }: { rows: SegmentRow[] }) {
  const c = chartColors();
  const top = [...rows].sort((a, b) => b.revenue - a.revenue).slice(0, 8);
  if (!top.length) {
    return <EmptyChart label="No segment data yet." />;
  }
  return (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={top} layout="vertical" margin={{ top: 4, right: 16, bottom: 0, left: 8 }}>
        <XAxis type="number" tick={{ fontSize: 10, fill: c.axis }} tickLine={false} axisLine={false} />
        <YAxis
          type="category"
          dataKey="key"
          width={96}
          tick={{ fontSize: 10, fill: c.axis }}
          tickLine={false}
          axisLine={false}
        />
        <Tooltip
          {...tooltipStyle()}
          cursor={{ fill: c.grid, opacity: 0.3 }}
          formatter={(v: number, n: string) => (n === "revenue" ? `$${v.toFixed(2)}` : v)}
        />
        <Bar dataKey="revenue" radius={[0, 4, 4, 0]}>
          {top.map((_, i) => (
            <Cell key={i} fill={SEGMENT_PALETTE[i % SEGMENT_PALETTE.length]} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}
