import { dismissRepairAlert, getRepairAlert, type RepairAlert } from "@/lib/api";
import { AlertTriangle, Wrench, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

const POLL_MS = 60_000;

interface CountSpec {
  key: keyof RepairAlert["counts"];
  singular: string;
  plural: string;
}

// Only the actionable categories are summarized; "errors" surfaces audit
// failures so they aren't silently swallowed.
const COUNT_SPECS: CountSpec[] = [
  { key: "unmatched_orphans", singular: "unmatched orphan", plural: "unmatched orphans" },
  { key: "oversold_orders", singular: "oversold order", plural: "oversold orders" },
  { key: "duplicate_slots", singular: "duplicate slot", plural: "duplicate slots" },
  { key: "mixed_identity", singular: "listing with mixed cards", plural: "listings with mixed cards" },
  { key: "errors", singular: "error", plural: "errors" },
];

interface RepairAuditBannerProps {
  /** Whether the inventory tab is currently shown — triggers a refetch on show. */
  visible?: boolean;
  /** Opens the existing repair modal (same trigger as the "Repair Orphans" button). */
  onOpenRepair: () => void;
}

/**
 * LOUD danger banner surfacing the nightly repair audit. This is the most
 * serious inventory surface, so it uses a solid red background (not a tint) and
 * only renders when the audit found issues that haven't been dismissed.
 */
export function RepairAuditBanner({ visible = true, onOpenRepair }: RepairAuditBannerProps) {
  const [alert, setAlert] = useState<RepairAlert | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const load = useCallback(async () => {
    try {
      setAlert(await getRepairAlert());
    } catch {
      // Transient failures are fine; the next poll retries.
    }
  }, []);

  // Fetch on mount + when the tab is (re)shown, and poll on an interval.
  useEffect(() => {
    if (!visible) return;
    load();
    timerRef.current = setInterval(load, POLL_MS);
    return () => {
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [visible, load]);

  const handleDismiss = async () => {
    // Optimistically hide; a later poll re-surfaces it once the next nightly
    // run resets `dismissed` (keyed off a fresh last_run_at).
    setAlert((prev) => (prev ? { ...prev, dismissed: true } : prev));
    try {
      await dismissRepairAlert();
    } catch {
      // If the dismiss call fails, the next poll restores the true state.
    }
  };

  if (!alert || !alert.has_issues || alert.dismissed) return null;

  // Alerts persisted before a category existed simply omit its key.
  const parts = COUNT_SPECS.flatMap((spec) => {
    const n = alert.counts[spec.key] ?? 0;
    return n > 0 ? [`${n} ${n === 1 ? spec.singular : spec.plural}`] : [];
  });

  return (
    <div className="mb-4 flex items-start gap-3 rounded-xl border-2 border-red-500 bg-red-600 px-4 py-3 text-white shadow-lg shadow-red-500/30">
      <AlertTriangle size={20} className="mt-0.5 flex-shrink-0 animate-pulse" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-bold">Nightly repair audit found issues</p>
        {parts.length > 0 && <p className="mt-0.5 text-sm text-red-50">{parts.join(" · ")}</p>}
        {alert.last_run_at && (
          <p className="mt-0.5 text-xs text-red-100/80">Last run {new Date(alert.last_run_at).toLocaleString()}</p>
        )}
      </div>
      <div className="flex flex-shrink-0 items-center gap-2">
        <button
          onClick={onOpenRepair}
          className="inline-flex items-center gap-1.5 rounded-lg bg-white px-3 py-1.5 text-sm font-semibold text-red-600 transition-colors hover:bg-red-50"
        >
          <Wrench size={14} />
          Open Repair
        </button>
        <button
          onClick={handleDismiss}
          aria-label="Dismiss repair alert"
          className="rounded-lg p-1.5 text-white/80 transition-colors hover:bg-white/15 hover:text-white"
        >
          <X size={16} />
        </button>
      </div>
    </div>
  );
}
