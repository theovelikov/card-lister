import { getSyncStatus, type SyncStatus } from "@/lib/api";
import { useEffect, useRef, useState } from "react";

/**
 * Polls the shared sync-status endpoint while `active` is true and returns the
 * latest progress (or null when idle). Used by every "Sync from eBay" button —
 * the inventory cache refresh and the analytics sync share one server-side
 * progress state (only one sync runs at a time).
 */
export function useSyncProgress(active: boolean, intervalMs = 700): SyncStatus | null {
  const [status, setStatus] = useState<SyncStatus | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval>>(undefined);

  useEffect(() => {
    if (!active) {
      setStatus(null);
      return;
    }

    // Optimistic first frame so the pill appears immediately, before the first
    // poll lands.
    setStatus((prev) => prev ?? { active: true, phase: "starting", label: "Starting sync…", current: 0, total: 0 });

    let cancelled = false;
    const poll = async () => {
      try {
        const s = await getSyncStatus();
        // Ignore an `active: false` snapshot — the server finished but our caller
        // hasn't flipped `active` yet; keep the last label until it does.
        if (!cancelled && s.active) setStatus(s);
      } catch {
        // Keep the last label on a transient fetch error.
      }
    };
    poll();
    timerRef.current = setInterval(poll, intervalMs);

    return () => {
      cancelled = true;
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [active, intervalMs]);

  return status;
}
