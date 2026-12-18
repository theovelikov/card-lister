import { useAppState } from "@/hooks/useAppState";
import { deserializeCards, getIngestProgress, getSession } from "@/lib/sessionStorage";
import type { SessionProgress } from "@/types";
import { useCallback, useEffect, useRef, useState } from "react";

/** Cheap status poll: one indexed row, no blob parse. */
const STATUS_POLL_MS = 1500;

/**
 * Floor on full-session refetches. The status endpoint is cheap; the session
 * blob is not — a 500-card session is megabytes, and pulling it every status
 * tick would make watching a drop identify slower than the old client-side
 * pool it replaces.
 */
const REFETCH_MIN_MS = 4000;

function mergeKey(status: SessionProgress): string {
  return `${status.identified + status.errored}/${status.total}`;
}

interface IngestStatus {
  progress: SessionProgress | null;
  isIdentifying: boolean;
}

/**
 * Track a session's server-side identification and merge newly identified cards
 * into app state as they land.
 *
 * Merging goes through MERGE_SESSION_CARDS rather than a reload: the user is
 * looking at (and editing) the cards that already identified, and reloading
 * would drop their selection and their edits every few seconds.
 */
export function useSessionIngestStatus(sessionId: string | undefined, enabled: boolean): IngestStatus {
  const { dispatch } = useAppState();
  const [progress, setProgress] = useState<SessionProgress | null>(null);

  // Card count at the last full refetch — a change is the only thing worth
  // pulling the blob for.
  const lastMergedRef = useRef("");
  const lastRefetchRef = useRef(0);
  const inFlightRef = useRef(false);
  const settledRef = useRef(false);

  const refetchCards = useCallback(
    async (status: SessionProgress) => {
      if (inFlightRef.current || !sessionId) return;
      inFlightRef.current = true;
      try {
        const session = await getSession(sessionId);
        if (!session) return;
        lastMergedRef.current = mergeKey(status);
        lastRefetchRef.current = Date.now();
        dispatch({
          type: "MERGE_SESSION_CARDS",
          sessionId,
          cards: await deserializeCards(session.cards),
          status: session.status ?? "ready",
        });
      } catch {
        // Transient failure: the next poll retries.
      } finally {
        inFlightRef.current = false;
      }
    },
    [sessionId, dispatch]
  );

  const poll = useCallback(async () => {
    if (!sessionId || document.visibilityState !== "visible") return;
    let status: SessionProgress | undefined;
    try {
      status = await getIngestProgress(sessionId);
    } catch {
      return;
    }
    if (!status) return;
    setProgress(status);

    // The job has stopped: refetch once regardless of the throttle or whether
    // the counts moved. This merge carries the flip to "ready", which is what
    // re-enables saving — skipping it would leave the session frozen as
    // identifying on the client and silently swallow the user's edits.
    if (status.status !== "identifying") {
      if (!settledRef.current) {
        settledRef.current = true;
        await refetchCards(status);
      }
      return;
    }

    // A stalled session polls too, so it can be resumed in place. When it comes
    // back to life the one-shot settle has to re-arm, or the merge that carries
    // the final flip to "ready" never runs.
    settledRef.current = false;

    if (mergeKey(status) !== lastMergedRef.current && Date.now() - lastRefetchRef.current >= REFETCH_MIN_MS) {
      await refetchCards(status);
    }
  }, [sessionId, refetchCards]);

  useEffect(() => {
    lastMergedRef.current = "";
    lastRefetchRef.current = 0;
    settledRef.current = false;
    setProgress(null);
  }, [sessionId]);

  useEffect(() => {
    if (!enabled || !sessionId) return;
    poll();
    const timer = setInterval(poll, STATUS_POLL_MS);
    return () => clearInterval(timer);
  }, [enabled, sessionId, poll]);

  return { progress, isIdentifying: progress?.status === "identifying" };
}
