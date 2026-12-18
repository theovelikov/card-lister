import { ListingCreditsView } from "@/components/inventory/ListingCreditsView";
import { ZoomThumb } from "@/components/review/ZoomThumb";
import { useAppInfo } from "@/hooks/useAppInfo";
import { FILTER_CHIPS, useListingHealth } from "@/hooks/useListingHealth";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { usePersistentState } from "@/hooks/usePersistentState";
import { getCachedAspectAudit } from "@/lib/api";
import { visibleForMode } from "@/lib/devMode";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowRight, CheckCircle2, ExternalLink, Heart, Loader2, RefreshCw, Wrench, Zap } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { AspectAuditView } from "./AspectAuditView";
import { AgeBadge, ScoreBadge } from "./badges";
import { HealthFixPreviewModal } from "./HealthFixPreviewModal";
import { ListingRefresherView } from "./ListingRefresherView";
import { PriceAuditView } from "./PriceAuditView";
import { RefreshButton } from "./RefreshButton";
import { RefreshConfirmModal } from "./RefreshConfirmModal";
import { Toast } from "./Toast";
import { ViewHeader } from "./ViewHeader";

// ---------------------------------------------------------------------------
// Issue label helper (avoids deep ternary)
// ---------------------------------------------------------------------------

// Left-edge accent that turns the row list into a health heat map.
function scoreTierBorder(score: number): string {
  if (score >= 80) return "border-l-emerald-500/60";
  if (score >= 50) return "border-l-amber-500/60";
  return "border-l-red-500/60";
}

function issueLabel(type: string): string {
  const labels: Record<string, string> = {
    missing_specifics: "Specifics",
    title_short: "Title",
    title_broken: "Title",
    title_weak: "Title",
    condition_mismatch: "Condition",
    single_photo: "Photo",
    stale: "Stale",
    aging: "Aging",
  };
  return labels[type] ?? type;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

type SubTab = "health" | "refresher" | "aspect-audit" | "price-audit" | "credits";

const SUB_TABS: { key: SubTab; label: string; devOnly?: boolean }[] = [
  { key: "refresher", label: "Refresher" },
  { key: "health", label: "Health" },
  { key: "aspect-audit", label: "Aspect Audit" },
  { key: "price-audit", label: "Price Audit" },
  { key: "credits", label: "Credits", devOnly: true },
];

export function ListingHealthView({ visible }: { visible?: boolean }) {
  const [storedSubTab, setSubTab] = usePersistentState<SubTab>("listing-health-subtab", "refresher");
  const { devMode } = useAppInfo();
  const modeSubTabs = visibleForMode(SUB_TABS, devMode);
  const subTab = modeSubTabs.some((t) => t.key === storedSubTab) ? storedSubTab : "refresher";
  const [auditCount, setAuditCount] = useState<number | null>(null);

  useEffect(() => {
    getCachedAspectAudit()
      .then((data) => setAuditCount(data?.items.length ?? 0))
      .catch(() => setAuditCount(0));
  }, []);

  const visibleSubTabs = modeSubTabs.filter((t) => {
    if (t.key === "aspect-audit") return auditCount === null || auditCount > 0;
    return true;
  });

  return (
    <>
      <div className="mb-4 flex gap-1">
        {visibleSubTabs.map(({ key, label }) => (
          <button
            key={key}
            onClick={() => setSubTab(key)}
            className={`rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
              subTab === key ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
            }`}
          >
            {label}
            {key === "aspect-audit" && auditCount != null && auditCount > 0 && (
              <span className="ml-1.5 rounded-full bg-orange-500/15 px-1.5 py-0.5 font-mono text-[10px] text-orange-500">
                {auditCount}
              </span>
            )}
          </button>
        ))}
      </div>

      {subTab === "refresher" && <ListingRefresherView visible={visible} />}
      {subTab === "aspect-audit" && <AspectAuditView visible={visible} onCountChange={setAuditCount} />}
      {subTab === "price-audit" && <PriceAuditView visible={visible} />}
      {subTab === "health" && <HealthContent visible={visible} />}
      {subTab === "credits" && <ListingCreditsView visible={visible} />}
    </>
  );
}

function HealthContent({ visible }: { visible?: boolean }) {
  const h = useListingHealth(visible);
  const scrollRef = useRef<HTMLDivElement>(null);

  const virtualizer = useVirtualizer({
    count: h.filteredItems.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 64,
    overscan: 10,
  });

  // 402px of fixed tracks does not fit a phone, and this grid has no
  // overflow-x ancestor — it pushed the entire page sideways and let the
  // header scroll out of sync with the rows. Same compact approach as
  // ListingRefresherView.
  const compact = !useMediaQuery("(min-width: 1024px)");
  const gridCols = compact ? "28px 44px 1fr 50px 28px" : "28px 56px 1fr 50px 120px 50px 70px 28px";

  const avgScore = h.items.length ? Math.round(h.items.reduce((s, i) => s + i.health_score, 0) / h.items.length) : 0;
  const fixableCount = h.items.filter((i) => i.has_fix_available).length;
  const avgTierBar = avgScore >= 80 ? "bg-emerald-500" : avgScore >= 50 ? "bg-amber-500" : "bg-red-500";
  const avgTierText = avgScore >= 80 ? "text-emerald-500" : avgScore >= 50 ? "text-amber-500" : "text-red-500";

  return (
    <>
      {/* Header */}
      <ViewHeader
        title="Listing Health"
        description="Analyze listing quality and optimize titles, item specifics, and visibility."
        lastSyncedAt={h.scannedAt}
        lastSyncedLabel="Last scanned"
        actions={
          <RefreshButton onClick={() => h.handleScan()} loading={h.scanning} disabled={h.scanning || h.applying} />
        }
      />

      {/* Stats row */}
      {h.scanned && h.items.length > 0 && (
        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-lg border border-border bg-inset p-4">
            <p className="font-mono text-xl font-semibold tabular-nums text-content-primary">
              {h.stats.total.toLocaleString()}
            </p>
            <p className="mt-0.5 text-xs text-content-muted">Total Listings</p>
          </div>

          <div className="rounded-lg border border-border bg-inset p-4">
            <p className="font-mono text-xl font-semibold tabular-nums text-amber-500">
              {h.stats.issues.toLocaleString()}
            </p>
            <p className="mt-0.5 text-xs text-content-muted">Needs Work</p>
          </div>

          <div className="rounded-lg border border-border bg-inset p-4">
            <p className={`font-mono text-xl font-semibold tabular-nums ${avgTierText}`}>{avgScore}</p>
            <p className="mt-0.5 text-xs text-content-muted">Avg Score</p>
            <div className="mt-2 h-1 overflow-hidden rounded-full bg-border">
              <div className={`h-full rounded-full ${avgTierBar}`} style={{ width: `${avgScore}%` }} />
            </div>
          </div>

          <div className="rounded-lg border border-border bg-inset p-4">
            <p className="font-mono text-xl font-semibold tabular-nums text-accent">{fixableCount.toLocaleString()}</p>
            <p className="mt-0.5 text-xs text-content-muted">Fixable</p>
          </div>
        </div>
      )}

      {/* Filter chips + actions */}
      {h.scanned && (
        <div className="mt-4 flex items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {FILTER_CHIPS.map((chip) => {
              const count = h.filterCount(chip.key);
              return (
                <button
                  key={chip.key}
                  onClick={() => h.setFilter(chip.key)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                    h.filter === chip.key
                      ? "bg-accent/15 text-accent"
                      : "text-content-tertiary hover:text-content-primary"
                  }`}
                >
                  {chip.label}
                  {count > 0 && <span className="ml-1 font-mono text-[10px] opacity-60">{count}</span>}
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-2">
            {h.selected.size > 0 && (h.filter === "reindex" || h.filter === "stale") && (
              <>
                <button
                  onClick={h.handleReindex}
                  disabled={h.applying}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
                >
                  <Zap size={12} />
                  Re-index ({h.selected.size})
                </button>
                <button
                  onClick={h.handleRelist}
                  disabled={h.applying}
                  title="End + relist for a fresh listing — dead stock only (kept if it has sales/traffic)"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
                >
                  <RefreshCw size={12} />
                  Relist ({h.selected.size})
                </button>
              </>
            )}
            {h.selected.size > 0 && (
              <button
                onClick={h.handleFixSelected}
                disabled={h.applying || h.loadingPreviews}
                className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-accent-hover disabled:opacity-60"
              >
                {h.loadingPreviews ? <Loader2 size={12} className="animate-spin" /> : <Wrench size={12} />}
                Optimize ({h.selected.size})
              </button>
            )}
          </div>
        </div>
      )}

      {/* Progress */}
      {h.applyProgress && (
        <div className="mt-3 flex items-center gap-2 rounded-lg border border-accent/20 bg-accent/5 px-4 py-2.5 text-sm text-accent">
          <Loader2 size={14} className="animate-spin" />
          {h.applyProgress}
        </div>
      )}

      {/* Content */}
      {h.scanning && !h.scanned ? (
        <div className="flex flex-col items-center justify-center py-20 text-center">
          <Loader2 size={24} className="animate-spin text-content-muted" />
          <p className="mt-3 text-sm text-content-muted">Scanning listings…</p>
        </div>
      ) : !h.scanned ? (
        <div className="mx-auto max-w-lg py-20 text-center">
          <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-accent/10">
            <Heart size={28} className="text-accent" />
          </div>
          <h2 className="text-xl font-bold text-content-primary">Listing Health</h2>
          <p className="mx-auto mt-2 max-w-sm text-sm text-content-muted">
            Scan your eBay listings to find optimization opportunities — missing item specifics, weak titles, and
            listings ready for re-indexing.
          </p>
          <RefreshButton onClick={() => h.handleScan()} loading={h.scanning} size="lg" className="mt-6" />
        </div>
      ) : h.filteredItems.length === 0 ? (
        <div className="mx-auto max-w-lg py-16 text-center">
          <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-emerald-500/10">
            <CheckCircle2 size={28} className="text-emerald-500" />
          </div>
          <h2 className="text-xl font-bold text-content-primary">
            {h.filter === "all" ? "No listings found" : "No listings match this filter"}
          </h2>
          <p className="mt-2 text-sm text-content-muted">
            {h.filter === "issues" ? "All listings are well-optimized." : "Try a different filter or scan again."}
          </p>
        </div>
      ) : (
        <div className="mt-4 rounded-xl border border-border bg-surface">
          {/* Table header */}
          <div className="grid items-center border-b border-border" style={{ gridTemplateColumns: gridCols }}>
            <div className="flex items-center justify-center px-1 py-2.5">
              <input
                type="checkbox"
                checked={h.selectableItems.length > 0 && h.selectableItems.every((i) => h.selected.has(i.item_id))}
                onChange={h.toggleSelectAll}
                className="accent-accent"
              />
            </div>
            <div />
            <div className="px-3 py-2.5 text-xs font-medium text-content-muted">Card</div>
            <div className="px-1 py-2.5 text-center text-xs font-medium text-content-muted">Score</div>
            {!compact && <div className="px-3 py-2.5 text-xs font-medium text-content-muted">Issues</div>}
            {!compact && <div className="px-1 py-2.5 text-center text-xs font-medium text-content-muted">Age</div>}
            {!compact && <div className="px-3 py-2.5 text-right text-xs font-medium text-content-muted">Price</div>}
            <div />
          </div>

          {/* Virtual rows */}
          <div ref={scrollRef} className="overflow-auto" style={{ maxHeight: "calc(100dvh - 420px)", minHeight: 200 }}>
            <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
              {virtualizer.getVirtualItems().map((vRow) => {
                const item = h.filteredItems[vRow.index];
                const isSelected = h.selected.has(item.item_id);
                const pv = h.previewMap[item.item_id];
                const proposedTitle = pv && pv.title_after && pv.title_after !== item.title ? pv.title_after : null;
                const specCount = pv ? Object.keys(pv.specifics_to_add || {}).length : 0;
                const computingPreview = item.has_fix_available && !pv;

                return (
                  <div
                    key={item.item_id}
                    data-index={vRow.index}
                    ref={virtualizer.measureElement}
                    className={`grid items-center border-b border-l-2 border-border/40 transition-colors ${scoreTierBorder(
                      item.health_score
                    )} ${isSelected ? "bg-accent/8" : "hover:bg-elevated/40"}`}
                    style={{
                      gridTemplateColumns: gridCols,
                      position: "absolute",
                      top: 0,
                      left: 0,
                      width: "100%",
                      transform: `translateY(${vRow.start}px)`,
                    }}
                  >
                    {/* Checkbox */}
                    <div className="flex items-center justify-center">
                      {item.has_fix_available ? (
                        <input
                          type="checkbox"
                          checked={isSelected}
                          onChange={() => h.toggleSelect(item.item_id)}
                          className="accent-accent"
                        />
                      ) : (
                        <span className="w-3.5" />
                      )}
                    </div>

                    {/* Image */}
                    <div className="py-1">
                      {item.image_url && (
                        <ZoomThumb
                          src={item.image_url}
                          alt={item.title || ""}
                          sizeClass={compact ? "h-10 w-10" : "h-12 w-12"}
                        />
                      )}
                    </div>

                    {/* Card info */}
                    <div className="min-w-0 px-3 py-1">
                      <p className="truncate text-xs text-content-secondary" title={item.title}>
                        {item.card_name || item.title}
                      </p>
                      {item.set_name && <p className="truncate text-[10px] text-content-faint">{item.set_name}</p>}
                      {!item.card_id && <p className="text-[10px] text-orange-500">Unmatched</p>}
                      {proposedTitle ? (
                        <p
                          className="mt-0.5 flex items-center gap-1 truncate text-[10px] text-emerald-500"
                          title={proposedTitle}
                        >
                          <ArrowRight size={9} className="shrink-0" />
                          {proposedTitle}
                        </p>
                      ) : pv && specCount > 0 ? (
                        <p className="mt-0.5 text-[10px] text-emerald-500/80">
                          +{specCount} item specific{specCount > 1 ? "s" : ""}
                        </p>
                      ) : computingPreview ? (
                        <p className="mt-0.5 text-[10px] text-content-faint/60">computing preview…</p>
                      ) : null}
                      {compact && (
                        <p className="mt-0.5 font-mono text-[10px] tabular-nums text-content-faint">
                          {item.price != null ? `$${item.price.toFixed(2)}` : "—"}
                          {item.issues.length > 0 &&
                            ` · ${item.issues.length} issue${item.issues.length > 1 ? "s" : ""}`}
                        </p>
                      )}
                    </div>

                    {/* Health score */}
                    <div className="flex items-center justify-center">
                      <ScoreBadge score={item.health_score} />
                    </div>

                    {/* Issues */}
                    {!compact && (
                      <div className="flex flex-wrap gap-1 px-3">
                        {item.issues.slice(0, 2).map((issue, i) => (
                          <span
                            key={i}
                            className={`inline-block rounded px-1.5 py-0.5 text-[9px] font-medium ${
                              issue.severity === "high"
                                ? "bg-red-500/10 text-red-500"
                                : issue.severity === "medium"
                                  ? "bg-yellow-500/10 text-yellow-600 dark:text-yellow-400"
                                  : "bg-blue-500/10 text-blue-500"
                            }`}
                            title={issue.detail}
                          >
                            {issueLabel(issue.type)}
                          </span>
                        ))}
                        {item.issues.length > 2 && (
                          <span className="text-[9px] text-content-faint">+{item.issues.length - 2}</span>
                        )}
                      </div>
                    )}

                    {/* Age + Price */}
                    {!compact && (
                      <>
                        <div className="flex items-center justify-center">
                          <AgeBadge days={item.age_days} />
                        </div>
                        <div className="px-3 text-right font-mono text-xs tabular-nums text-content-secondary">
                          {item.price != null ? `$${item.price.toFixed(2)}` : "—"}
                        </div>
                      </>
                    )}

                    {/* External link */}
                    <div className="flex items-center justify-center">
                      <a
                        href={`https://www.ebay.com/itm/${item.item_id}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex rounded p-1 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
                      >
                        <ExternalLink size={12} />
                      </a>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Footer */}
          <div className="border-t border-border px-4 py-2">
            <p className="text-xs text-content-faint">
              {h.filteredItems.length.toLocaleString()} listing{h.filteredItems.length !== 1 ? "s" : ""}
              {h.selected.size > 0 && ` · ${h.selected.size} selected`}
            </p>
          </div>
        </div>
      )}

      {/* Preview modal */}
      {h.previews && (
        <HealthFixPreviewModal
          previews={h.previews}
          applying={h.applying}
          onApply={h.handleApplyFixes}
          onCancel={h.dismissPreviews}
        />
      )}

      {h.pendingRelist && (
        <RefreshConfirmModal items={h.pendingRelist} onConfirm={h.confirmRelist} onCancel={h.cancelRelist} />
      )}

      <Toast toast={h.toast} />
    </>
  );
}
