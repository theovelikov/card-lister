import { StatTile } from "@/components/ui/StatTile";
import { relativeTime } from "@/lib/format";
import type { RefresherLastRun, RefresherRunResult, RefresherSettingsData } from "@/types";
import { Clock, Loader2, Play, Search as SearchIcon, Sparkles, Zap } from "lucide-react";

interface AutoReindexerPanelProps {
  settings: RefresherSettingsData;
  lastRun: RefresherLastRun | null;
  autoRunning: boolean;
  dryRunResult: RefresherRunResult | null;
  onRun: (dryRun: boolean) => void;
  onDismiss: () => void;
  onToggleAuto: (enabled: boolean) => void;
}

export function AutoReindexerPanel({
  settings,
  lastRun,
  autoRunning,
  dryRunResult,
  onRun,
  onDismiss,
  onToggleAuto,
}: AutoReindexerPanelProps) {
  const enabled = settings.auto_refresh_enabled;

  return (
    <div className="mt-3 overflow-hidden rounded-xl border border-border bg-surface">
      {/* Header */}
      <div className="from-accent/8 flex items-start justify-between gap-4 border-b border-border bg-gradient-to-r to-transparent px-5 py-4">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent/15">
            <Sparkles size={18} className="text-accent" />
          </div>
          <div>
            <h3 className="flex items-center gap-2 text-sm font-semibold text-content-primary">
              Automatic re-indexer
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                  enabled
                    ? "bg-green-500/15 text-green-600 dark:text-green-400"
                    : "bg-content-faint/15 text-content-faint"
                }`}
              >
                {enabled ? "On · daily" : "Off"}
              </span>
            </h3>
            <p className="mt-1 max-w-xl text-xs leading-relaxed text-content-muted">
              Once a day, does what <span className="font-medium">Refresh All</span> does:{" "}
              <span className="font-medium text-amber-500">relists</span> every stale listing that&apos;s safe to relist
              (no sales, low traffic) for a fresh listing, and gently{" "}
              <span className="font-medium text-accent">soft-reindexes</span> the ones still getting traffic.
            </p>
          </div>
        </div>

        {/* Enable toggle — controls the automatic daily run */}
        <button
          type="button"
          role="switch"
          aria-checked={enabled}
          onClick={() => onToggleAuto(!enabled)}
          className="flex shrink-0 items-center gap-2.5 rounded-lg px-1 py-1 text-xs font-medium text-content-secondary transition-colors hover:text-content-primary"
        >
          <span className="whitespace-nowrap">Auto-refresh daily</span>
          <span
            className={`relative inline-flex h-5 w-9 items-center rounded-full transition-colors ${
              enabled ? "bg-accent" : "bg-content-faint/30"
            }`}
          >
            <span
              className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
                enabled ? "translate-x-4" : "translate-x-0.5"
              }`}
            />
          </span>
        </button>
      </div>

      {/* Config + last run */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 px-5 py-3 text-[11px] text-content-faint">
        <span className="inline-flex items-center gap-1 rounded-md bg-inset px-2 py-1">
          <Zap size={11} className="text-amber-500" /> relist stale ≥ {settings.threshold_days}d
        </span>
        <span className="inline-flex items-center gap-1 rounded-md bg-inset px-2 py-1">
          <Clock size={11} /> {settings.cooldown_days}d cooldown
        </span>
        {lastRun && (
          <span className="ml-auto inline-flex items-center gap-1.5 text-content-muted">
            <Clock size={11} />
            Last run {relativeTime(Date.parse(lastRun.ran_at) / 1000)} · {lastRun.soft_reindexed} reindexed,{" "}
            {lastRun.hard_refreshed} relisted
          </span>
        )}
      </div>

      {/* Actions */}
      <div className="flex flex-wrap items-center gap-2.5 px-5 pb-4">
        <button
          onClick={() => onRun(true)}
          disabled={autoRunning}
          className="inline-flex items-center gap-2 rounded-lg border border-border px-4 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
        >
          {autoRunning ? <Loader2 size={15} className="animate-spin" /> : <SearchIcon size={15} />}
          Preview plan
        </button>
        <button
          onClick={() => onRun(false)}
          disabled={autoRunning}
          className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white shadow-md shadow-accent/25 transition-colors hover:bg-accent-hover disabled:opacity-60"
        >
          {autoRunning ? <Loader2 size={15} className="animate-spin" /> : <Play size={15} />}
          Run now
        </button>
        <span className="text-[11px] text-content-faint">
          Preview is a dry run — counts only, no eBay changes. Run now applies the plan immediately.
        </span>
      </div>

      {/* Plan / result breakdown */}
      {dryRunResult && (
        <div className="border-t border-border bg-inset/40 px-5 py-4">
          <div className="mb-2.5 flex items-center justify-between">
            <p className="text-xs font-semibold text-content-secondary">
              {dryRunResult.dry_run ? "Planned this run" : "Last run result"}
              <span className="ml-2 font-normal text-content-faint">
                {dryRunResult.candidates.toLocaleString()} stale candidate
                {dryRunResult.candidates !== 1 ? "s" : ""} scanned
              </span>
            </p>
            <button onClick={onDismiss} className="text-[11px] text-content-faint hover:text-content-secondary">
              Dismiss
            </button>
          </div>
          <div className="grid grid-cols-3 gap-2.5">
            <StatTile
              label="Soft reindex"
              value={(dryRunResult.soft ?? dryRunResult.soft_reindexed ?? 0).toLocaleString()}
              tone="soft"
              hint="keeps listing"
            />
            <StatTile
              label="Hard relist"
              value={(dryRunResult.hard ?? dryRunResult.hard_refreshed ?? 0).toLocaleString()}
              tone="hard"
              hint="fresh listing"
            />
            <StatTile
              label="On cooldown"
              value={dryRunResult.skipped_cooldown.toLocaleString()}
              tone="muted"
              hint="skipped — done recently"
            />
          </div>
          {dryRunResult.dry_run && (dryRunResult.soft ?? 0) + (dryRunResult.hard ?? 0) > 0 && (
            <p className="mt-2.5 text-[11px] text-content-faint">
              Looks good? Press <span className="font-medium text-content-secondary">Run now</span> to apply, or enable{" "}
              <span className="font-medium text-content-secondary">Auto-refresh daily</span> above to let it run on its
              own.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
