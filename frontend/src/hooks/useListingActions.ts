import type { ToastType } from "@/hooks/useToast";
import { refreshListings, reindexListings } from "@/lib/api";
import { batchOp } from "@/lib/batchOp";
import type { RefreshListingResult } from "@/types";
import { useCallback, useState } from "react";

// ---------------------------------------------------------------------------
// Shared re-index / relist actions — ONE implementation for every page that
// refreshes listings (Performance/Needs-Attention, Listing Health, Listing
// Refresher), so the rules are identical everywhere:
//   • Re-index = soft (DispatchTimeMax), non-destructive → no confirmation.
//     Inventory-API-managed listings can't be soft-reindexed (eBay rejects it);
//     they're reported and must Relist instead.
//   • Relist = hard (end + relist → new item_id), destructive → always confirm
//     via RefreshConfirmModal. The backend enforces the dead-stock guard
//     (sold==0 & low views/watchers) and returns "skipped" with a reason for
//     anything that still has sales/traffic — relisting would reset its history.
// Skips/blocks surface as amber "info" (never red errors); both record a
// cooldown server-side so a just-acted listing doesn't immediately reappear.
// ---------------------------------------------------------------------------

/** Minimal row shape the actions need (id + labels for toasts/confirm modal). */
export interface ListingActionRow {
  item_id: string;
  name: string;
  set?: string;
  image_url?: string;
}

interface UseListingActionsOpts {
  /** Soft-reindex succeeded for these ids (page may drop them from its list). */
  onReindexed?: (ids: string[]) => void;
  /** A relist batch finished — full results (page updates/drops accordingly). */
  onRelisted?: (results: RefreshListingResult[]) => void;
}

/** Join up to `max` names for a toast, summarizing the overflow. */
function namesPhrase(names: string[], max = 3): string {
  if (names.length <= max) return names.join(", ");
  return `${names.slice(0, max).join(", ")} +${names.length - max} more`;
}

export function useListingActions(
  showToast: (message: string, type: ToastType) => void,
  opts: UseListingActionsOpts = {}
) {
  const { onReindexed, onRelisted } = opts;

  const [applying, setApplying] = useState(false);
  const [progress, setProgress] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [pendingRelist, setPendingRelist] = useState<ListingActionRow[] | null>(null);

  // --- Re-index (soft, no confirmation) ---------------------------------------
  const reindex = useCallback(
    async (rows: ListingActionRow[]) => {
      const ids = rows.map((r) => r.item_id);
      if (ids.length === 0) return;
      const nameOf = new Map(rows.map((r) => [r.item_id, r.name]));

      setApplying(true);
      const reindexed = new Set<string>();
      const skipped: string[] = []; // inventory-managed — can't soft-reindex
      let errors = 0;

      await batchOp(ids, reindexListings, {
        onProgress: (done, total) => setProgress(`Re-indexing... ${done} / ${total}`),
        onBatchDone: (res) => {
          res.results.forEach((r) => {
            if (r.status === "reindexed") reindexed.add(r.item_id);
            else if (r.status === "skipped") skipped.push(r.item_id);
          });
          errors += res.errors ?? 0;
        },
      });

      if (reindexed.size > 0) {
        showToast(`Re-indexed ${reindexed.size} listing${reindexed.size > 1 ? "s" : ""}`, "success");
        onReindexed?.([...reindexed]);
      }
      if (skipped.length > 0) {
        const names = namesPhrase(skipped.map((id) => nameOf.get(id) || id));
        showToast(`${names} ${skipped.length > 1 ? "are" : "is"} eBay-managed — use Relist to refresh`, "info");
      }
      if (errors > 0) showToast(`${errors} re-index${errors > 1 ? "es" : ""} failed`, "error");
      if (reindexed.size === 0 && skipped.length === 0 && errors === 0) {
        showToast("Nothing to re-index", "info");
      }

      setApplying(false);
      setProgress(null);
    },
    [showToast, onReindexed]
  );

  // --- Relist (hard, always confirmed) ----------------------------------------
  const relist = useCallback((rows: ListingActionRow[]) => {
    if (rows.length === 0) return;
    setPendingRelist(rows);
  }, []);

  const cancelRelist = useCallback(() => setPendingRelist(null), []);

  const confirmRelist = useCallback(async () => {
    const rows = pendingRelist ?? [];
    setPendingRelist(null);
    const ids = rows.map((r) => r.item_id);
    if (ids.length === 0) return;
    const nameOf = new Map(rows.map((r) => [r.item_id, r.name]));

    setApplying(true);
    setWarnings([]);
    const refreshed = new Set<string>();
    const blocked: string[] = []; // dead-stock guard kept these (has sales/traffic)
    let blockReason = "";
    let errors = 0;
    let endedNotRelisted = 0;
    const failedIds: string[] = [];

    await batchOp(ids, refreshListings, {
      onProgress: (done, total) => setProgress(`Relisting... ${done} / ${total}`),
      onBatchDone: (res) => {
        res.results.forEach((r) => {
          if (r.status === "refreshed") refreshed.add(r.item_id);
          else if (r.status === "skipped") {
            blocked.push(r.item_id);
            if (!blockReason && r.error) blockReason = r.error;
          }
        });
        errors += res.errors ?? 0;
        endedNotRelisted += res.ended_not_relisted ?? 0;
        failedIds.push(...res.results.filter((r) => r.ended_but_not_relisted).map((r) => r.item_id));
        onRelisted?.(res.results);
      },
    });

    if (refreshed.size > 0) {
      showToast(`Relisted ${refreshed.size} listing${refreshed.size > 1 ? "s" : ""}`, "success");
    }
    if (blocked.length > 0) {
      const names = namesPhrase(blocked.map((id) => nameOf.get(id) || id));
      const reason = blockReason || "has sales/traffic; relisting would reset its history";
      showToast(`Kept ${names} — ${reason}`, "info");
    }
    if (errors > 0) showToast(`${errors} listing${errors > 1 ? "s" : ""} failed to relist`, "error");
    if (endedNotRelisted > 0) {
      setWarnings([
        `${endedNotRelisted} listing(s) were ended but couldn't be relisted. ` +
          `These need manual attention: ${failedIds.join(", ")}`,
      ]);
    }

    setApplying(false);
    setProgress(null);
  }, [pendingRelist, showToast, onRelisted]);

  return {
    applying,
    progress,
    warnings,
    setWarnings,
    reindex,
    relist,
    pendingRelist,
    confirmRelist,
    cancelRelist,
  };
}
