import type { DistributionBucket } from "@/types";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { chartColors, tooltipStyle } from "./chartTheme";
import { EmptyChart } from "./SalesRevenueChart";

interface DistributionChartProps {
  data: DistributionBucket[];
  /** Per-bar colors (cycled). Defaults to the accent color. */
  colors?: string[];
}

/** Generic vertical bar histogram — reused for sell-through, days-to-sell, score. */
export function DistributionChart({ data, colors }: DistributionChartProps) {
  const c = chartColors();
  const total = data.reduce((s, b) => s + b.count, 0);
  if (!total) {
    return <EmptyChart label="No data to chart yet." />;
  }
  const palette = colors ?? [c.accent];
  return (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -16 }}>
        <CartesianGrid stroke={c.grid} strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="label" tick={{ fontSize: 10, fill: c.axis }} tickLine={false} axisLine={false} />
        <YAxis tick={{ fontSize: 10, fill: c.axis }} tickLine={false} axisLine={false} allowDecimals={false} />
        <Tooltip {...tooltipStyle()} cursor={{ fill: c.grid, opacity: 0.3 }} />
        <Bar dataKey="count" radius={[4, 4, 0, 0]}>
          {data.map((_, i) => (
            <Cell key={i} fill={palette[i % palette.length]} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}
