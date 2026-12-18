import { ApiError, getRegradeScanStatus, startRegradeScan } from "@/lib/api";
import { apiErrorMessage } from "@/lib/grader/format";
import type { RegradeScanParams, RegradeScanStatus } from "@/types/grader";
import { useCallback, useEffect, useRef, useState } from "react";

const POLL_MS = 2000;

/**
 * The background PSA 9 regrade scan: its status (polled every 2s while it
 * runs), and a `start` that treats a 409 as "someone else already started one"
 * and simply attaches to it. `onProgress` fires when the search lands (known
 * matches are tagged with the scan then), whenever more listings finish, and
 * once more when the run ends, so the candidate list fills in live.
 */
export function useRegradeScan(onProgress: () => void) {
  const [status, setStatus] = useState<RegradeScanStatus | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const onProgressRef = useRef(onProgress);
  onProgressRef.current = onProgress;

  const refresh = useCallback(async () => {
    try {
      setStatus(await getRegradeScanStatus());
    } catch {
      // Transient: the next poll retries.
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const running = status?.running ?? false;
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [running, refresh]);

  // Skip the first status (page load): the list was just fetched anyway.
  const lastSeen = useRef<{ total: number; done: number; running: boolean } | null>(null);
  const total = status?.total ?? 0;
  const done = status?.done ?? 0;
  useEffect(() => {
    if (!status) return;
    const prev = lastSeen.current;
    lastSeen.current = { total, done, running };
    if (prev && (prev.total !== total || prev.done !== done || prev.running !== running)) onProgressRef.current();
  }, [status, total, done, running]);

  const start = useCallback(
    async (params: RegradeScanParams) => {
      setStarting(true);
      setError(null);
      try {
        await startRegradeScan(params);
      } catch (err) {
        setError(err instanceof ApiError && err.status === 409 ? "A scan is already running" : apiErrorMessage(err));
      } finally {
        setStarting(false);
        refresh();
      }
    },
    [refresh]
  );

  return { status, running, starting, error, start };
}
