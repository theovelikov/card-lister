import { getExcludedSets, updateExcludedSets, type CardSet } from "@/lib/api";
import { codeField, matchesQuery, textField } from "@/lib/fuzzySearch";
import { ChevronDown, ChevronRight, Loader2, RotateCw, Search } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

interface Props {
  allSets: CardSet[];
}

export default function ExcludedSetsManager({ allSets }: Props) {
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [saved, setSaved] = useState<Set<string>>(new Set());
  const [defaults, setDefaults] = useState<Set<string>>(new Set());
  const [expanded, setExpanded] = useState(false);
  const [filter, setFilter] = useState("");
  const [rebuilding, setRebuilding] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getExcludedSets()
      .then((data) => {
        setExcluded(new Set(data.excluded_set_ids));
        setSaved(new Set(data.excluded_set_ids));
        setDefaults(new Set(data.defaults));
        setLoaded(true);
      })
      .catch(() => setError("Failed to load excluded sets"));
  }, []);

  const isDirty = useMemo(() => {
    if (excluded.size !== saved.size) return true;
    for (const id of excluded) {
      if (!saved.has(id)) return true;
    }
    return false;
  }, [excluded, saved]);

  const toggle = useCallback((setId: string) => {
    setExcluded((prev) => {
      const next = new Set(prev);
      if (next.has(setId)) next.delete(setId);
      else next.add(setId);
      return next;
    });
  }, []);

  const resetToDefaults = useCallback(() => {
    setExcluded(new Set(defaults));
  }, [defaults]);

  const apply = useCallback(async () => {
    setRebuilding(true);
    setError(null);
    try {
      await updateExcludedSets([...excluded]);
      setSaved(new Set(excluded));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to update");
    } finally {
      setRebuilding(false);
    }
  }, [excluded]);

  const setsByGroup = useMemo(() => {
    const filtered = allSets.filter((s) => matchesQuery(filter, [textField(s.set_name), codeField(s.set_id)]));
    const groups: Record<string, CardSet[]> = {};
    for (const s of filtered) {
      const key = s.set_series || "Other";
      (groups[key] ??= []).push(s);
    }
    return groups;
  }, [allSets, filter]);

  const excludedCount = excluded.size;

  return (
    <div className="rounded-lg border border-border bg-inset">
      <button onClick={() => setExpanded((v) => !v)} className="flex w-full items-center justify-between px-4 py-3">
        <div className="flex items-center gap-2">
          {expanded ? (
            <ChevronDown size={14} className="text-content-muted" />
          ) : (
            <ChevronRight size={14} className="text-content-muted" />
          )}
          <span className="text-sm font-medium text-content-primary">Excluded Sets</span>
          <span className="rounded-full bg-content-muted/15 px-2 py-0.5 text-[11px] font-medium text-content-secondary">
            {loaded ? excludedCount : "..."}
          </span>
        </div>
        <span className="text-[11px] text-content-muted">Sets excluded from identification matching</span>
      </button>

      {expanded && (
        <div className="border-t border-border px-4 pb-4 pt-3">
          <div className="relative mb-3">
            <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-content-muted" />
            <input
              type="text"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter sets..."
              className="w-full rounded-md border border-border bg-surface py-1.5 pl-8 pr-3 text-sm text-content-primary placeholder:text-content-muted/50 focus:border-accent focus:outline-none"
            />
          </div>

          <div className="max-h-64 overflow-y-auto rounded-md border border-border bg-surface">
            {Object.entries(setsByGroup).map(([series, sets]) => (
              <div key={series}>
                <div className="sticky top-0 bg-surface px-3 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-content-muted">
                  {series}
                </div>
                {sets.map((s) => (
                  <label key={s.set_id} className="flex cursor-pointer items-center gap-2.5 px-3 py-1.5 hover:bg-inset">
                    <input
                      type="checkbox"
                      checked={excluded.has(s.set_id)}
                      onChange={() => toggle(s.set_id)}
                      className="h-3.5 w-3.5 rounded border-border accent-accent"
                    />
                    <span className="flex-1 text-sm text-content-primary">{s.set_name}</span>
                    <span className="text-[11px] text-content-muted">{s.set_id}</span>
                  </label>
                ))}
              </div>
            ))}
            {Object.keys(setsByGroup).length === 0 && (
              <p className="px-3 py-4 text-center text-xs text-content-muted">No sets match filter</p>
            )}
          </div>

          <div className="mt-3 flex items-center justify-between">
            <button
              onClick={resetToDefaults}
              className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-content-muted transition-colors hover:text-content-primary"
            >
              <RotateCw size={12} />
              Reset to Defaults
            </button>
            <div className="flex items-center gap-2">
              {error && <span className="text-xs text-red-400">{error}</span>}
              <button
                onClick={apply}
                disabled={!isDirty || rebuilding}
                className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3.5 py-1.5 text-sm font-medium text-white transition-colors hover:bg-accent/90 disabled:opacity-50"
              >
                {rebuilding && <Loader2 size={14} className="animate-spin" />}
                {rebuilding ? "Rebuilding Index..." : "Apply Changes"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
