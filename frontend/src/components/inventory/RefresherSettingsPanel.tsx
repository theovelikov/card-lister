import NumberInput from "@/components/ui/NumberInput";
import type { RefresherSettingsData } from "@/types";

interface RefresherSettingsPanelProps {
  settings: RefresherSettingsData;
  onUpdate: <K extends keyof RefresherSettingsData>(key: K, value: RefresherSettingsData[K]) => void;
}

export function RefresherSettingsPanel({ settings, onUpdate }: RefresherSettingsPanelProps) {
  return (
    <div className="mt-3 rounded-xl border border-border bg-surface p-5">
      <div className="flex flex-wrap items-end gap-6">
        <div>
          <label className="mb-1 block text-xs font-medium text-content-muted">Threshold (days)</label>
          <NumberInput
            value={settings.threshold_days}
            onChange={(v) => onUpdate("threshold_days", v ?? 90)}
            min={30}
            max={365}
            step={1}
            className="w-24"
          />
          <p className="mt-0.5 text-[10px] text-content-faint">30–365 days</p>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-content-muted">Skip if views over</label>
          <NumberInput
            value={settings.skip_views_over ?? undefined}
            onChange={(v) => onUpdate("skip_views_over", v ?? null)}
            min={0}
            step={1}
            placeholder="off"
            className="w-24"
          />
          <p className="mt-0.5 text-[10px] text-content-faint">blank = off</p>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-content-muted">Skip if watchers over</label>
          <NumberInput
            value={settings.skip_watchers_over ?? undefined}
            onChange={(v) => onUpdate("skip_watchers_over", v ?? null)}
            min={0}
            step={1}
            placeholder="off"
            className="w-24"
          />
          <p className="mt-0.5 text-[10px] text-content-faint">blank = off</p>
        </div>

        <label className="flex cursor-pointer items-center gap-2 pb-1 text-xs text-content-secondary">
          <input
            type="checkbox"
            checked={settings.skip_with_sales}
            onChange={(e) => onUpdate("skip_with_sales", e.target.checked)}
            className="accent-accent"
          />
          Skip listings with sales
        </label>
      </div>

      {/* Auto daily job — only relevant when daily auto-refresh is on */}
      <div className="mt-4 border-t border-border pt-4">
        <p className="mb-2 text-xs font-medium text-content-secondary">Automatic daily refresh</p>
        <p className="mb-3 text-[11px] leading-relaxed text-content-faint">
          When enabled, once a day this does exactly what <span className="font-medium">Refresh All</span> does: relists
          every stale listing (past the Threshold above) that&apos;s safe to relist — no sales and traffic within the
          skip gates — and gently soft-reindexes the ones still getting traffic. Each listing it touches rests for the
          cooldown before it&apos;s eligible again.
        </p>
        <div className="flex flex-wrap items-end gap-6">
          <div>
            <label className="mb-1 block text-xs font-medium text-content-muted">Cooldown (days)</label>
            <NumberInput
              value={settings.cooldown_days}
              onChange={(v) => onUpdate("cooldown_days", v ?? 14)}
              min={1}
              max={90}
              step={1}
              className="w-24"
            />
            <p className="mt-0.5 text-[10px] text-content-faint">before re-doing it</p>
          </div>
        </div>
      </div>
    </div>
  );
}
