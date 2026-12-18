import { applyHealthFixes, getHealthFixPreviews } from "@/lib/api";
import { batchOp } from "@/lib/batchOp";
import type { HealthFixPreview } from "@/types";
import { useCallback, useState } from "react";

type ToastFn = (message: string, type: "success" | "error") => void;

interface UseOptimizeFlowOpts {
  showToast: ToastFn;
  // The host owns the busy/progress state (it's shared with other bulk actions
  // like drop-price / send-offer), so we write through its setters rather than
  // forking a second "applying" indicator.
  setApplying: (v: boolean) => void;
  setApplyProgress: (v: string | null) => void;
  // Called once with the ids whose fixes eBay accepted, so the host can drop them
  // from its list (Performance) or remove them from items + clear selection (Health).
  onApplied?: (succeeded: Set<string>) => void;
}

/**
 * Shared "optimize titles/specifics" preview→apply flow used by both the Listing
 * Health and Performance tabs. Backed by the same `/listing-health/preview` +
 * `/listing-health/apply` endpoints; this hook is the single home for the
 * preview-fetch + batched-apply state machine that used to be copy-pasted.
 */
export function useOptimizeFlow({ showToast, setApplying, setApplyProgress, onApplied }: UseOptimizeFlowOpts) {
  const [previews, setPreviews] = useState<HealthFixPreview[] | null>(null);
  const [loadingPreviews, setLoadingPreviews] = useState(false);

  // Open the preview modal for `ids`, reusing any already-prefetched `existing`
  // previews and fetching only the ones we don't have yet.
  const fetchPreviews = useCallback(
    async (ids: string[], existing: HealthFixPreview[] = []) => {
      if (ids.length === 0) return;
      const have = new Set(existing.map((p) => p.item_id));
      const missing = ids.filter((id) => !have.has(id));
      if (missing.length === 0) {
        setPreviews(existing);
        return;
      }
      setLoadingPreviews(true);
      setApplyProgress("Generating previews...");
      try {
        const { previews: fetched } = await getHealthFixPreviews(missing);
        setPreviews([...existing, ...fetched]);
      } catch {
        showToast("Failed to generate fix previews", "error");
      } finally {
        setLoadingPreviews(false);
        setApplyProgress(null);
      }
    },
    [showToast, setApplyProgress]
  );

  const applyFixes = useCallback(async () => {
    if (!previews) return;
    const fixes = previews
      .filter((p) => !p.error && (p.title_after || Object.keys(p.specifics_to_add).length > 0))
      .map((p) => ({
        item_id: p.item_id,
        title: p.title_after || undefined,
        specifics: Object.keys(p.specifics_to_add).length > 0 ? p.specifics_to_add : undefined,
      }));

    setPreviews(null);
    if (fixes.length === 0) {
      showToast("No applicable fixes", "error");
      return;
    }

    setApplying(true);
    let applied = 0;
    let errors = 0;
    const succeeded = new Set<string>();
    await batchOp(fixes, applyHealthFixes, {
      onProgress: (done, total) => setApplyProgress(`Applying fixes... ${done} / ${total}`),
      onBatchDone: (result) => {
        applied += result.applied;
        errors += result.errors;
        (result.results || []).filter((r) => r.status === "applied").forEach((r) => succeeded.add(r.item_id));
      },
    });

    if (applied > 0) {
      showToast(`Applied ${applied} optimization${applied > 1 ? "s" : ""}`, "success");
      onApplied?.(succeeded);
    }
    if (errors > 0) {
      showToast(`${errors} fix${errors > 1 ? "es" : ""} failed`, "error");
    }
    setApplying(false);
    setApplyProgress(null);
  }, [previews, onApplied, showToast, setApplying, setApplyProgress]);

  const dismissPreviews = useCallback(() => setPreviews(null), []);

  return { previews, setPreviews, loadingPreviews, fetchPreviews, applyFixes, dismissPreviews };
}
