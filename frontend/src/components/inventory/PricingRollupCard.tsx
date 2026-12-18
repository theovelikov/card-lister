import { getCachedPriceAudit, updateAuditedPrices } from "@/lib/api";
import type { PricingRollup } from "@/types";
import { DollarSign, Loader2 } from "lucide-react";
import { useState } from "react";
import { PriceAuditConfirmModal } from "./PriceAuditConfirmModal";

interface PricingRollupCardProps {
  rollup?: PricingRollup;
  onDone: (updated: number) => void; // toast + recompute hook
}

export function PricingRollupCard({ rollup, onDone }: PricingRollupCardProps) {
  const [updates, setUpdates] = useState<{ item_id: string; price: number }[] | null>(null);
  const [busy, setBusy] = useState(false);

  const prepareReprice = async () => {
    setBusy(true);
    try {
      const audit = await getCachedPriceAudit();
      const list = (audit?.items ?? [])
        .filter((i) => i.direction === "overpriced" && i.target_price != null)
        .map((i) => ({ item_id: i.item_id, price: i.target_price as number }));
      setUpdates(list.length ? list : null);
    } finally {
      setBusy(false);
    }
  };

  const applyReprice = async () => {
    if (!updates) return;
    setBusy(true);
    try {
      const res = await updateAuditedPrices(updates);
      onDone(res.updated ?? updates.length);
    } finally {
      setBusy(false);
      setUpdates(null);
    }
  };

  return (
    <div className="rounded-xl border border-border bg-surface">
      <div className="flex items-center gap-2 border-b border-border px-4 py-3">
        <DollarSign size={14} className="text-accent" />
        <h3 className="text-sm font-semibold text-content-primary">Pricing vs market</h3>
      </div>

      {!rollup?.available ? (
        <p className="px-4 py-8 text-center text-xs text-content-faint">
          No price audit yet — run one from the Price Audit tab to see how your asking prices sit vs market.
        </p>
      ) : rollup.stale ? (
        <p className="px-4 py-8 text-center text-xs text-content-faint">
          The price audit is over a day old — re-run it from the Price Audit tab for current numbers.
        </p>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-4">
          <div>
            <p className="text-sm text-content-primary">
              <span className="font-semibold">{rollup.overpriced_count}</span> listings sit{" "}
              <span className="font-semibold">${(rollup.total_over_market ?? 0).toFixed(2)}</span> over market
              {(rollup.avg_pct_over ?? 0) > 0 && (
                <span className="text-content-muted"> (avg {rollup.avg_pct_over}% over)</span>
              )}
            </p>
            {(rollup.overlap_with_stale ?? 0) > 0 && (
              <p className="mt-0.5 text-xs text-orange-500">
                {rollup.overlap_with_stale} of them are also dead stock — overpriced and invisible is the worst combo.
              </p>
            )}
          </div>
          {(rollup.overpriced_count ?? 0) > 0 && (
            <button
              onClick={prepareReprice}
              disabled={busy}
              className="inline-flex items-center gap-2 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-accent-hover disabled:opacity-60"
            >
              {busy && <Loader2 size={12} className="animate-spin" />}
              Reprice all to target
            </button>
          )}
        </div>
      )}

      {updates && (
        <PriceAuditConfirmModal count={updates.length} onConfirm={applyReprice} onCancel={() => setUpdates(null)} />
      )}
    </div>
  );
}
