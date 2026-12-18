import NumberInput from "@/components/ui/NumberInput";
import Select, { type SelectOption } from "@/components/ui/Select";
import Toggle from "@/components/ui/Toggle";
import { Info } from "lucide-react";
import { useMemo } from "react";
import { useOutletContext } from "react-router-dom";
import type { SettingsOutletContext } from "../SettingsPage";

const PRICE_SOURCE_DESCRIPTIONS: Record<string, string> = {
  market: "TCGPlayer verified recent sales average",
  low: "Lowest current TCGPlayer listing",
  mid: "Midpoint of TCGPlayer range",
  high: "Highest current TCGPlayer listing",
};

export default function PricingTab() {
  const { s, update } = useOutletContext<SettingsOutletContext>();

  const priceSourceOptions = useMemo<SelectOption[]>(
    () => [
      { label: "TCGPlayer Market", value: "market" },
      { label: "TCGPlayer Low", value: "low" },
      { label: "TCGPlayer Mid", value: "mid" },
      { label: "TCGPlayer High", value: "high" },
    ],
    []
  );

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold text-content-primary">Pricing</h2>
        <p className="mt-1 text-sm text-content-muted">How prices are auto-calculated from TCGPlayer data.</p>
      </div>

      <div className="grid grid-cols-3 gap-6">
        <div>
          <label className="block text-sm font-medium text-content-secondary">Price Source</label>
          <Select
            options={priceSourceOptions}
            value={s.pricing_rule}
            onChange={(val) => {
              if (val) update({ pricing_rule: val });
            }}
            isSearchable={false}
            className="mt-1"
          />
          {PRICE_SOURCE_DESCRIPTIONS[s.pricing_rule] && (
            <div className="mt-2 flex items-start gap-1.5 text-xs text-content-muted">
              <Info size={12} className="mt-0.5 flex-shrink-0" />
              {PRICE_SOURCE_DESCRIPTIONS[s.pricing_rule]}
            </div>
          )}
        </div>

        <div>
          <label className="block text-sm font-medium text-content-secondary">Price Adjustment ($)</label>
          <NumberInput
            value={s.pricing_adjustment}
            onChange={(val) => update({ pricing_adjustment: val ?? 0 })}
            step={0.01}
            prefix="$"
            className="mt-1"
          />
          <p className="mt-1 text-xs text-content-faint">Added to base price. Use negative for discount.</p>
        </div>

        <div>
          <label className="block text-sm font-medium text-content-secondary">Floor Price ($)</label>
          <NumberInput
            value={s.floor_price}
            onChange={(val) => update({ floor_price: val ?? 0 })}
            step={0.01}
            min={0}
            prefix="$"
            className="mt-1"
          />
          <p className="mt-1 text-xs text-content-faint">Minimum listing price for any card.</p>
        </div>
      </div>

      <div className="flex items-center justify-between rounded-lg border border-border bg-inset p-4">
        <div>
          <p className="text-sm font-medium text-content-primary">Round to .99</p>
          <p className="mt-0.5 text-xs text-content-muted">Auto-calculated prices round up to the next .99</p>
        </div>
        <Toggle checked={s.round_to_99 ?? true} onChange={(v) => update({ round_to_99: v })} />
      </div>
    </div>
  );
}
