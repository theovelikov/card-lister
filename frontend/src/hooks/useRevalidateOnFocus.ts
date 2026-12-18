import { useEffect, useRef } from "react";

// Calls onFocus() when the browser tab/window regains visibility, but only while
// `enabled` (i.e. this in-app tab is the active one). Used to auto-refresh the
// active tab when the user returns to the browser after being away — the same
// stale-guarded silent re-scan the caller runs on entry. A latest-callback ref
// keeps the listener stable so callers don't need to memoize the handler.
export function useRevalidateOnFocus(onFocus: () => void, enabled: boolean) {
  const cb = useRef(onFocus);
  cb.current = onFocus;

  useEffect(() => {
    if (!enabled) return;
    const handler = () => {
      if (document.visibilityState === "visible") cb.current();
    };
    document.addEventListener("visibilitychange", handler);
    window.addEventListener("focus", handler);
    return () => {
      document.removeEventListener("visibilitychange", handler);
      window.removeEventListener("focus", handler);
    };
  }, [enabled]);
}
