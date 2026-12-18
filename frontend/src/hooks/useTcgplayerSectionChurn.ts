import { useListSort } from "@/hooks/useListSort";
import { bulkRemoveTcgplayerInventory, getTcgplayerInventory, getTcgplayerSectionStats } from "@/lib/api";
import { downloadCsv } from "@/lib/download";
import type { TcgplayerSectionChurn, TcgplayerSectionChurnResponse } from "@/types";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export type ChurnSortKey =
  | "section"
  | "available"
  | "total_value"
  | "median_price"
  | "cheap_pct"
  | "sell_through_pct"
  | "days_since_last_sale"
  | "churn_score";

const DEFAULT_THRESHOLD = 0.25;
const DEBOUNCE_MS = 400;

// Values used to keep null-able numeric fields at the bottom of a descending sort.
const numOr = (v: number | null | undefined): number => (v == null ? -Infinity : v);

export function useTcgplayerSectionChurn(onInventoryChange?: () => void) {
  const [data, setData] = useState<TcgplayerSectionChurnResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [threshold, setThreshold] = useState(DEFAULT_THRESHOLD);

  const [expandedSections, setExpandedSections] = useState<Set<string>>(new Set());
  const [selectedSections, setSelectedSections] = useState<Set<string>>(new Set());
  const [pendingCsv, setPendingCsv] = useState<{ csv: string; label: string } | null>(null);
  const [pendingDump, setPendingDump] = useState<TcgplayerSectionChurn[] | null>(null);
  const [actionLoading, setActionLoading] = useState(false);

  const { sortKey, sortDir, handleSort, setSortKey, setSortDir } = useListSort<ChurnSortKey>("churn_score");

  // useListSort always starts ascending; the churn ranking is most useful
  // descending (highest score first), so flip the initial direction once.
  const didInitDir = useRef(false);
  useEffect(() => {
    if (!didInitDir.current) {
      didInitDir.current = true;
      setSortDir("desc");
    }
  }, [setSortDir]);

  const load = useCallback(async (t: number) => {
    setLoading(true);
    setError(null);
    try {
      const resp = await getTcgplayerSectionStats(t);
      setData(resp);
    } catch (e) {
      console.error("Failed to load TCGPlayer section stats:", e);
      setError(e instanceof Error ? e.message : "Failed to load section stats");
    } finally {
      setLoading(false);
    }
  }, []);

  // Load immediately on mount, then debounce reloads while the threshold is typed.
  const firstRun = useRef(true);
  useEffect(() => {
    if (firstRun.current) {
      firstRun.current = false;
      load(threshold);
      return;
    }
    const handle = setTimeout(() => load(threshold), DEBOUNCE_MS);
    return () => clearTimeout(handle);
  }, [threshold, load]);

  const refresh = useCallback(() => load(threshold), [load, threshold]);

  // Churn rank is fixed by score descending (the backend's canonical order),
  // so it stays meaningful even when the table is re-sorted by another column.
  const rankBySection = useMemo(() => {
    const map = new Map<string, number>();
    const sections = data?.sections ?? [];
    const ranked = [...sections].sort((a, b) => b.churn_score - a.churn_score);
    ranked.forEach((s, i) => map.set(s.section, i + 1));
    return map;
  }, [data]);

  const sorted = useMemo(() => {
    const sections = data?.sections ?? [];
    if (!sortKey) return sections;
    const items = [...sections].sort((a, b) => {
      let cmp = 0;
      if (sortKey === "section") {
        cmp = a.section.localeCompare(b.section, undefined, { numeric: true });
      } else if (sortKey === "available") {
        cmp = a.available - b.available;
      } else if (sortKey === "total_value") {
        cmp = a.total_value - b.total_value;
      } else if (sortKey === "median_price") {
        cmp = numOr(a.median_price) - numOr(b.median_price);
      } else if (sortKey === "cheap_pct") {
        cmp = numOr(a.cheap_pct) - numOr(b.cheap_pct);
      } else if (sortKey === "sell_through_pct") {
        cmp = a.sell_through_pct - b.sell_through_pct;
      } else if (sortKey === "days_since_last_sale") {
        cmp = numOr(a.days_since_last_sale) - numOr(b.days_since_last_sale);
      } else if (sortKey === "churn_score") {
        cmp = a.churn_score - b.churn_score;
      }
      return sortDir === "asc" ? cmp : -cmp;
    });
    return items;
  }, [data, sortKey, sortDir]);

  const toggleSection = useCallback((section: string) => {
    setExpandedSections((prev) => {
      const next = new Set(prev);
      if (next.has(section)) next.delete(section);
      else next.add(section);
      return next;
    });
  }, []);

  const toggleSelected = useCallback((section: string) => {
    setSelectedSections((prev) => {
      const next = new Set(prev);
      if (next.has(section)) next.delete(section);
      else next.add(section);
      return next;
    });
  }, []);

  const clearSelection = useCallback(() => setSelectedSections(new Set()), []);

  // Header checkbox: select every dumpable (available > 0) section, or clear
  // when everything dumpable is already selected.
  const dumpableSections = useMemo(() => (data?.sections ?? []).filter((s) => s.available > 0), [data]);
  const allSelected = dumpableSections.length > 0 && dumpableSections.every((s) => selectedSections.has(s.section));
  const toggleSelectAll = useCallback(() => {
    if (allSelected) {
      setSelectedSections(new Set());
    } else {
      setSelectedSections(new Set(dumpableSections.map((s) => s.section)));
    }
  }, [allSelected, dumpableSections]);

  // The selected sections' stat rows, in churn-rank order (for the action bar
  // and the confirmation modal).
  const selectedStats = useMemo(() => {
    const sections = data?.sections ?? [];
    return sections.filter((s) => selectedSections.has(s.section));
  }, [data, selectedSections]);

  // Dump every AVAILABLE card in the given sections: gather their available
  // location ids in one fetch and run the existing bulk-remove flow (which
  // leaves sold rows untouched and returns a single combined removal CSV).
  const executeDump = useCallback(
    async (sections: string[]) => {
      setPendingDump(null);
      setActionLoading(true);
      try {
        // Trailing dash so "tcg1-16" does not also match "tcg1-160".
        const inv = await getTcgplayerInventory(sections.map((s) => `${s}-`));
        const ids: number[] = [];
        for (const listing of inv.listings) {
          for (const loc of listing.locations) {
            if (loc.status === "available") ids.push(loc.id);
          }
        }
        if (ids.length > 0) {
          const result = await bulkRemoveTcgplayerInventory(ids);
          const where = sections.length === 1 ? sections[0] : `${sections.length} sections (${sections.join(", ")})`;
          setPendingCsv({ csv: result.removal_csv, label: `Dumped ${result.deleted} cards from ${where}` });
        }
        setSelectedSections((prev) => {
          const next = new Set(prev);
          for (const s of sections) next.delete(s);
          return next;
        });
        await load(threshold);
        onInventoryChange?.();
      } catch (e) {
        console.error("Section dump failed:", e);
        setError(e instanceof Error ? e.message : "Failed to dump sections");
      } finally {
        setActionLoading(false);
      }
    },
    [load, threshold, onInventoryChange]
  );

  const handleDownloadCsv = useCallback(() => {
    if (pendingCsv) {
      downloadCsv(pendingCsv.csv, "tcgplayer_removal.csv");
    }
  }, [pendingCsv]);

  return {
    // Data
    data,
    sorted,
    loading,
    error,
    rankBySection,
    refresh,

    // Threshold control
    threshold,
    setThreshold,

    // Sort
    sortKey,
    sortDir,
    handleSort,
    setSortKey,
    setSortDir,

    // Expand/collapse
    expandedSections,
    toggleSection,

    // Selection
    selectedSections,
    selectedStats,
    allSelected,
    toggleSelected,
    toggleSelectAll,
    clearSelection,

    // Dump flow
    actionLoading,
    pendingDump,
    setPendingDump,
    executeDump,

    // CSV banner
    pendingCsv,
    setPendingCsv,
    handleDownloadCsv,
  } as const;
}
