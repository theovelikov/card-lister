import { ConditionBadge } from "@/components/inventory/badges";
import { ZoomThumb } from "@/components/review/ZoomThumb";
import Select from "@/components/ui/Select";
import { useListSort } from "@/hooks/useListSort";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { useSyncProgress } from "@/hooks/useSyncProgress";
import { useToast } from "@/hooks/useToast";
import {
  endEbayListing,
  getInventoryCache,
  getInventoryDuplicates,
  getListingMetrics,
  refreshInventoryCache,
  refreshListings,
  reviseEbayListing,
  type ListingMetricsResponse,
} from "@/lib/api";
import { codeField, matchesQuery, textField } from "@/lib/fuzzySearch";
import type { InventoryCacheItem, InventoryCacheMetadata, InventoryDuplicatesResponse } from "@/types";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ExternalLink,
  Loader2,
  Pencil,
  RefreshCw,
  RotateCw,
  Search,
  ShoppingBag,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { EditListingModal } from "./EditListingModal";
import { SyncProgress } from "./SyncProgress";
import { Toast } from "./Toast";

type SortKey = "title" | "price" | "quantity" | "sold" | "views" | "sku";

type QuickFilter = "all" | "dups" | "soldout" | "noimage";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function relativeTime(ts: number): string {
  const seconds = Math.floor(Date.now() / 1000 - ts);
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

const CONDITION_CODES = /^(NM|LP|MP|HP|DMG)$/;

function itemCondition(item: InventoryCacheItem): string | null {
  const resolved = item.resolved_condition ?? item.condition;
  if (resolved && CONDITION_CODES.test(resolved)) return resolved;
  const m = item.title.match(/\((NM|LP|MP|HP|DMG)\)/i);
  return m ? m[1].toUpperCase() : null;
}

function formatMoney(value: number): string {
  return `$${value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function EbayListingsView({ visible }: { visible?: boolean }) {
  const [items, setItems] = useState<InventoryCacheItem[]>([]);
  const [metadata, setMetadata] = useState<InventoryCacheMetadata | null>(null);
  const [dupData, setDupData] = useState<InventoryDuplicatesResponse | null>(null);
  const [listingMetrics, setListingMetrics] = useState<ListingMetricsResponse["metrics"] | null>(null);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const syncStatus = useSyncProgress(syncing);

  const { toast, showToast } = useToast();

  const [search, setSearch] = useState("");
  const [quickFilter, setQuickFilter] = useState<QuickFilter>("all");

  const [skuGroups_selected, setSkuGroupsSelected] = useState<string[]>([]);
  const { sortKey, sortDir, handleSort } = useListSort<SortKey>("title");
  const [selectedTitle, setSelectedTitle] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  // 820px of grid in a ~366px viewport meant over half the table sat off-screen
  // behind a scrollbar iOS renders as an invisible overlay. Below lg, keep the
  // columns you actually act on and fold the rest under the title.
  // Must stay above this component's early returns — it is a hook.
  const compact = !useMediaQuery("(min-width: 1024px)");

  // Editing state
  const [editingItemId, setEditingItemId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editPrice, setEditPrice] = useState("");
  const [editQuantity, setEditQuantity] = useState("");
  const [editCondition, setEditCondition] = useState("");
  const [saving, setSaving] = useState(false);
  const [ending, setEnding] = useState(false);

  // Per-listing refresh (end + relist) state
  const [refreshConfirmItem, setRefreshConfirmItem] = useState<InventoryCacheItem | null>(null);
  const [refreshingId, setRefreshingId] = useState<string | null>(null);

  const startEditing = (item: InventoryCacheItem) => {
    setEditingItemId(item.item_id);
    setEditTitle(item.title);
    setEditPrice(item.price != null ? item.price.toFixed(2) : "");
    setEditQuantity(String(item.quantity ?? 1));
    const rawCond = item.condition && /^(NM|LP|MP|HP|DMG)$/.test(item.condition) ? item.condition : "";
    const condMatch = item.title.match(/\((NM|LP|MP|HP|DMG)\)/i);
    setEditCondition(rawCond || (condMatch ? condMatch[1].toUpperCase() : ""));
  };

  const cancelEditing = () => {
    setEditingItemId(null);
    setEditTitle("");
    setEditPrice("");
    setEditQuantity("");
    setEditCondition("");
  };

  const saveEditing = async (imageUpdates?: { picture_urls: string[] }) => {
    if (!editingItemId) return;
    setSaving(true);
    try {
      const original = items.find((it) => it.item_id === editingItemId);
      const updates: {
        title?: string;
        price?: number;
        quantity?: number;
        condition?: string;
        picture_urls?: string[];
      } = {};
      if (original && editTitle !== original.title) updates.title = editTitle;
      const newPrice = parseFloat(editPrice);
      if (!isNaN(newPrice) && original && newPrice !== original.price) updates.price = newPrice;
      const newQty = parseInt(editQuantity);
      if (!isNaN(newQty) && original && newQty !== original.quantity) updates.quantity = newQty;
      if (editCondition) {
        const origCond = original?.title.match(/\((NM|LP|MP|HP|DMG)\)/i);
        if (!origCond || origCond[1].toUpperCase() !== editCondition) updates.condition = editCondition;
      }
      if (imageUpdates?.picture_urls) {
        updates.picture_urls = imageUpdates.picture_urls;
      }

      if (Object.keys(updates).length === 0) {
        cancelEditing();
        return;
      }

      await reviseEbayListing(editingItemId, updates);

      setItems((prev) =>
        prev.map((it) =>
          it.item_id === editingItemId
            ? {
                ...it,
                ...(updates.title ? { title: updates.title } : {}),
                ...(updates.price != null ? { price: updates.price } : {}),
                ...(updates.quantity != null ? { quantity: updates.quantity } : {}),
                ...(updates.picture_urls
                  ? { image_urls: updates.picture_urls, image_url: updates.picture_urls[0] }
                  : {}),
              }
            : it
        )
      );
      showToast("Listing updated on eBay", "success");
      cancelEditing();
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Failed to save", "error");
    } finally {
      setSaving(false);
    }
  };

  const handleEndListing = async () => {
    if (!editingItemId) return;
    setEnding(true);
    try {
      await endEbayListing(editingItemId);
      setItems((prev) => prev.filter((it) => it.item_id !== editingItemId));
      showToast("Listing ended on eBay", "success");
      cancelEditing();
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Failed to end listing", "error");
    } finally {
      setEnding(false);
    }
  };

  const handleRefresh = async () => {
    const target = refreshConfirmItem;
    if (!target?.item_id) return;
    setRefreshingId(target.item_id);
    try {
      const res = await refreshListings([target.item_id]);
      const r = res.results[0];
      if (r?.status === "refreshed" && r.new_item_id) {
        const newId = r.new_item_id;
        // Point the row at the relisted item; the old id is dead on eBay.
        setItems((prev) => prev.map((it) => (it.item_id === target.item_id ? { ...it, item_id: newId } : it)));
        showToast("Listing refreshed — ended and relisted on eBay", "success");
      } else if (r?.ended_but_not_relisted) {
        showToast(`Listing ended but relist failed: ${r.error ?? "unknown error"}`, "error");
      } else {
        showToast(r?.error ?? "Refresh failed", "error");
      }
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Refresh failed", "error");
    } finally {
      setRefreshingId(null);
      setRefreshConfirmItem(null);
    }
  };

  const duplicateTitleSet = useMemo(() => {
    const set = new Set<string>();
    if (dupData) for (const group of dupData.groups) set.add(group.title);
    return set;
  }, [dupData]);

  const loadData = useCallback(async () => {
    try {
      const [cache, dups, metrics] = await Promise.all([
        getInventoryCache(true),
        getInventoryDuplicates(),
        getListingMetrics(),
      ]);
      setMetadata(cache.metadata);
      setItems(cache.items ?? []);
      setDupData(dups);
      setListingMetrics(metrics?.metrics ?? null);
    } catch {
      setMetadata(null);
      setItems([]);
      setDupData(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleSync = async () => {
    setSyncing(true);
    try {
      const result = await refreshInventoryCache();
      await loadData();
      const count = result.total_items ?? items.length;
      showToast(`Synced ${count.toLocaleString()} listings from eBay`, "success");
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Sync failed", "error");
    } finally {
      setSyncing(false);
    }
  };

  const SortIcon = ({ col }: { col: SortKey }) => {
    if (sortKey !== col) return <ArrowUpDown size={12} className="text-content-faint" />;
    return sortDir === "asc" ? (
      <ArrowUp size={12} className="text-accent" />
    ) : (
      <ArrowDown size={12} className="text-accent" />
    );
  };

  const skuGroups = useMemo(() => {
    const groupCounts = new Map<string, number>();
    const inc = (g: string) => groupCounts.set(g, (groupCounts.get(g) ?? 0) + 1);

    for (const it of items) {
      const s = it.sku;
      if (!s) continue;
      const m1 = s.match(/^(.+)-\s*\d+$/);
      if (m1) {
        inc(m1[1].trimEnd());
        continue;
      }
      const m2 = s.match(/^(.+?)\s+-\s+\S+$/);
      if (m2) {
        inc(m2[1].trimEnd());
        continue;
      }
      const m3 = s.match(/^([a-zA-Z]+)\d+$/);
      if (m3) {
        inc(m3[1]);
        continue;
      }
      inc(s);
    }
    return [...groupCounts.entries()]
      .filter(([, count]) => count >= 2)
      .map(([g]) => g)
      .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  }, [items]);

  const quickFilterCounts = useMemo(
    () => ({
      dups: items.filter((it) => duplicateTitleSet.has(it.title)).length,
      soldout: items.filter((it) => (it.quantity ?? 0) === 0).length,
      noimage: items.filter((it) => !it.image_url).length,
    }),
    [items, duplicateTitleSet]
  );

  const rows = useMemo(() => {
    let filtered = items;
    if (quickFilter === "dups") filtered = filtered.filter((it) => duplicateTitleSet.has(it.title));
    else if (quickFilter === "soldout") filtered = filtered.filter((it) => (it.quantity ?? 0) === 0);
    else if (quickFilter === "noimage") filtered = filtered.filter((it) => !it.image_url);
    if (skuGroups_selected.length > 0) {
      filtered = filtered.filter((it) =>
        skuGroups_selected.some(
          (g) => it.sku === g || it.sku.startsWith(g + "-") || it.sku.startsWith(g + " -") || it.sku.startsWith(g + " ")
        )
      );
    }
    if (search) {
      filtered = filtered.filter((it) =>
        matchesQuery(search, [textField(it.title), codeField(it.sku), codeField(it.item_id)])
      );
    }
    if (sortKey) {
      const dir = sortDir === "asc" ? 1 : -1;
      filtered = [...filtered].sort((a, b) => {
        switch (sortKey) {
          case "title":
            return dir * a.title.localeCompare(b.title);
          case "price":
            return dir * ((a.price ?? 0) - (b.price ?? 0));
          case "quantity":
            return dir * (a.quantity - b.quantity);
          case "sold":
            return dir * ((a.quantity_sold ?? 0) - (b.quantity_sold ?? 0));
          case "views":
            return dir * ((listingMetrics?.[a.item_id]?.views ?? -1) - (listingMetrics?.[b.item_id]?.views ?? -1));
          case "sku":
            return dir * a.sku.localeCompare(b.sku);
          default:
            return 0;
        }
      });
    }
    return filtered;
  }, [items, quickFilter, duplicateTitleSet, skuGroups_selected, search, sortKey, sortDir, listingMetrics]);

  const stats = useMemo(() => {
    const totalQty = items.reduce((sum, it) => sum + (it.quantity ?? 0), 0);
    const totalSold = items.reduce((sum, it) => sum + (it.quantity_sold ?? 0), 0);
    const totalValue = items.reduce((sum, it) => sum + (it.price ?? 0) * (it.quantity ?? 1), 0);
    const priced = items.filter((it) => it.price != null);
    const avgPrice = priced.length > 0 ? priced.reduce((sum, it) => sum + (it.price ?? 0), 0) / priced.length : 0;
    const soldValue = items.reduce((sum, it) => sum + (it.price ?? 0) * (it.quantity_sold ?? 0), 0);
    return { total: items.length, totalQty, totalSold, totalValue, avgPrice, soldValue };
  }, [items]);

  const filteredValue = useMemo(() => rows.reduce((sum, it) => sum + (it.price ?? 0) * (it.quantity ?? 1), 0), [rows]);

  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 52,
    overscan: 10,
  });

  useEffect(() => {
    if (visible) virtualizer.measure();
  }, [visible, virtualizer]);

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 size={24} className="animate-spin text-content-muted" />
      </div>
    );
  }

  if (!metadata) {
    return (
      <div className="mx-auto max-w-lg py-16 text-center">
        <div className="mx-auto mb-6 flex h-16 w-16 items-center justify-center rounded-2xl bg-accent/10">
          <ShoppingBag size={28} className="text-accent" />
        </div>
        <h2 className="text-xl font-bold text-content-primary">Sync your eBay inventory</h2>
        <p className="mt-2 text-sm text-content-muted">
          Fetch all your active eBay listings so you can browse them here and find duplicate titles.
        </p>
        <button
          onClick={handleSync}
          disabled={syncing}
          className="mt-6 inline-flex items-center gap-2 rounded-lg px-5 py-2.5 text-sm font-medium text-white transition-colors"
          style={{ backgroundColor: "#0064D2" }}
        >
          {syncing ? <Loader2 size={16} className="animate-spin" /> : <RefreshCw size={16} />}
          {syncing ? "Syncing..." : "Sync from eBay"}
        </button>
        {syncing && (
          <div className="mx-auto mt-4 max-w-sm text-left">
            <SyncProgress status={syncStatus} />
          </div>
        )}
      </div>
    );
  }

  const gridCols = compact ? "28px 44px 1fr 72px 76px" : "28px 48px 1fr 56px 90px 56px 56px 64px 150px 92px";
  const minTableWidth = compact ? undefined : 820;

  return (
    <>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="text-sm text-content-muted">
          {stats.total.toLocaleString()} listings
          {metadata && <> &middot; Last synced {relativeTime(metadata.fetched_at)}</>}
        </p>
        <button
          onClick={handleSync}
          disabled={syncing}
          className="inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-60"
          style={{ backgroundColor: "#0064D2" }}
        >
          {syncing ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />}
          {syncing ? "Syncing..." : "Sync from eBay"}
        </button>
      </div>

      <SyncProgress status={syncStatus} className="mt-3" />

      <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {[
          { label: "Listings", value: stats.total.toLocaleString() },
          {
            label: "Available Qty",
            value: stats.totalQty.toLocaleString(),
            sub: `${quickFilterCounts.soldout.toLocaleString()} sold out`,
          },
          { label: "Total Value", value: formatMoney(stats.totalValue) },
          { label: "Avg Price", value: formatMoney(stats.avgPrice) },
          { label: "Sold", value: stats.totalSold.toLocaleString(), sub: `${formatMoney(stats.soldValue)} value` },
          {
            label: "Duplicate Titles",
            value: (dupData?.total_duplicates ?? 0).toLocaleString(),
            sub: `${(dupData?.total_affected_items ?? 0).toLocaleString()} listings`,
          },
        ].map((s) => (
          <div key={s.label} className="rounded-lg border border-border bg-inset p-4">
            <p className="font-mono text-xl font-semibold tabular-nums text-content-primary">{s.value}</p>
            <p className="mt-0.5 text-xs text-content-muted">
              {s.label}
              {s.sub && <span className="text-content-faint"> &middot; {s.sub}</span>}
            </p>
          </div>
        ))}
      </div>

      <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <div className="flex items-center gap-1.5">
            {(
              [
                { key: "all", label: "All", count: items.length },
                { key: "dups", label: "Duplicates", count: quickFilterCounts.dups },
                { key: "soldout", label: "Sold out", count: quickFilterCounts.soldout },
                { key: "noimage", label: "No image", count: quickFilterCounts.noimage },
              ] as { key: QuickFilter; label: string; count: number }[]
            ).map((f) => (
              <button
                key={f.key}
                onClick={() => setQuickFilter(f.key)}
                className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                  quickFilter === f.key
                    ? "bg-accent/15 text-accent"
                    : "bg-inset text-content-muted hover:text-content-secondary"
                }`}
              >
                {f.label} <span className="tabular-nums opacity-70">{f.count.toLocaleString()}</span>
              </button>
            ))}
          </div>
          <div className="min-w-48">
            <Select
              isMulti
              value={skuGroups_selected}
              onChange={setSkuGroupsSelected}
              options={skuGroups.map((g) => ({ label: g, value: g }))}
              placeholder="All SKU groups"
              compact
            />
          </div>
          <div className="relative w-full sm:w-auto">
            <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-content-muted" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter by title, SKU, or item ID..."
              className="input-field w-full py-1.5 pl-8 pr-8 text-xs sm:w-72"
            />
            {search && (
              <button
                onClick={() => setSearch("")}
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-content-muted hover:text-content-secondary"
              >
                <X size={12} />
              </button>
            )}
          </div>
        </div>
      </div>

      <div className="mt-4 overflow-x-auto rounded-xl border border-border bg-surface">
        <div
          className="grid items-center border-b border-border"
          data-compact={compact}
          style={{ gridTemplateColumns: gridCols, minWidth: minTableWidth }}
        >
          <div />
          <div />
          <button
            onClick={() => handleSort("title")}
            className="flex select-none items-center gap-1 px-3 py-2.5 text-left text-xs font-medium text-content-muted"
          >
            Title <SortIcon col="title" />
          </button>
          {!compact && <div className="px-2 py-2.5 text-center text-xs font-medium text-content-muted">Cond</div>}
          <button
            onClick={() => handleSort("price")}
            className="flex select-none items-center justify-end gap-1 px-3 py-2.5 text-xs font-medium text-content-muted"
          >
            Price <SortIcon col="price" />
          </button>
          {!compact && (
            <button
              onClick={() => handleSort("quantity")}
              className="flex select-none items-center justify-end gap-1 px-3 py-2.5 text-xs font-medium text-content-muted"
            >
              Qty <SortIcon col="quantity" />
            </button>
          )}
          {!compact && (
            <button
              onClick={() => handleSort("sold")}
              className="flex select-none items-center justify-end gap-1 px-3 py-2.5 text-xs font-medium text-content-muted"
            >
              Sold <SortIcon col="sold" />
            </button>
          )}
          {!compact && (
            <button
              onClick={() => handleSort("views")}
              className="flex select-none items-center justify-end gap-1 px-3 py-2.5 text-xs font-medium text-content-muted"
              title="Views in the last 30 days (from the analytics sync)"
            >
              Views <SortIcon col="views" />
            </button>
          )}
          {!compact && (
            <button
              onClick={() => handleSort("sku")}
              className="flex select-none items-center gap-1 px-3 py-2.5 text-left text-xs font-medium text-content-muted"
            >
              SKU <SortIcon col="sku" />
            </button>
          )}
          <div />
        </div>

        <div
          ref={scrollRef}
          className="overflow-auto overscroll-contain"
          style={{ maxHeight: "calc(100dvh - 420px)", minWidth: minTableWidth }}
        >
          {rows.length === 0 ? (
            <div className="px-4 py-12 text-center">
              <p className="text-sm text-content-muted">No items match your filters</p>
              {(search || quickFilter !== "all" || skuGroups_selected.length > 0) && (
                <button
                  onClick={() => {
                    setSearch("");
                    setQuickFilter("all");
                    setSkuGroupsSelected([]);
                  }}
                  className="mt-2 text-xs text-accent hover:underline"
                >
                  Clear filters
                </button>
              )}
            </div>
          ) : (
            <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
              {virtualizer.getVirtualItems().map((vRow) => {
                const item = rows[vRow.index];
                const isDup = duplicateTitleSet.has(item.title);
                const isSelected = editingItemId === item.item_id;
                const isHighlighted = selectedTitle !== null && item.title === selectedTitle;
                return (
                  <div
                    key={vRow.key}
                    data-index={vRow.index}
                    ref={virtualizer.measureElement}
                    onClick={() => {
                      if (editingItemId === item.item_id) return;
                      setSelectedTitle(selectedTitle === item.title ? null : item.title);
                    }}
                    className={`grid cursor-pointer items-center border-b border-border/40 transition-colors ${isSelected ? "border-l-2 border-l-accent bg-accent/10" : isHighlighted ? "bg-accent/8 border-l-2 border-l-accent" : "hover:bg-elevated/40"}`}
                    style={{
                      gridTemplateColumns: gridCols,
                      minWidth: minTableWidth,
                      position: "absolute",
                      top: 0,
                      left: 0,
                      width: "100%",
                      height: `${vRow.size}px`,
                      transform: `translateY(${vRow.start}px)`,
                    }}
                  >
                    <div className="flex items-center justify-center">
                      {isDup && <span className="inline-block h-2 w-2 rounded-full bg-yellow-500" />}
                    </div>
                    <div className="py-1">
                      {item.image_url && (
                        <ZoomThumb src={item.image_url} alt={item.title || ""} sizeClass="h-10 w-10" />
                      )}
                    </div>
                    <div className="min-w-0 px-3">
                      <p className="truncate text-xs text-content-secondary">{item.title}</p>
                      {compact && (
                        <p className="mt-0.5 truncate text-[10px] text-content-faint">
                          {itemCondition(item)} · qty {item.quantity}
                          {(item.quantity_sold ?? 0) > 0 ? ` · ${item.quantity_sold} sold` : ""}
                        </p>
                      )}
                    </div>
                    {!compact && (
                      <div className="flex justify-center px-1">
                        <ConditionBadge condition={itemCondition(item)} />
                      </div>
                    )}
                    <div className="px-3 text-right font-mono text-xs tabular-nums text-content-secondary">
                      {item.price != null ? `$${item.price.toFixed(2)}` : "—"}
                    </div>
                    {!compact && (
                      <>
                        <div
                          className={`px-3 text-right font-mono text-xs tabular-nums ${(item.quantity ?? 0) === 0 ? "text-red-400" : "text-content-muted"}`}
                        >
                          {item.quantity}
                        </div>
                        <div className="px-3 text-right font-mono text-xs tabular-nums text-content-muted">
                          {(item.quantity_sold ?? 0) > 0 ? (
                            item.quantity_sold
                          ) : (
                            <span className="text-content-faint">—</span>
                          )}
                        </div>
                        <div
                          className="px-3 text-right font-mono text-xs tabular-nums text-content-muted"
                          title={
                            listingMetrics?.[item.item_id]?.watchers != null
                              ? `${listingMetrics[item.item_id].watchers} watcher(s)`
                              : undefined
                          }
                        >
                          {listingMetrics?.[item.item_id]?.views != null ? (
                            listingMetrics[item.item_id].views
                          ) : (
                            <span className="text-content-faint">—</span>
                          )}
                        </div>
                      </>
                    )}
                    {!compact && (
                      <div className="truncate px-3 font-mono text-[10px] text-content-faint">{item.sku}</div>
                    )}
                    <div className="flex items-center justify-center gap-1">
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          startEditing(item);
                        }}
                        className="inline-flex rounded p-1 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
                        title="Edit listing"
                      >
                        <Pencil size={12} />
                      </button>
                      {item.item_id && (
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            setRefreshConfirmItem(item);
                          }}
                          disabled={refreshingId === item.item_id}
                          className="inline-flex rounded p-1 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent disabled:opacity-60"
                          title="Refresh (end & relist)"
                        >
                          {refreshingId === item.item_id ? (
                            <Loader2 size={12} className="animate-spin" />
                          ) : (
                            <RotateCw size={12} />
                          )}
                        </button>
                      )}
                      {item.item_id && (
                        <a
                          href={`https://www.ebay.com/itm/${item.item_id}`}
                          target="_blank"
                          rel="noreferrer"
                          onClick={(e) => e.stopPropagation()}
                          className="inline-flex rounded p-1 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
                          title="View on eBay"
                        >
                          <ExternalLink size={12} />
                        </a>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {rows.length > 0 && (
          <div className="flex items-center justify-between border-t border-border px-4 py-2">
            <p className="text-xs text-content-faint">
              Showing {rows.length.toLocaleString()} of {items.length.toLocaleString()} listings
              {search && ` matching "${search}"`}
            </p>
            <p className="font-mono text-xs tabular-nums text-content-faint">{formatMoney(filteredValue)} value</p>
          </div>
        )}
      </div>

      {editingItemId && (
        <EditListingModal
          editingItemId={editingItemId}
          editTitle={editTitle}
          setEditTitle={setEditTitle}
          editPrice={editPrice}
          setEditPrice={setEditPrice}
          editQuantity={editQuantity}
          setEditQuantity={setEditQuantity}
          editCondition={editCondition}
          setEditCondition={setEditCondition}
          saving={saving}
          onSave={saveEditing}
          onCancel={cancelEditing}
          onEndListing={handleEndListing}
          ending={ending}
          initialImageUrls={(() => {
            const editItem = items.find((it) => it.item_id === editingItemId);
            return editItem?.image_urls ?? (editItem?.image_url ? [editItem.image_url] : []);
          })()}
        />
      )}

      {refreshConfirmItem && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm"
          onClick={() => {
            if (!refreshingId) setRefreshConfirmItem(null);
          }}
        >
          <div
            className="w-full max-w-md rounded-xl border border-border bg-surface shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-border px-5 py-4">
              <h3 className="text-base font-semibold text-content-primary">Refresh listing?</h3>
              <button
                onClick={() => {
                  if (!refreshingId) setRefreshConfirmItem(null);
                }}
                className="rounded p-1 text-content-muted transition-colors hover:text-content-secondary"
              >
                <X size={16} />
              </button>
            </div>
            <div className="px-5 py-4">
              <p className="truncate text-sm font-medium text-content-secondary">{refreshConfirmItem.title}</p>
              <p className="mt-2 text-sm text-content-muted">
                This will <span className="font-medium text-content-secondary">end and relist</span> the listing on
                eBay, giving it a fresh listing date to improve search ranking. The eBay item ID will change.
              </p>
            </div>
            <div className="flex items-center justify-end gap-2 border-t border-border px-5 py-3">
              <button
                onClick={() => setRefreshConfirmItem(null)}
                disabled={!!refreshingId}
                className="rounded-lg px-4 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                onClick={handleRefresh}
                disabled={!!refreshingId}
                className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-60"
                style={{ backgroundColor: "#0064D2" }}
              >
                {refreshingId ? <Loader2 size={14} className="animate-spin" /> : <RotateCw size={14} />}
                {refreshingId ? "Refreshing..." : "Refresh listing"}
              </button>
            </div>
          </div>
        </div>
      )}

      <Toast toast={toast} />
    </>
  );
}
