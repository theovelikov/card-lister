import type { FeesSummary } from "@/types";
import { Loader2, RefreshCw, Wallet } from "lucide-react";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import { SEGMENT_PALETTE, tooltipStyle } from "./charts/chartTheme";

const FEE_LABEL: Record<string, string> = {
  FINAL_VALUE_FEE: "Final value fee",
  FINAL_VALUE_FEE_FIXED_PER_ORDER: "Fixed per-order fee",
  AD_FEE: "Ad fees",
  INTERNATIONAL_FEE: "International fee",
  REGULATORY_OPERATING_FEE: "Regulatory fee",
  TOTAL_FEES: "Fees (order total)",
};

interface FeesBreakdownCardProps {
  fees?: FeesSummary;
  rangeLabel: string;
  syncing: boolean;
  onSync: () => void;
}

function Stat({ label, value, accent }: { label: string; value: string; accent?: boolean }) {
  return (
    <div>
      <p
        className={`font-mono text-base font-semibold tabular-nums ${accent ? "text-emerald-500" : "text-content-primary"}`}
      >
        {value}
      </p>
      <p className="text-[10px] uppercase tracking-wider text-content-faint">{label}</p>
    </div>
  );
}

export function FeesBreakdownCard({ fees, rangeLabel, syncing, onSync }: FeesBreakdownCardProps) {
  const costItems = fees?.has_data
    ? [
        ...(fees.breakdown ?? []).map((b) => ({ label: FEE_LABEL[b.fee_type] ?? b.fee_type, amount: b.amount })),
        { label: "Shipping labels", amount: fees.shipping_cost ?? 0 },
        { label: "Refunds", amount: fees.refunds ?? 0 },
      ]
        .filter((c) => c.amount > 0)
        .sort((a, b) => b.amount - a.amount)
    : [];
  const totalCosts = costItems.reduce((s, c) => s + c.amount, 0);

  return (
    <div className="rounded-xl border border-border bg-surface">
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
        <div className="flex items-center gap-2">
          <Wallet size={14} className="text-accent" />
          <h3 className="text-sm font-semibold text-content-primary">Net proceeds</h3>
          <span className="text-xs text-content-faint">{rangeLabel} · after eBay fees, labels & refunds</span>
        </div>
        <button
          onClick={onSync}
          disabled={syncing}
          className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
        >
          {syncing ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
          {syncing ? "Syncing..." : "Sync fees"}
        </button>
      </div>

      {!fees?.has_data ? (
        <p className="px-4 py-8 text-center text-xs text-content-faint">
          No fee data yet — sync to pull eBay transaction fees, shipping label costs, and refunds, and see what you
          actually keep per order.
        </p>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-4 px-4 py-3 sm:grid-cols-4">
            <Stat label="Gross" value={`$${(fees.gross_revenue ?? 0).toFixed(2)}`} />
            <Stat
              label="Costs"
              value={`-$${((fees.total_fees ?? 0) + (fees.shipping_cost ?? 0) + (fees.refunds ?? 0)).toFixed(2)}`}
            />
            <Stat label="Net proceeds" value={`$${(fees.net_proceeds ?? 0).toFixed(2)}`} accent />
            <Stat
              label="Margin (pre-cost)"
              value={fees.net_margin != null ? `${(fees.net_margin * 100).toFixed(1)}%` : "—"}
            />
          </div>
          <div className="px-4 pb-4">
            <div className="flex flex-wrap items-center gap-6">
              <div className="h-44 w-44 shrink-0">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={costItems}
                      dataKey="amount"
                      nameKey="label"
                      innerRadius="55%"
                      outerRadius="90%"
                      paddingAngle={2}
                      strokeWidth={0}
                    >
                      {costItems.map((c, i) => (
                        <Cell key={c.label} fill={SEGMENT_PALETTE[i % SEGMENT_PALETTE.length]} />
                      ))}
                    </Pie>
                    <Tooltip {...tooltipStyle()} formatter={(v: number) => [`$${Number(v).toFixed(2)}`, undefined]} />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              <div className="min-w-0 flex-1 space-y-1.5">
                {costItems.map((c, i) => (
                  <div key={c.label} className="flex items-center gap-2 text-xs">
                    <span
                      className="h-2.5 w-2.5 shrink-0 rounded-full"
                      style={{ background: SEGMENT_PALETTE[i % SEGMENT_PALETTE.length] }}
                    />
                    <span className="min-w-0 flex-1 truncate text-content-secondary">{c.label}</span>
                    <span className="font-mono tabular-nums text-content-muted">${c.amount.toFixed(2)}</span>
                    <span className="w-10 text-right font-mono text-[10px] tabular-nums text-content-faint">
                      {totalCosts ? Math.round((c.amount / totalCosts) * 100) : 0}%
                    </span>
                  </div>
                ))}
              </div>
            </div>
            <p className="pt-2 text-[10px] text-content-faint">
              Net proceeds ≠ profit — card acquisition cost isn't tracked. Covers {fees.orders_covered}/
              {fees.orders_total} orders in this window.
            </p>
          </div>
        </>
      )}
    </div>
  );
}
