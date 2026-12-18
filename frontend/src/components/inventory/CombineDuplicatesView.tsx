import { ZoomThumb } from "@/components/review/ZoomThumb";
import { useEditListing } from "@/hooks/useEditListing";
import { useToast } from "@/hooks/useToast";
import {
  combineDuplicateListings,
  getCombinableGroups,
  getHiddenCombineItems,
  hideCombineItems,
  unhideCombineItems,
} from "@/lib/api";
import type { CombinableGroup, CombinableItem, FuzzyCombinableGroup, HiddenCombineItem } from "@/types";
import { AlertTriangle, Check, ExternalLink, EyeOff, Loader2, Package, Pencil } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ConditionBadge } from "./badges";
import { CombineHiddenList } from "./CombineHiddenList";
import { EditListingModal } from "./EditListingModal";
import { Toast } from "./Toast";

const RAW_CONDITIONS = new Set(["NM", "LP", "MP", "HP", "DMG"]);

export function CombineDuplicatesView({
  visible = false,
  onCountChange,
}: {
  visible?: boolean;
  onCountChange?: (count: number) => void;
}) {
  const [groups, setGroups] = useState<CombinableGroup[]>([]);
  const [fuzzyGroups, setFuzzyGroups] = useState<FuzzyCombinableGroup[]>([]);
  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const loadRequestId = useRef(0);
  const [combiningIds, setCombiningIds] = useState<Set<string>>(new Set());
  const [combiningAll, setCombiningAll] = useState(false);
  const [hiddenCount, setHiddenCount] = useState(0);
  const [hiddenItems, setHiddenItems] = useState<HiddenCombineItem[]>([]);
  const [showHidden, setShowHidden] = useState(false);
  const { toast, showToast } = useToast();

  const reportBatchResult = useCallback(
    (before: number, remaining: number, noun: string) => {
      const cleared = Math.max(0, before - remaining);
      if (remaining === 0) {
        showToast(`Combined all ${cleared} ${noun}${cleared === 1 ? "" : "s"}`, "success");
      } else {
        showToast(`Combined ${cleared} ${noun}${cleared === 1 ? "" : "s"}, ${remaining} still need attention`, "error");
      }
    },
    [showToast]
  );

  const updateItemInGroups = (itemId: string, updates: Partial<CombinableItem>) => {
    const apply = <T extends { primary: CombinableItem; duplicates: CombinableItem[]; total_quantity: number }>(
      list: T[]
    ): T[] =>
      list.map((g) => {
        const primary = g.primary.item_id === itemId ? { ...g.primary, ...updates } : g.primary;
        const duplicates = g.duplicates.map((d) => (d.item_id === itemId ? { ...d, ...updates } : d));
        return {
          ...g,
          primary,
          duplicates,
          total_quantity: primary.quantity + duplicates.reduce((sum, d) => sum + d.quantity, 0),
        };
      });
    setGroups((prev) => apply(prev));
    setFuzzyGroups((prev) => apply(prev));
  };

  const removeItemFromGroups = (itemId: string) => {
    // A completed hide/end makes earlier group responses stale. Release any
    // blocking load too, since its invalidated request will skip the finalizer.
    ++loadRequestId.current;
    setLoading(false);
    const remove = <T extends { primary: CombinableItem; duplicates: CombinableItem[] }>(list: T[]): T[] =>
      list.reduce<T[]>((acc, g) => {
        if (g.primary.item_id === itemId) {
          if (g.duplicates.length <= 1) return acc;
          return [...acc, { ...g, primary: g.duplicates[0], duplicates: g.duplicates.slice(1) }];
        }
        const filtered = g.duplicates.filter((d) => d.item_id !== itemId);
        if (filtered.length < g.duplicates.length) {
          if (filtered.length === 0) return acc;
          return [...acc, { ...g, duplicates: filtered }];
        }
        return [...acc, g];
      }, []);
    setGroups((prev) => remove(prev));
    setFuzzyGroups((prev) => remove(prev));
  };

  const { startEditing, modalProps } = useEditListing({
    showToast,
    onSaved: (itemId, updates) => {
      const identityChanged = updates.title !== undefined || updates.condition !== undefined;
      if (identityChanged) {
        // Group titles and confidence also depend on identity. Discard the whole
        // affected group until the backend has matched the edited listing again.
        const unaffected = (group: CombinableGroup | FuzzyCombinableGroup) =>
          group.primary.item_id !== itemId && !group.duplicates.some((item) => item.item_id === itemId);
        setGroups((prev) => prev.filter(unaffected));
        setFuzzyGroups((prev) => prev.filter(unaffected));
      } else {
        const local: Partial<CombinableItem> = {};
        if (updates.price != null) local.price = updates.price;
        if (updates.quantity != null) local.quantity = updates.quantity;
        if (updates.picture_urls) local.image_url = updates.picture_urls[0];
        updateItemInGroups(itemId, local);
      }
      void loadGroups({ silent: !identityChanged });
    },
    onEnded: removeItemFromGroups,
  });

  const startEditingItem = (item: CombinableItem, fallbackTitle?: string) => {
    const cond = item.condition && RAW_CONDITIONS.has(item.condition) ? item.condition : "";
    startEditing({
      itemId: item.item_id,
      title: item.title || fallbackTitle || "",
      price: item.price,
      quantity: item.quantity,
      condition: cond || (item.title?.match(/\((NM|LP|MP|HP|DMG)\)/i)?.[1]?.toUpperCase() ?? ""),
      imageUrls: item.image_url ? [item.image_url] : [],
    });
  };

  useEffect(() => {
    if (hasLoaded) onCountChange?.(groups.length + fuzzyGroups.length);
  }, [groups.length, fuzzyGroups.length, hasLoaded, onCountChange]);

  const handleHide = async (item: CombinableItem, title?: string) => {
    try {
      const result = await hideCombineItems([{ item_id: item.item_id, title: title || item.title || "" }]);
      removeItemFromGroups(item.item_id);
      setHiddenCount((prev) => prev + result.hidden);
      showToast(`Hidden "${title || item.title || item.item_id}"`, "success");
    } catch {
      showToast("Failed to hide item", "error");
    }
  };

  const handleUnhide = async (itemIds: string[]) => {
    try {
      const result = await unhideCombineItems(itemIds);
      setHiddenItems((prev) => prev.filter((i) => !itemIds.includes(i.item_id)));
      setHiddenCount((prev) => Math.max(0, prev - result.unhidden));
      showToast(`Restored ${result.unhidden} item(s)`, "success");
      await loadGroups({ silent: true });
    } catch {
      showToast("Failed to unhide items", "error");
    }
  };

  const loadGroups = useCallback(async (opts?: { silent?: boolean }) => {
    const requestId = ++loadRequestId.current;
    if (!opts?.silent) setLoading(true);
    try {
      const data = await getCombinableGroups();
      if (requestId !== loadRequestId.current) return null;
      setGroups(data.groups ?? []);
      setFuzzyGroups(data.fuzzy_groups ?? []);
      setHiddenCount(data.hidden_count ?? 0);
      setHasLoaded(true);
      setLoadError(false);
      return data;
    } catch {
      // Keep unaffected groups on a transient failure. Identity edits have
      // already discarded stale memberships before starting this request.
      if (requestId === loadRequestId.current) setLoadError(true);
      return null;
    } finally {
      if (requestId === loadRequestId.current) setLoading(false);
    }
  }, []);

  // Reload whenever the tab becomes visible
  useEffect(() => {
    if (visible) {
      loadGroups();
      setShowHidden(false);
    }
  }, [visible, loadGroups]);

  useEffect(() => {
    if (showHidden) {
      getHiddenCombineItems()
        .then((resp) => {
          setHiddenItems(resp.items);
          setHiddenCount(resp.total);
        })
        .catch(() => {});
    }
  }, [showHidden]);

  const dupStats = useMemo(() => {
    const affectedItems = groups.reduce((sum, g) => sum + 1 + g.duplicates.length, 0);
    const extraListings = groups.reduce((sum, g) => sum + g.duplicates.length, 0);
    const fuzzyAffected = fuzzyGroups.reduce((sum, g) => sum + 1 + g.duplicates.length, 0);
    const fuzzyExtra = fuzzyGroups.reduce((sum, g) => sum + g.duplicates.length, 0);
    return {
      groups: groups.length,
      affectedItems,
      extraListings,
      fuzzyGroups: fuzzyGroups.length,
      fuzzyAffected,
      fuzzyExtra,
    };
  }, [groups, fuzzyGroups]);

  const handleCombine = async (group: CombinableGroup | FuzzyCombinableGroup, isFuzzy: boolean) => {
    const itemId = group.primary.item_id;
    setCombiningIds((prev) => new Set(prev).add(itemId));
    try {
      const dupIds = group.duplicates.map((d) => d.item_id);
      const result = await combineDuplicateListings(itemId, dupIds);
      const soldNote = result.already_sold?.length ? ` (${result.already_sold.length} already sold)` : "";
      showToast(`Combined: qty → ${result.new_quantity}, ended ${result.ended} duplicate(s)${soldNote}`, "success");
      if (isFuzzy) {
        setFuzzyGroups((prev) => prev.filter((g) => g.primary.item_id !== itemId));
      } else {
        setGroups((prev) => prev.filter((g) => g.primary.item_id !== itemId));
      }
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Combine failed", "error");
    } finally {
      setCombiningIds((prev) => {
        const next = new Set(prev);
        next.delete(itemId);
        return next;
      });
      // Reconcile with the backend: the combine can finish server-side even when
      // the client request errors/times out, so refetch the authoritative state.
      await loadGroups({ silent: true });
    }
  };

  const swapPrimary = (groupPrimaryId: string, newPrimaryId: string, isFuzzy: boolean) => {
    const swap = <T extends { primary: CombinableItem; duplicates: CombinableItem[] }>(list: T[]): T[] =>
      list.map((g) => {
        if (g.primary.item_id !== groupPrimaryId) return g;
        const newPrimary = g.duplicates.find((d) => d.item_id === newPrimaryId);
        if (!newPrimary) return g;
        return {
          ...g,
          primary: newPrimary,
          duplicates: [g.primary, ...g.duplicates.filter((d) => d.item_id !== newPrimaryId)],
        };
      });
    if (isFuzzy) setFuzzyGroups((prev) => swap(prev));
    else setGroups((prev) => swap(prev));
  };

  const handleCombineAll = async () => {
    setCombiningAll(true);
    const before = groups.length;
    const remaining = [...groups];

    for (const group of groups) {
      try {
        const dupIds = group.duplicates.map((d) => d.item_id);
        await combineDuplicateListings(group.primary.item_id, dupIds);
        remaining.splice(
          remaining.findIndex((g) => g.primary.item_id === group.primary.item_id),
          1
        );
        setGroups([...remaining]);
      } catch {
        // A client error doesn't mean the backend failed — reconcile below.
      }
    }

    // Reconcile with the backend; a slow combine can finish server-side after the
    // client request errors, so derive the result from authoritative state.
    const data = await loadGroups({ silent: true });
    setCombiningAll(false);
    reportBatchResult(before, data?.groups?.length ?? remaining.length, "group");
  };

  // Medium-confidence groups (a defaulted condition/finish or a DB-vs-title
  // contradiction) stay out of the bulk combine — they need individual review.
  const bulkFuzzyGroups = fuzzyGroups.filter((g) => g.confidence !== "medium");

  const handleCombineAllFuzzy = async () => {
    setCombiningAll(true);
    const before = fuzzyGroups.length;
    const remaining = [...fuzzyGroups];

    for (const group of bulkFuzzyGroups) {
      try {
        const dupIds = group.duplicates.map((d) => d.item_id);
        await combineDuplicateListings(group.primary.item_id, dupIds);
        remaining.splice(
          remaining.findIndex((g) => g.primary.item_id === group.primary.item_id),
          1
        );
        setFuzzyGroups([...remaining]);
      } catch {
        // A client error doesn't mean the backend failed — reconcile below.
      }
    }

    const data = await loadGroups({ silent: true });
    setCombiningAll(false);
    reportBatchResult(before, data?.fuzzy_groups?.length ?? remaining.length, "fuzzy group");
  };

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 size={24} className="animate-spin text-content-muted" />
      </div>
    );
  }

  const loadErrorMessage = loadError && (
    <div role="alert" className="mb-4 rounded-lg border border-red-500/20 bg-red-500/5 p-4 text-sm">
      <p className="text-content-primary">Failed to load duplicate groups.</p>
      <button onClick={() => loadGroups()} className="btn-secondary mt-2">
        Retry
      </button>
    </div>
  );

  if (groups.length === 0 && fuzzyGroups.length === 0 && !showHidden) {
    return (
      <div>
        {loadErrorMessage}
        {hiddenCount > 0 && (
          <div className="mb-4 flex items-center gap-1.5">
            <button className="rounded-md bg-accent/15 px-2.5 py-1 text-xs font-medium text-accent" disabled>
              Groups <span className="ml-1 font-mono text-[10px] opacity-60">0</span>
            </button>
            <button
              onClick={() => setShowHidden(true)}
              className="rounded-md px-2.5 py-1 text-xs font-medium text-content-tertiary transition-colors hover:text-content-primary"
            >
              Hidden <span className="ml-1 font-mono text-[10px] opacity-60">{hiddenCount}</span>
            </button>
          </div>
        )}
        {!loadError && (
          <div className="mx-auto max-w-lg py-16 text-center">
            <Check size={32} className="mx-auto mb-4 text-green-500" />
            <h2 className="text-xl font-bold text-content-primary">No duplicates to combine</h2>
            <p className="mt-2 text-sm text-content-muted">
              No matching duplicates found in current inventory.
              {hiddenCount > 0 ? ` ${hiddenCount} item(s) hidden.` : ""}
            </p>
          </div>
        )}
        <Toast toast={toast} />
      </div>
    );
  }

  return (
    <>
      {loadErrorMessage}
      {/* Tab bar */}
      <div className="mb-4 flex items-center gap-1.5">
        <button
          onClick={() => setShowHidden(false)}
          className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
            !showHidden ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
          }`}
        >
          Groups <span className="ml-1 font-mono text-[10px] opacity-60">{groups.length + fuzzyGroups.length}</span>
        </button>
        <button
          onClick={() => setShowHidden(true)}
          className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
            showHidden ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
          }`}
        >
          Hidden
          {hiddenCount > 0 && <span className="ml-1 font-mono text-[10px] opacity-60">{hiddenCount}</span>}
        </button>
      </div>

      {showHidden ? (
        <CombineHiddenList items={hiddenItems} onUnhide={handleUnhide} />
      ) : (
        <>
          {/* Stats */}
          <div className="mb-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
            {[
              { label: "Exact Duplicate Groups", value: dupStats.groups.toLocaleString(), warn: dupStats.groups > 0 },
              {
                label: "Fuzzy Match Groups",
                value: dupStats.fuzzyGroups.toLocaleString(),
                warn: dupStats.fuzzyGroups > 0,
              },
              {
                label: "Extra to Remove",
                value: (dupStats.extraListings + dupStats.fuzzyExtra).toLocaleString(),
                warn: true,
              },
            ].map((s) => (
              <div key={s.label} className="rounded-lg border border-border bg-inset p-4">
                <p
                  className={`font-mono text-xl font-semibold tabular-nums ${s.warn ? "text-yellow-500" : "text-content-primary"}`}
                >
                  {s.value}
                </p>
                <p className="mt-0.5 text-xs text-content-muted">{s.label}</p>
              </div>
            ))}
          </div>

          {/* --- Exact-title duplicates --- */}
          {groups.length > 0 && (
            <>
              <div className="mb-4 flex items-center justify-between">
                <p className="text-sm text-content-muted">
                  {groups.length} exact duplicate group{groups.length !== 1 && "s"} ready to combine.
                </p>
                <button
                  onClick={handleCombineAll}
                  disabled={combiningAll || combiningIds.size > 0}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-60"
                  style={{ backgroundColor: "#0064D2" }}
                >
                  {combiningAll ? <Loader2 size={14} className="animate-spin" /> : <Package size={14} />}
                  {combiningAll ? `Combining... (${groups.length} left)` : `Combine All Exact (${groups.length})`}
                </button>
              </div>

              <div className="mb-8 space-y-3">
                {groups.map((group) => {
                  const isCombining = combiningIds.has(group.primary.item_id);
                  return (
                    <div key={group.primary.item_id} className="rounded-xl border border-border bg-surface p-4">
                      <div className="flex items-start gap-3">
                        {group.primary.image_url ? (
                          <ZoomThumb
                            src={group.primary.image_url}
                            alt={group.title || ""}
                            sizeClass="h-14 w-14"
                            className="rounded-lg"
                          />
                        ) : (
                          <div className="flex h-14 w-14 flex-shrink-0 items-center justify-center rounded-lg border border-border-input bg-elevated text-xs text-content-faint">
                            ?
                          </div>
                        )}
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-sm font-medium text-content-primary">{group.title}</p>
                          <p className="mt-0.5 text-xs text-content-muted">
                            {group.total_quantity} total cards &rarr; 1 listing with qty {group.total_quantity}
                          </p>
                        </div>
                        <button
                          onClick={() => handleCombine(group, false)}
                          disabled={isCombining}
                          className="inline-flex flex-shrink-0 items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-60"
                          style={{ backgroundColor: "#0064D2" }}
                        >
                          {isCombining ? <Loader2 size={14} className="animate-spin" /> : <Package size={14} />}
                          {isCombining ? "Combining..." : "Combine"}
                        </button>
                      </div>

                      <div className="mt-3 space-y-1.5">
                        <div className="flex items-center gap-3 rounded-lg border border-green-500/20 bg-green-500/5 px-3 py-2">
                          <span className="inline-flex rounded-full bg-green-500/15 px-2 py-0.5 text-[10px] font-medium text-green-500">
                            KEEP
                          </span>
                          <span className="font-mono text-xs text-content-secondary">
                            ${(group.primary.price ?? 0).toFixed(2)}
                          </span>
                          <span className="text-xs text-content-muted">qty {group.primary.quantity}</span>
                          <span className="truncate font-mono text-[10px] text-content-faint">
                            {group.primary.sku || group.primary.item_id}
                          </span>
                          <ConditionBadge condition={group.primary.condition} />
                          <div className="ml-auto flex flex-shrink-0 items-center gap-1.5">
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                handleHide(group.primary, group.title);
                              }}
                              className="rounded p-1 text-content-faint transition-colors hover:text-amber-500"
                              title="Hide from duplicate detection"
                            >
                              <EyeOff size={12} />
                            </button>
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                startEditingItem(group.primary, group.title);
                              }}
                              className="rounded p-1 text-content-faint transition-colors hover:text-accent"
                              title="Edit listing"
                            >
                              <Pencil size={12} />
                            </button>
                            <a
                              href={`https://www.ebay.com/itm/${group.primary.item_id}`}
                              target="_blank"
                              rel="noreferrer"
                              className="text-content-faint transition-colors hover:text-accent"
                            >
                              <ExternalLink size={12} />
                            </a>
                          </div>
                        </div>

                        {group.duplicates.map((dup) => (
                          <div
                            key={dup.item_id}
                            onClick={() => swapPrimary(group.primary.item_id, dup.item_id, false)}
                            className="flex cursor-pointer items-center gap-3 rounded-lg border border-red-500/10 bg-red-500/5 px-3 py-2 transition-colors hover:border-red-500/30 hover:bg-red-500/10"
                            title="Click to keep this listing instead"
                          >
                            <span className="inline-flex rounded-full bg-red-500/15 px-2 py-0.5 text-[10px] font-medium text-red-500">
                              END
                            </span>
                            <span className="font-mono text-xs text-content-secondary">
                              ${(dup.price ?? 0).toFixed(2)}
                            </span>
                            <span className="text-xs text-content-muted">qty {dup.quantity}</span>
                            <span className="truncate font-mono text-[10px] text-content-faint">
                              {dup.sku || dup.item_id}
                            </span>
                            <ConditionBadge condition={dup.condition} />
                            <div
                              className="ml-auto flex flex-shrink-0 items-center gap-1.5"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <button
                                onClick={() => handleHide(dup, group.title)}
                                className="rounded p-1 text-content-faint transition-colors hover:text-amber-500"
                                title="Hide from duplicate detection"
                              >
                                <EyeOff size={12} />
                              </button>
                              <button
                                onClick={() => startEditingItem(dup, group.title)}
                                className="rounded p-1 text-content-faint transition-colors hover:text-accent"
                                title="Edit listing"
                              >
                                <Pencil size={12} />
                              </button>
                              <a
                                href={`https://www.ebay.com/itm/${dup.item_id}`}
                                target="_blank"
                                rel="noreferrer"
                                className="text-content-faint transition-colors hover:text-accent"
                              >
                                <ExternalLink size={12} />
                              </a>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            </>
          )}

          {/* --- Fuzzy match groups --- */}
          {fuzzyGroups.length > 0 && (
            <>
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <AlertTriangle size={16} className="text-amber-500" />
                  <h3 className="text-sm font-semibold text-content-primary">
                    Potential Duplicates — Different Titles ({fuzzyGroups.length})
                  </h3>
                </div>
                {bulkFuzzyGroups.length > 0 && (
                  <button
                    onClick={handleCombineAllFuzzy}
                    disabled={combiningAll || combiningIds.size > 0}
                    className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-60"
                    style={{ backgroundColor: "#0064D2" }}
                  >
                    {combiningAll ? <Loader2 size={14} className="animate-spin" /> : <Package size={14} />}
                    {combiningAll
                      ? `Combining... (${bulkFuzzyGroups.length} left)`
                      : `Combine All Fuzzy (${bulkFuzzyGroups.length})`}
                  </button>
                )}
              </div>
              <p className="mb-4 text-xs text-content-muted">
                These listings appear to be the same card based on your inventory records, structured eBay data, or
                title similarity. Groups marked “Verify” had a condition or finish assumed or contradicted — review
                those individually; bulk combine skips them.
              </p>

              <div className="space-y-3">
                {fuzzyGroups.map((group) => {
                  const isCombining = combiningIds.has(group.primary.item_id);
                  let badgeClass = "bg-orange-500/15 text-orange-500";
                  let badgeLabel = "Title Match";
                  if (group.match_type === "internal") {
                    badgeClass = "bg-emerald-500/15 text-emerald-500";
                    badgeLabel = "Inventory Match";
                  } else if (group.match_type === "aspects") {
                    badgeClass = "bg-amber-500/15 text-amber-500";
                    badgeLabel = "Aspect Match";
                  }
                  return (
                    <div key={group.primary.item_id} className="rounded-xl border border-amber-500/30 bg-surface p-4">
                      <div className="flex items-start gap-3">
                        {group.primary.image_url ? (
                          <ZoomThumb
                            src={group.primary.image_url}
                            alt={group.titles[0] || ""}
                            sizeClass="h-14 w-14"
                            className="rounded-lg"
                          />
                        ) : (
                          <div className="flex h-14 w-14 flex-shrink-0 items-center justify-center rounded-lg border border-border-input bg-elevated text-xs text-content-faint">
                            ?
                          </div>
                        )}
                        <div className="min-w-0 flex-1">
                          <div className="mb-1 flex items-center gap-2">
                            <span
                              className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-medium ${badgeClass}`}
                            >
                              {badgeLabel}
                            </span>
                            {group.confidence === "medium" && (
                              <span className="inline-flex rounded-full bg-rose-500/15 px-2 py-0.5 text-[10px] font-medium text-rose-500">
                                Verify
                              </span>
                            )}
                          </div>
                          <p className="mt-0.5 text-xs text-content-muted">
                            {group.total_quantity} total cards &rarr; 1 listing with qty {group.total_quantity}
                          </p>
                        </div>
                        <button
                          onClick={() => handleCombine(group, true)}
                          disabled={isCombining || combiningAll}
                          className="inline-flex flex-shrink-0 items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-60"
                          style={{ backgroundColor: "#0064D2" }}
                        >
                          {isCombining ? <Loader2 size={14} className="animate-spin" /> : <Package size={14} />}
                          {isCombining ? "Combining..." : "Combine"}
                        </button>
                      </div>

                      {/* Different titles list */}
                      {group.titles.length > 1 && (
                        <div className="mt-2 rounded-lg border border-amber-500/10 bg-amber-500/5 px-3 py-2">
                          <p className="mb-1 text-[10px] font-medium text-amber-500">Different titles found:</p>
                          {(() => {
                            const titleToItemId = new Map<string, string>();
                            if (group.primary.title) titleToItemId.set(group.primary.title, group.primary.item_id);
                            for (const d of group.duplicates) {
                              if (d.title && !titleToItemId.has(d.title)) titleToItemId.set(d.title, d.item_id);
                            }
                            return group.titles.map((t, i) => {
                              const itemId = titleToItemId.get(t);
                              return itemId ? (
                                <a
                                  key={i}
                                  href={`https://www.ebay.com/itm/${itemId}`}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="block truncate text-xs leading-relaxed text-content-secondary transition-colors hover:text-accent"
                                >
                                  {t}
                                </a>
                              ) : (
                                <p key={i} className="truncate text-xs leading-relaxed text-content-secondary">
                                  {t}
                                </p>
                              );
                            });
                          })()}
                        </div>
                      )}

                      {/* Primary + duplicates with per-item titles */}
                      <div className="mt-3 space-y-1.5">
                        <div className="rounded-lg border border-green-500/20 bg-green-500/5 px-3 py-2">
                          <div className="flex items-center gap-3">
                            <span className="inline-flex rounded-full bg-green-500/15 px-2 py-0.5 text-[10px] font-medium text-green-500">
                              KEEP
                            </span>
                            <span className="font-mono text-xs text-content-secondary">
                              ${(group.primary.price ?? 0).toFixed(2)}
                            </span>
                            <span className="text-xs text-content-muted">qty {group.primary.quantity}</span>
                            <span className="truncate font-mono text-[10px] text-content-faint">
                              {group.primary.sku || group.primary.item_id}
                            </span>
                            <ConditionBadge condition={group.primary.condition} />
                            <div className="ml-auto flex flex-shrink-0 items-center gap-1.5">
                              <button
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleHide(group.primary);
                                }}
                                className="rounded p-1 text-content-faint transition-colors hover:text-amber-500"
                                title="Hide from duplicate detection"
                              >
                                <EyeOff size={12} />
                              </button>
                              <button
                                onClick={(e) => {
                                  e.stopPropagation();
                                  startEditingItem(group.primary);
                                }}
                                className="rounded p-1 text-content-faint transition-colors hover:text-accent"
                                title="Edit listing"
                              >
                                <Pencil size={12} />
                              </button>
                              <a
                                href={`https://www.ebay.com/itm/${group.primary.item_id}`}
                                target="_blank"
                                rel="noreferrer"
                                className="text-content-faint transition-colors hover:text-accent"
                              >
                                <ExternalLink size={12} />
                              </a>
                            </div>
                          </div>
                          {group.primary.title && (
                            <p className="mt-1 truncate pl-[52px] text-[11px] text-content-muted">
                              {group.primary.title}
                            </p>
                          )}
                        </div>

                        {group.duplicates.map((dup) => (
                          <div
                            key={dup.item_id}
                            onClick={() => swapPrimary(group.primary.item_id, dup.item_id, true)}
                            className="cursor-pointer rounded-lg border border-red-500/10 bg-red-500/5 px-3 py-2 transition-colors hover:border-red-500/30 hover:bg-red-500/10"
                            title="Click to keep this listing instead"
                          >
                            <div className="flex items-center gap-3">
                              <span className="inline-flex rounded-full bg-red-500/15 px-2 py-0.5 text-[10px] font-medium text-red-500">
                                END
                              </span>
                              <span className="font-mono text-xs text-content-secondary">
                                ${(dup.price ?? 0).toFixed(2)}
                              </span>
                              <span className="text-xs text-content-muted">qty {dup.quantity}</span>
                              <span className="truncate font-mono text-[10px] text-content-faint">
                                {dup.sku || dup.item_id}
                              </span>
                              <ConditionBadge condition={dup.condition} />
                              <div
                                className="ml-auto flex flex-shrink-0 items-center gap-1.5"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <button
                                  onClick={() => handleHide(dup)}
                                  className="rounded p-1 text-content-faint transition-colors hover:text-amber-500"
                                  title="Hide from duplicate detection"
                                >
                                  <EyeOff size={12} />
                                </button>
                                <button
                                  onClick={() => startEditingItem(dup)}
                                  className="rounded p-1 text-content-faint transition-colors hover:text-accent"
                                  title="Edit listing"
                                >
                                  <Pencil size={12} />
                                </button>
                                <a
                                  href={`https://www.ebay.com/itm/${dup.item_id}`}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="text-content-faint transition-colors hover:text-accent"
                                >
                                  <ExternalLink size={12} />
                                </a>
                              </div>
                            </div>
                            {dup.title && (
                              <p className="mt-1 truncate pl-[52px] text-[11px] text-content-muted">{dup.title}</p>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </>
      )}

      {modalProps && <EditListingModal {...modalProps} />}

      <Toast toast={toast} />
    </>
  );
}
