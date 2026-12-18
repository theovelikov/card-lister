import { ZoomThumb } from "@/components/review/ZoomThumb";
import { useEditListing } from "@/hooks/useEditListing";
import { useRevalidateOnFocus } from "@/hooks/useRevalidateOnFocus";
import { useToast } from "@/hooks/useToast";
import { applyAspectFixes, getCachedAspectAudit, runAspectAudit } from "@/lib/api";
import { batchOp } from "@/lib/batchOp";
import { isAuditFresh } from "@/lib/freshness";
import type { AspectMismatch } from "@/types";
import {
  AlertTriangle,
  ArrowLeftRight,
  Check,
  CheckCircle2,
  ExternalLink,
  Loader2,
  Pencil,
  Scan,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { EditListingModal } from "./EditListingModal";
import { RefreshButton } from "./RefreshButton";
import { Toast } from "./Toast";

type MismatchFilter = "all" | "name" | "number" | "set" | "finish" | "condition" | "language" | "has_suggestion";

const FILTER_CHIPS: { key: MismatchFilter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "name", label: "Wrong Name" },
  { key: "number", label: "Wrong Number" },
  { key: "set", label: "Wrong Set" },
  { key: "finish", label: "Wrong Finish" },
  { key: "condition", label: "Wrong Condition" },
  { key: "language", label: "Wrong Language" },
  { key: "has_suggestion", label: "Has Fix" },
];

const DIFF_KEYS = ["Card Name", "Card Number", "Set", "Finish", "Card Condition", "Language"] as const;

const BADGE_STYLES: Record<string, { bg: string; label: string }> = {
  both: { bg: "bg-red-500/10 text-red-500", label: "Name + Number" },
  name: { bg: "bg-orange-500/10 text-orange-500", label: "Wrong Name" },
  number: { bg: "bg-yellow-500/10 text-yellow-600 dark:text-yellow-400", label: "Wrong Number" },
  set: { bg: "bg-rose-500/10 text-rose-500", label: "Wrong Set" },
  finish: { bg: "bg-sky-500/10 text-sky-500", label: "Wrong Finish" },
  condition: { bg: "bg-purple-500/10 text-purple-500", label: "Wrong Condition" },
  language: { bg: "bg-teal-500/10 text-teal-500", label: "Wrong Language" },
};

const DB_VERDICT_BADGES: Record<string, { bg: string; label: string; title: string }> = {
  title: {
    bg: "bg-emerald-500/10 text-emerald-500",
    label: "Inventory: title is right",
    title: "Your inventory records match the title — the aspects are the wrong side",
  },
  aspects: {
    bg: "bg-amber-500/10 text-amber-600 dark:text-amber-400",
    label: "Inventory: aspects are right",
    title: "Your inventory records match the aspects — the title is the wrong side",
  },
};

function AspectDiff({ label, current, suggested }: { label: string; current: string; suggested: string | undefined }) {
  const changed = suggested != null && suggested !== current;
  return (
    <div className="flex items-baseline gap-2 text-xs">
      <span className="w-20 shrink-0 text-content-faint">{label}</span>
      <span className={changed ? "text-red-400 line-through" : "text-content-secondary"}>{current || "—"}</span>
      {changed && <span className="text-green-500">{suggested}</span>}
    </div>
  );
}

export function AspectAuditView({
  visible,
  onCountChange,
}: {
  visible?: boolean;
  onCountChange?: (count: number) => void;
}) {
  const [items, setItems] = useState<AspectMismatch[]>([]);
  const [scanned, setScanned] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [scannedAt, setScannedAt] = useState<number | null>(null);

  const [accepted, setAccepted] = useState<Set<string>>(new Set());
  const [skipped, setSkipped] = useState<Set<string>>(new Set());
  const [inverted, setInverted] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState<MismatchFilter>("all");

  const [applying, setApplying] = useState(false);
  const [applyProgress, setApplyProgress] = useState<string | null>(null);

  const { toast, showToast } = useToast();

  // When the inventory DB says the aspects side is right, the title is the
  // thing to fix. Also invert when it is the only catalog-backed correction;
  // otherwise inverse-only rows misleadingly render as having no fix.
  const autoInvertIds = (list: AspectMismatch[]) =>
    new Set(
      list
        .filter(
          (i) =>
            i.inverted_title != null &&
            (i.db_verdict === "aspects" || (i.suggested_aspects == null && i.suggested_title == null))
        )
        .map((i) => i.item_id)
    );

  const { startEditing, modalProps } = useEditListing({
    showToast,
    onSaved: (itemId, updates) => {
      if (updates.title) {
        setItems((prev) =>
          prev.map((it) => (it.item_id === itemId ? { ...it, title: updates.title ?? it.title } : it))
        );
      }
    },
    onEnded: (itemId) => {
      setItems((prev) => prev.filter((it) => it.item_id !== itemId));
    },
  });

  const startEditingItem = (item: AspectMismatch) => {
    const condMatch = item.title?.match(/\((NM|LP|MP|HP|DMG)\)/i);
    startEditing({
      itemId: item.item_id,
      title: item.title || "",
      condition: condMatch ? condMatch[1].toUpperCase() : "",
      imageUrls: item.image_urls ?? (item.image_url ? [item.image_url] : []),
    });
  };

  // Refs so the [visible] effect reads the latest scan fn / in-progress flags
  // without re-running on every dep change.
  const scanningRef = useRef(false);
  scanningRef.current = scanning;
  const applyingRef = useRef(false);
  applyingRef.current = applying;
  const autoInFlight = useRef(false);
  const handleScanRef = useRef<((opts?: { silent?: boolean }) => Promise<void>) | null>(null);
  const scannedAtRef = useRef<number | null>(null);
  scannedAtRef.current = scannedAt;

  // Re-scan when the user returns to the browser tab, if the result went stale
  // while they were away (same cheap, silent path as on entry).
  useRevalidateOnFocus(() => {
    if (scanningRef.current || applyingRef.current || autoInFlight.current) return;
    if (isAuditFresh(scannedAtRef.current)) return;
    autoInFlight.current = true;
    Promise.resolve(handleScanRef.current?.({ silent: true })).finally(() => {
      autoInFlight.current = false;
    });
  }, !!visible);

  useEffect(() => {
    if (!visible) return;
    let cancelled = false;
    getCachedAspectAudit().then((cached) => {
      if (cancelled) return;
      let fresh = false;
      if (cached && cached.items.length > 0) {
        setItems(cached.items);
        setInverted(autoInvertIds(cached.items));
        setScannedAt(cached.scanned_at);
        setScanned(true);
        onCountChange?.(cached.items.length);
        fresh = isAuditFresh(cached.scanned_at);
      }
      if (!fresh && !scanningRef.current && !applyingRef.current && !autoInFlight.current) {
        autoInFlight.current = true;
        Promise.resolve(handleScanRef.current?.({ silent: true })).finally(() => {
          autoInFlight.current = false;
        });
      }
    });
    return () => {
      cancelled = true;
    };
  }, [visible, onCountChange]);

  const stats = useMemo(() => {
    let name = 0;
    let number = 0;
    let set = 0;
    let finish = 0;
    let condition = 0;
    let language = 0;
    let hasSuggestion = 0;
    for (const it of items) {
      if (skipped.has(it.item_id)) continue;
      if (it.mismatch_type === "name" || it.mismatch_type === "both") name++;
      if (it.mismatch_type === "number" || it.mismatch_type === "both") number++;
      if (it.mismatch_type === "set") set++;
      if (it.mismatch_type === "finish") finish++;
      if (it.mismatch_type === "condition") condition++;
      if (it.mismatch_type === "language") language++;
      if (inverted.has(it.item_id)) {
        if (it.inverted_title) hasSuggestion++;
      } else {
        if (it.suggested_aspects || it.suggested_title) hasSuggestion++;
      }
    }
    return { total: items.length - skipped.size, name, number, set, finish, condition, language, hasSuggestion };
  }, [items, skipped, inverted]);

  const filteredItems = useMemo(() => {
    const base = items.filter((i) => !skipped.has(i.item_id));
    switch (filter) {
      case "name":
        return base.filter((i) => i.mismatch_type === "name" || i.mismatch_type === "both");
      case "number":
        return base.filter((i) => i.mismatch_type === "number" || i.mismatch_type === "both");
      case "set":
        return base.filter((i) => i.mismatch_type === "set");
      case "finish":
        return base.filter((i) => i.mismatch_type === "finish");
      case "condition":
        return base.filter((i) => i.mismatch_type === "condition");
      case "language":
        return base.filter((i) => i.mismatch_type === "language");
      case "has_suggestion":
        return base.filter((i) =>
          inverted.has(i.item_id) ? i.inverted_title != null : i.suggested_aspects != null || i.suggested_title != null
        );
      default:
        return base;
    }
  }, [items, filter, skipped, inverted]);

  const filteredSuggestionCount = filteredItems.filter((i) => {
    if (inverted.has(i.item_id)) return i.inverted_title != null;
    return i.suggested_aspects != null || i.suggested_title != null;
  }).length;

  const handleScan = useCallback(
    async (opts?: { silent?: boolean }) => {
      setScanning(true);
      setAccepted(new Set());
      setSkipped(new Set());
      setInverted(new Set());
      try {
        const result = await runAspectAudit();
        setItems(result.items);
        setInverted(autoInvertIds(result.items));
        setScannedAt(result.scanned_at);
        setScanned(true);
        onCountChange?.(result.items.length);
        if (!opts?.silent) {
          if (result.total_mismatched > 0) {
            showToast(
              `Found ${result.total_mismatched} aspect mismatch${result.total_mismatched > 1 ? "es" : ""}`,
              "success"
            );
          } else {
            showToast("No aspect mismatches found", "success");
          }
        }
      } catch {
        showToast("Failed to run aspect audit", "error");
      } finally {
        setScanning(false);
      }
    },
    [showToast, onCountChange]
  );
  handleScanRef.current = handleScan;

  const toggleAccept = (itemId: string) => {
    setAccepted((prev) => {
      const next = new Set(prev);
      if (next.has(itemId)) next.delete(itemId);
      else next.add(itemId);
      return next;
    });
  };

  const toggleInvert = (itemId: string) => {
    setInverted((prev) => {
      const next = new Set(prev);
      if (next.has(itemId)) next.delete(itemId);
      else next.add(itemId);
      return next;
    });
    setAccepted((prev) => {
      const next = new Set(prev);
      next.delete(itemId);
      return next;
    });
  };

  const acceptAllSuggestions = () => {
    const ids = filteredItems
      .filter((i) => {
        if (skipped.has(i.item_id)) return false;
        if (inverted.has(i.item_id)) return i.inverted_title != null;
        return i.suggested_aspects != null || i.suggested_title != null;
      })
      .map((i) => i.item_id);
    setAccepted(new Set(ids));
  };

  const handleSkip = (itemId: string) => {
    setSkipped((prev) => new Set([...prev, itemId]));
    setAccepted((prev) => {
      const next = new Set(prev);
      next.delete(itemId);
      return next;
    });
  };

  const handleApply = useCallback(async () => {
    const fixes = items
      .filter((i) => {
        if (!accepted.has(i.item_id)) return false;
        if (inverted.has(i.item_id)) return i.inverted_title != null;
        return i.suggested_aspects != null || i.suggested_title != null;
      })
      .map((i) => {
        if (inverted.has(i.item_id)) {
          return { item_id: i.item_id, title: i.inverted_title as string };
        }
        return {
          item_id: i.item_id,
          specifics: i.suggested_aspects ?? {},
          ...(i.suggested_title ? { title: i.suggested_title } : {}),
        };
      });

    if (fixes.length === 0) return;

    setApplying(true);
    let totalApplied = 0;
    let totalErrors = 0;

    await batchOp(fixes, applyAspectFixes, {
      onProgress: (done, total) => setApplyProgress(`Applying fixes... ${done} / ${total}`),
      onBatchDone: (result, chunk) => {
        totalApplied += result.applied;
        totalErrors += result.errors;
        const appliedIds = new Set((result.results ?? []).filter((r) => r.status === "applied").map((r) => r.item_id));
        setItems((prev) => prev.filter((it) => !appliedIds.has(it.item_id)));
        setAccepted((prev) => {
          const next = new Set(prev);
          appliedIds.forEach((id) => next.delete(id));
          return next;
        });
      },
    });

    if (totalApplied > 0) {
      showToast(`Fixed ${totalApplied} listing${totalApplied > 1 ? "s" : ""}`, "success");
      onCountChange?.(items.length - totalApplied);
    }
    if (totalErrors > 0) {
      showToast(`${totalErrors} fix${totalErrors > 1 ? "es" : ""} failed`, "error");
    }
    setApplying(false);
    setApplyProgress(null);
  }, [items, accepted, inverted, showToast, onCountChange]);

  const filterCount = (key: MismatchFilter): number => {
    switch (key) {
      case "all":
        return stats.total;
      case "name":
        return stats.name;
      case "number":
        return stats.number;
      case "set":
        return stats.set;
      case "finish":
        return stats.finish;
      case "condition":
        return stats.condition;
      case "language":
        return stats.language;
      case "has_suggestion":
        return stats.hasSuggestion;
    }
  };

  return (
    <>
      {/* Header */}
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="text-sm text-content-muted">
            Find listings where the title doesn't match the item specifics. Review each card's photo to verify.
            {scannedAt != null && (
              <span className="text-content-faint">
                {" "}
                &middot; Last scanned {new Date(scannedAt * 1000).toLocaleString()}
              </span>
            )}
          </p>
        </div>
        <RefreshButton onClick={() => handleScan()} loading={scanning} disabled={scanning || applying} />
      </div>

      {/* Filter chips + actions */}
      {scanned && items.length > 0 && (
        <div className="mt-4 flex items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {FILTER_CHIPS.map((chip) => {
              const count = filterCount(chip.key);
              return (
                <button
                  key={chip.key}
                  onClick={() => setFilter(chip.key)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                    filter === chip.key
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
            {filteredSuggestionCount > 0 && accepted.size === 0 && (
              <button
                onClick={acceptAllSuggestions}
                className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated"
              >
                <Check size={12} />
                Accept All ({filteredSuggestionCount})
              </button>
            )}
            {accepted.size > 0 && (
              <button
                onClick={handleApply}
                disabled={applying}
                className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-accent-hover disabled:opacity-60"
              >
                {applying ? <Loader2 size={12} className="animate-spin" /> : <Check size={12} />}
                Apply {accepted.size} Fix{accepted.size > 1 ? "es" : ""}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Progress */}
      {applyProgress && (
        <div className="mt-3 flex items-center gap-2 rounded-lg border border-accent/20 bg-accent/5 px-4 py-2.5 text-sm text-accent">
          <Loader2 size={14} className="animate-spin" />
          {applyProgress}
        </div>
      )}

      {/* Content */}
      {scanning && !scanned ? (
        <div className="flex flex-col items-center justify-center py-20 text-center">
          <Loader2 size={24} className="animate-spin text-content-muted" />
          <p className="mt-3 text-sm text-content-muted">Scanning listings…</p>
        </div>
      ) : !scanned ? (
        <div className="mx-auto max-w-lg py-20 text-center">
          <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-accent/10">
            <Scan size={28} className="text-accent" />
          </div>
          <h2 className="text-xl font-bold text-content-primary">Aspect Audit</h2>
          <p className="mx-auto mt-2 max-w-sm text-sm text-content-muted">
            Scan your eBay listings to find items where the title doesn't match the item specifics. Review each card's
            photo to decide what's correct.
          </p>
          <RefreshButton onClick={() => handleScan()} loading={scanning} size="lg" className="mt-6" />
        </div>
      ) : filteredItems.length === 0 ? (
        <div className="mx-auto max-w-lg py-16 text-center">
          <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-emerald-500/10">
            <CheckCircle2 size={28} className="text-emerald-500" />
          </div>
          <h2 className="text-xl font-bold text-content-primary">
            {filter === "all" ? "No mismatches found" : "No listings match this filter"}
          </h2>
          <p className="mt-2 text-sm text-content-muted">
            {filter === "all"
              ? "All listing aspects match their titles."
              : "Try a different filter or run a new audit."}
          </p>
        </div>
      ) : (
        <div className="mt-4 space-y-3">
          {filteredItems.map((item) => {
            const isAccepted = accepted.has(item.item_id);
            const isInverted = inverted.has(item.item_id);
            const hasSuggestion = isInverted
              ? item.inverted_title != null
              : item.suggested_aspects != null || item.suggested_title != null;

            return (
              <div
                key={item.item_id}
                className={`rounded-xl border transition-colors ${
                  isAccepted && isInverted
                    ? "border-amber-500/30 bg-amber-500/5"
                    : isAccepted
                      ? "border-accent/30 bg-accent/5"
                      : "border-border bg-surface"
                }`}
              >
                <div className="flex gap-4 p-4">
                  {/* Card image */}
                  <div className="shrink-0">
                    {item.image_url ? (
                      <ZoomThumb src={item.image_url} alt={item.title || ""} sizeClass="h-[120px] w-[86px]" />
                    ) : (
                      <div className="flex h-[120px] w-[86px] items-center justify-center rounded-lg bg-elevated text-xs text-content-faint">
                        No image
                      </div>
                    )}
                  </div>

                  {/* Info */}
                  <div className="min-w-0 flex-1">
                    {/* Title */}
                    <p className="truncate text-sm text-content-primary" title={item.title}>
                      {item.title}
                    </p>

                    {/* Mismatch badge */}
                    <div className="mt-1.5 flex items-center gap-2">
                      <span
                        className={`inline-block rounded px-1.5 py-0.5 text-[10px] font-medium ${
                          BADGE_STYLES[item.mismatch_type]?.bg ?? ""
                        }`}
                      >
                        {BADGE_STYLES[item.mismatch_type]?.label ?? item.mismatch_type}
                      </span>
                      {item.db_verdict && DB_VERDICT_BADGES[item.db_verdict] && (
                        <span
                          className={`inline-block rounded px-1.5 py-0.5 text-[10px] font-medium ${
                            DB_VERDICT_BADGES[item.db_verdict].bg
                          }`}
                          title={DB_VERDICT_BADGES[item.db_verdict].title}
                        >
                          {DB_VERDICT_BADGES[item.db_verdict].label}
                        </span>
                      )}
                      {!hasSuggestion && (
                        <span className="inline-flex items-center gap-1 text-[10px] text-content-faint">
                          <AlertTriangle size={10} />
                          No auto-fix available
                        </span>
                      )}
                    </div>

                    {/* Aspect comparison */}
                    <div className="mt-3 space-y-1">
                      {DIFF_KEYS.map((key) => (
                        <AspectDiff
                          key={key}
                          label={key}
                          current={item.current_aspects[key] || ""}
                          suggested={isInverted ? undefined : item.suggested_aspects?.[key]}
                        />
                      ))}
                      {!isInverted && item.suggested_title && (
                        <AspectDiff label="Title" current={item.title} suggested={item.suggested_title} />
                      )}
                      {isInverted && (
                        <AspectDiff label="Title" current={item.title} suggested={item.inverted_title ?? undefined} />
                      )}
                    </div>
                  </div>

                  {/* Actions */}
                  <div className="flex shrink-0 flex-col items-end gap-2">
                    <a
                      href={`https://www.ebay.com/itm/${item.item_id}`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex rounded p-1.5 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
                      title="View on eBay"
                    >
                      <ExternalLink size={14} />
                    </a>
                    <button
                      onClick={() => startEditingItem(item)}
                      className="inline-flex rounded p-1.5 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
                      title="Edit listing"
                    >
                      <Pencil size={14} />
                    </button>

                    <div className="flex-1" />

                    {item.inverted_title != null && (
                      <button
                        onClick={() => toggleInvert(item.item_id)}
                        className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                          isInverted
                            ? "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                            : "border border-border text-content-faint hover:bg-elevated hover:text-content-secondary"
                        }`}
                        title="Fix title to match aspects instead"
                      >
                        <ArrowLeftRight size={12} />
                        {isInverted ? "Inverted" : "Invert"}
                      </button>
                    )}
                    {hasSuggestion && (
                      <button
                        onClick={() => toggleAccept(item.item_id)}
                        className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                          isAccepted
                            ? isInverted
                              ? "bg-amber-500 text-white"
                              : "bg-accent text-white"
                            : "border border-border text-content-secondary hover:bg-elevated"
                        }`}
                      >
                        <Check size={12} />
                        {isAccepted ? "Accepted" : "Accept"}
                      </button>
                    )}
                    <button
                      onClick={() => handleSkip(item.item_id)}
                      className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-content-faint transition-colors hover:bg-elevated hover:text-content-secondary"
                    >
                      <X size={12} />
                      Skip
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {modalProps && <EditListingModal {...modalProps} />}

      <Toast toast={toast} />
    </>
  );
}
