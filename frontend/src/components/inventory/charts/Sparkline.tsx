import type { ListingTrendPoint } from "@/types";
import { Line, LineChart, ResponsiveContainer, Tooltip } from "recharts";
import { chartColors, tooltipStyle } from "./chartTheme";

/** Tiny multi-series trend of impressions / views / watchers for one listing. */
export function Sparkline({ series }: { series: ListingTrendPoint[] }) {
  const c = chartColors();
  if (series.length < 2) {
    return (
      <div className="text-[10px] text-content-faint">
        Not enough history yet — trend builds as analytics sync daily.
      </div>
    );
  }
  return (
    <ResponsiveContainer width="100%" height={56}>
      <LineChart data={series} margin={{ top: 4, right: 4, bottom: 0, left: 4 }}>
        <Tooltip {...tooltipStyle()} />
        <Line type="monotone" dataKey="impressions" stroke={c.blue} strokeWidth={1.5} dot={false} />
        <Line type="monotone" dataKey="views" stroke={c.accent} strokeWidth={1.5} dot={false} />
        <Line type="monotone" dataKey="watchers" stroke={c.purple} strokeWidth={1.5} dot={false} />
      </LineChart>
    </ResponsiveContainer>
  );
}
