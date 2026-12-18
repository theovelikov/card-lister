import { getCachedSetCoverage, getSetCoverage } from "@/lib/api";
import type { CoverageScope, SetCoverageData, SetCoverageRow } from "@/types";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export type CoverageSortKey = "missing" | "completion" | "listed" | "newest";

export const COVERAGE_SCOPES: { key: CoverageScope; label: string }[] = [
  { key: "reverse_holo", label: "Reverse Holo" },
  { key: "holo", label: "Holo" },
  { key: "normal", label: "Normal" },
  { key: "all", label: "All finishes" },
];

export const COVERAGE_SORTS: { key: CoverageSortKey; label: string }[] = [
  { key: "missing", label: "Most missing" },
  { key: "completion", label: "Completion" },
  { key: "listed", label: "Most listed" },
  { key: "newest", label: "Newest" },
];

// stale-while-revalidate cache, keyed per scope so switching is instant.
function cacheKey(scope: CoverageScope): string {
  return `set-coverage-${scope}`;
}

function readCache(scope: CoverageScope): SetCoverageData | null {
  try {
    const raw = sessionStorage.getItem(cacheKey(scope));
    return raw ? (JSON.parse(raw) as SetCoverageData) : null;
  } catch {
    return null;
  }
}

function writeCache(scope: CoverageScope, data: SetCoverageData): void {
  try {
    sessionStorage.setItem(cacheKey(scope), JSON.stringify(data));
  } catch {
    /* quota exceeded */
  }
}

function sortRows(rows: SetCoverageRow[], key: CoverageSortKey): SetCoverageRow[] {
  const sorted = [...rows];
  switch (key) {
    case "completion":
      sorted.sort((a, b) => b.completion_pct - a.completion_pct || b.listed_count - a.listed_count);
      break;
    case "listed":
      sorted.sort((a, b) => b.listed_count - a.listed_count || b.total_in_set - a.total_in_set);
      break;
    case "newest":
      sorted.sort((a, b) => (b.release_date ?? "").localeCompare(a.release_date ?? ""));
      break;
    default: // "missing" — the acquisition-target view
      sorted.sort((a, b) => b.missing_count - a.missing_count || b.total_in_set - a.total_in_set);
  }
  return sorted;
}

export function useSetCoverage(visible: boolean) {
  const [scope, setScope] = useState<CoverageScope>("reverse_holo");
  const [data, setData] = useState<SetCoverageData | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [sortKey, setSortKey] = useState<CoverageSortKey>("missing");
  const [filterStarted, setFilterStarted] = useState(true);
  // Guard against out-of-order responses when the scope changes mid-flight.
  const scopeRef = useRef(scope);
  scopeRef.current = scope;

  const load = useCallback(async (target: CoverageScope, force = false) => {
    const cached = force ? null : readCache(target);
    if (cached) {
      setData(cached);
      setLoading(false);
      setRefreshing(true);
    } else {
      setData(null);
      setLoading(true);
    }
    try {
      const fresh = force ? await getSetCoverage(target) : await getCachedSetCoverage(target);
      if (fresh && scopeRef.current === target) {
        setData(fresh);
        writeCache(target, fresh);
      }
    } catch {
      /* keep whatever cache we have */
    } finally {
      if (scopeRef.current === target) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    if (visible) load(scope);
  }, [visible, scope, load]);

  const handleRefresh = useCallback(() => load(scope, true), [load, scope]);

  const displaySets = useMemo(() => {
    const rows = data?.sets ?? [];
    const filtered = filterStarted ? rows.filter((r) => r.listed_count > 0) : rows;
    return sortRows(filtered, sortKey);
  }, [data, filterStarted, sortKey]);

  return {
    data,
    loading,
    refreshing,
    scope,
    setScope,
    sortKey,
    setSortKey,
    filterStarted,
    setFilterStarted,
    displaySets,
    handleRefresh,
  } as const;
}
