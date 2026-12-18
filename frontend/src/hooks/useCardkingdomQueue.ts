import { getCardkingdomQueue } from "@/lib/api";
import { useCallback, useEffect, useState } from "react";

/**
 * Which of this session's scans are already on the Card Kingdom buylist queue.
 *
 * The queue on the server is the source of truth, not a flag on the session:
 * a card taken back off the queue page has to come back to Review, and the
 * queue outlives the browser state that put cards on it. The queued rows carry
 * the entry ids Review sent, so the match is exact rather than re-derived.
 *
 * A queued card is spoken for — it stays visible in the table, marked, but out
 * of every export and publish path so it can't also go to eBay or TCGplayer.
 */
export function useCardkingdomQueue(enabled: boolean) {
  const [queuedEntryIds, setQueuedEntryIds] = useState<Set<string>>(new Set());

  const refreshCardkingdomQueue = useCallback(async () => {
    if (!enabled) {
      setQueuedEntryIds(new Set());
      return;
    }
    try {
      const queue = await getCardkingdomQueue();
      setQueuedEntryIds(new Set(queue.items.flatMap((row) => row.item.entryIds ?? [])));
    } catch {
      // Non-critical: without the queue we just don't mark anything.
    }
  }, [enabled]);

  useEffect(() => {
    refreshCardkingdomQueue();
  }, [refreshCardkingdomQueue]);

  return { queuedEntryIds, refreshCardkingdomQueue };
}
