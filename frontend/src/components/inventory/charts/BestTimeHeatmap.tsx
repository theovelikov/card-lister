import type { BestTimeCell } from "@/types";
import { EmptyChart } from "./SalesRevenueChart";

const DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** Day-of-week × hour heatmap of buyer purchase timing (CSS grid, no chart lib). */
export function BestTimeHeatmap({ grid }: { grid: BestTimeCell[] }) {
  const max = grid.reduce((m, c) => Math.max(m, c.sales), 0);
  if (!max) {
    return <EmptyChart label="Not enough sales history to chart timing." />;
  }
  const lookup = new Map<string, number>();
  for (const cell of grid) lookup.set(`${cell.dow}-${cell.hour}`, cell.sales);

  return (
    // justify-start + fixed cell heights keep the grid inside the card so it
    // never overflows up over the title (the old aspect-square cells grew tall
    // on wide 2-col cards and clipped behind the heading).
    <div className="flex h-full flex-col justify-start gap-y-px pt-1">
      <div className="flex">
        <div className="w-10 shrink-0" />
        <div className="grid flex-1" style={{ gridTemplateColumns: "repeat(24, minmax(0, 1fr))" }}>
          {Array.from({ length: 24 }, (_, h) => (
            <div key={h} className="text-center text-[10px] text-content-muted">
              {h % 6 === 0 ? h : ""}
            </div>
          ))}
        </div>
      </div>
      {DOW.map((label, dow) => (
        <div key={label} className="flex items-center">
          <div className="w-10 shrink-0 pr-1.5 text-right text-[11px] font-medium text-content-secondary">{label}</div>
          <div className="grid flex-1 gap-px" style={{ gridTemplateColumns: "repeat(24, minmax(0, 1fr))" }}>
            {Array.from({ length: 24 }, (_, hour) => {
              const sales = lookup.get(`${dow}-${hour}`) ?? 0;
              const intensity = sales / max;
              return (
                <div
                  key={hour}
                  title={`${label} ${hour}:00 — ${sales} sold`}
                  className="h-5 rounded-[2px]"
                  style={{
                    // Higher opacity floor (0.3) so low-sale cells read against
                    // the dark card; empty cells get a faint slate fill so the
                    // grid structure stays visible.
                    background:
                      sales > 0
                        ? `rgb(129 140 248 / ${(0.3 + intensity * 0.7).toFixed(3)})`
                        : "rgb(148 163 184 / 0.07)",
                  }}
                />
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}
