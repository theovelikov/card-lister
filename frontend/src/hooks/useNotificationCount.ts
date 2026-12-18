import { getNotifications } from "@/lib/api";
import { useEffect, useState } from "react";

const POLL_MS = 60_000;
let unreadCount = 0;
let activeSubscribers = 0;
let pollTimer: ReturnType<typeof setInterval> | undefined;
let inFlight: Promise<void> | undefined;
const listeners = new Set<(count: number) => void>();

function publish(count: number) {
  unreadCount = count;
  for (const listener of listeners) listener(count);
}

/** Refresh the shared nav badge without making each mounted nav poll separately. */
export function refreshNotificationCount(): Promise<void> {
  if (inFlight) return inFlight;
  inFlight = getNotifications(1)
    .then((result) => publish(result.unread_count))
    .catch(() => undefined)
    .finally(() => {
      inFlight = undefined;
    });
  return inFlight;
}

export function useNotificationCount(enabled: boolean): number {
  const [count, setCount] = useState(unreadCount);

  useEffect(() => {
    if (!enabled) return;
    listeners.add(setCount);
    activeSubscribers += 1;
    void refreshNotificationCount();
    if (!pollTimer) pollTimer = setInterval(() => void refreshNotificationCount(), POLL_MS);

    return () => {
      listeners.delete(setCount);
      activeSubscribers -= 1;
      if (activeSubscribers === 0 && pollTimer) {
        clearInterval(pollTimer);
        pollTimer = undefined;
      }
    };
  }, [enabled]);

  return enabled ? count : 0;
}
