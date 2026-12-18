import { getSessionIds } from "@/lib/sessionStorage";
import { useEffect, useMemo, useState } from "react";

const PLATFORM_FILTER_KEY = "pokemon-lister-history-platform-filter";

/**
 * Previous/next session ids for the session arrows.
 *
 * Extracted from ReviewPageHeader so the mobile header can drive the same
 * navigation without mounting the desktop header just to get at it.
 */
export function useSessionNeighbors(activeSessionId: string | null) {
  const [sessionIds, setSessionIds] = useState<string[]>([]);

  useEffect(() => {
    const platform = localStorage.getItem(PLATFORM_FILTER_KEY) || "all";
    getSessionIds(platform)
      .then(setSessionIds)
      .catch(() => {});
  }, [activeSessionId]);

  return useMemo(() => {
    if (!activeSessionId || sessionIds.length === 0) return { prevId: null, nextId: null };
    const idx = sessionIds.indexOf(activeSessionId);
    if (idx === -1) return { prevId: null, nextId: null };
    return {
      prevId: idx > 0 ? sessionIds[idx - 1] : null,
      nextId: idx < sessionIds.length - 1 ? sessionIds[idx + 1] : null,
    };
  }, [activeSessionId, sessionIds]);
}
