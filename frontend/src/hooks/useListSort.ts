import { useCallback, useState } from "react";

export type SortDir = "asc" | "desc";

/**
 * Tri-state column sorting: asc → desc → unsorted.
 *
 * `defaultDir` seeds the initial direction for lists whose useful reading is
 * "biggest first" (a buy-rate ranking, say), where ascending would open on the
 * rows nobody wants. Clicking a fresh column still starts ascending.
 */
export function useListSort<K extends string>(defaultKey: K | null = null, defaultDir: SortDir = "asc") {
  const [sortKey, setSortKey] = useState<K | null>(defaultKey);
  const [sortDir, setSortDir] = useState<SortDir>(defaultDir);

  const handleSort = useCallback(
    (key: K) => {
      if (sortKey === key) {
        if (sortDir === "asc") {
          setSortDir("desc");
        } else {
          setSortKey(null);
          setSortDir("asc");
        }
      } else {
        setSortKey(key);
        setSortDir("asc");
      }
    },
    [sortKey, sortDir]
  );

  return { sortKey, sortDir, setSortKey, setSortDir, handleSort } as const;
}
