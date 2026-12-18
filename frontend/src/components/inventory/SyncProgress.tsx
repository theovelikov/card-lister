import type { SyncStatus } from "@/lib/api";
import { Loader2 } from "lucide-react";

/**
 * Live sync-progress pill: spinner + current step label, plus a thin
 * determinate bar when a total is known (e.g. "page 25/32"). Renders nothing
 * when idle. Mirrors the existing batch-progress pill styling.
 */
export function SyncProgress({ status, className = "" }: { status: SyncStatus | null; className?: string }) {
  if (!status) return null;

  const showBar = status.total > 1;
  const pct = showBar ? Math.min(100, Math.round((status.current / status.total) * 100)) : 0;

  return (
    <div
      className={`flex flex-col gap-1.5 rounded-lg border border-accent/20 bg-accent/5 px-4 py-2.5 text-sm text-accent ${className}`}
    >
      <div className="flex items-center gap-2">
        <Loader2 size={14} className="shrink-0 animate-spin" />
        <span className="min-w-0 flex-1 truncate">{status.label || "Syncing…"}</span>
        {showBar && <span className="shrink-0 font-mono text-xs tabular-nums text-accent/80">{pct}%</span>}
      </div>
      {showBar && (
        <div className="h-1 w-full overflow-hidden rounded-full bg-accent/15">
          <div className="h-full rounded-full bg-accent transition-all duration-300" style={{ width: `${pct}%` }} />
        </div>
      )}
    </div>
  );
}
