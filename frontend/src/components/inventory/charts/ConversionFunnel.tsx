import type { ConversionFunnel as FunnelData } from "@/types";
import { EmptyChart } from "./SalesRevenueChart";

/** Impressions → views → sales as stepped stats with stage-to-stage rates.
 * Not proportional bars: the three metrics differ by orders of magnitude
 * (impressions ≫ views ≫ sales), so a shared scale just hides views/sales. */
export function ConversionFunnel({ funnel }: { funnel: FunnelData }) {
  if (!funnel?.has_data) {
    return <EmptyChart label="Sync analytics to populate the traffic funnel." />;
  }

  const stages = [
    { label: "Impressions", value: funnel.impressions },
    { label: "Views", value: funnel.views, rate: funnel.ctr, rateLabel: "CTR" },
    { label: "Attributed sales", value: funnel.sales, rate: funnel.conversion, rateLabel: "Conversion" },
  ];

  return (
    <div className="flex h-full flex-col justify-center">
      {stages.map((s, i) => (
        <div key={s.label}>
          {i > 0 && (
            <div className="my-2">
              <div className="h-px w-full bg-border" />
              <div className="mt-1.5 text-center text-[11px] tabular-nums text-content-faint">
                ↓ {s.rateLabel} {(s.rate ?? 0).toFixed(1)}%
              </div>
            </div>
          )}
          <div className="flex items-baseline justify-between">
            <span className="text-sm font-medium text-content-secondary">{s.label}</span>
            <span className="font-mono text-xl font-semibold tabular-nums text-content-primary">
              {s.value.toLocaleString()}
            </span>
          </div>
        </div>
      ))}
    </div>
  );
}
