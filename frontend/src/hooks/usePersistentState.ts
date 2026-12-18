import { loadSetting, saveSetting } from "@/lib/localStorage";
import { useEffect, useState } from "react";

/**
 * useState whose value is persisted to localStorage (restored on mount, saved
 * on change). Used to keep UI selections — e.g. the active sub-tab — across
 * page refreshes.
 */
export function usePersistentState<T>(key: string, fallback: T) {
  const [value, setValue] = useState<T>(() => loadSetting(key, fallback));
  useEffect(() => {
    saveSetting(key, value);
  }, [key, value]);
  return [value, setValue] as const;
}
