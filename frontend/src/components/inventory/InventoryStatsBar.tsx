import type { InventoryStats } from "@/types";

interface InventoryStatsBarProps {
  stats: InventoryStats;
  filteredCount: number;
}

export function InventoryStatsBar({ stats, filteredCount }: InventoryStatsBarProps) {
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {[
        { label: "Total Cards", value: stats.total },
        { label: "Available", value: stats.available },
        { label: "Sold", value: stats.sold },
        { label: "Listings", value: filteredCount },
      ].map((s) => (
        <div key={s.label} className="flex items-baseline gap-2 rounded-lg border border-border bg-inset px-4 py-2">
          <p className="font-mono text-lg font-semibold tabular-nums text-content-primary">
            {s.value.toLocaleString()}
          </p>
          <p className="text-xs text-content-muted">{s.label}</p>
        </div>
      ))}
    </div>
  );
}
