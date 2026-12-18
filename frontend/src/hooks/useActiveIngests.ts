import { getActiveIngests, type ActiveIngest } from "@/lib/sessionStorage";
import { useCallback, useEffect, useState } from "react";

const POLL_MS = 3000;

// Lets the drop path start the poll immediately instead of waiting up to a full
// interval for the pill to notice the session it just created.
const STARTED_EVENT = "session-ingest-started";

export function notifyIngestStarted() {
  window.dispatchEvent(new Event(STARTED_EVENT));
}

/**
 * Sessions the server is currently identifying, app-wide.
 *
 * Unlike the old in-browser pool this survives reloads and other tabs, so the
 * only way to know a drop is still running is to ask the server. Polls
 * continuously but off one indexed query, and pauses while the tab is hidden.
 */
export function useActiveIngests(): ActiveIngest[] {
  const [active, setActive] = useState<ActiveIngest[]>([]);

  const poll = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      setActive(await getActiveIngests());
    } catch {
      // Transient failure; the next tick retries.
    }
  }, []);

  useEffect(() => {
    poll();
    const timer = setInterval(poll, POLL_MS);
    window.addEventListener(STARTED_EVENT, poll);
    return () => {
      clearInterval(timer);
      window.removeEventListener(STARTED_EVENT, poll);
    };
  }, [poll]);

  return active;
}
