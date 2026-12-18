import {
  boostAdRates,
  createMarkdownSale,
  deleteMarkdownSale,
  listMarkdownSales,
  revertAdBoosts,
  syncAdMetrics,
} from "@/lib/api";
import type { ListingDiagnosis, MarkdownPromotion } from "@/types";
import { useCallback, useEffect, useState } from "react";

/** Promoted Listings + markdown sale state/actions for the Store Insights tab. */
export function useMarketing(
  visible: boolean,
  showToast: (msg: string, type: "success" | "error") => void,
  onDataChanged: () => Promise<void>
) {
  const [markdowns, setMarkdowns] = useState<MarkdownPromotion[]>([]);
  const [syncingAds, setSyncingAds] = useState(false);
  const [boosting, setBoosting] = useState(false);
  const [reverting, setReverting] = useState(false);
  const [markdownItems, setMarkdownItems] = useState<ListingDiagnosis[] | null>(null);
  const [schedulingMarkdown, setSchedulingMarkdown] = useState(false);

  const refreshMarkdowns = useCallback(async () => {
    try {
      const { markdowns: list } = await listMarkdownSales();
      setMarkdowns(list);
    } catch {
      // No store subscription / not connected — the card just hides the list.
      setMarkdowns([]);
    }
  }, []);

  useEffect(() => {
    if (visible) void refreshMarkdowns();
  }, [visible, refreshMarkdowns]);

  const runSyncAds = useCallback(async () => {
    setSyncingAds(true);
    try {
      const res = await syncAdMetrics(30);
      showToast(`Synced ${res.rows} days of ad data`, "success");
      await onDataChanged();
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Ad sync failed", "error");
    } finally {
      setSyncingAds(false);
    }
  }, [onDataChanged, showToast]);

  const runAdBoost = useCallback(
    async (rows: ListingDiagnosis[], boostPts = 3) => {
      if (!rows.length) return;
      setBoosting(true);
      try {
        const res = await boostAdRates(
          rows.map((r) => r.item_id),
          boostPts
        );
        const errCount = Object.keys(res.errors ?? {}).length;
        showToast(
          `Boosted ad rate on ${res.boosted} listing${res.boosted === 1 ? "" : "s"}${errCount ? ` (${errCount} failed)` : ""}`,
          res.boosted > 0 ? "success" : "error"
        );
      } catch (e) {
        showToast(e instanceof Error ? e.message : "Ad boost failed", "error");
      } finally {
        setBoosting(false);
      }
    },
    [showToast]
  );

  const runRevertBoosts = useCallback(async () => {
    setReverting(true);
    try {
      const res = await revertAdBoosts();
      showToast(
        res.reverted > 0
          ? `Reverted ${res.reverted} ad-rate boost${res.reverted === 1 ? "" : "s"}`
          : "No boosts to revert",
        "success"
      );
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Revert failed", "error");
    } finally {
      setReverting(false);
    }
  }, [showToast]);

  const openMarkdownModal = useCallback((rows: ListingDiagnosis[]) => {
    if (rows.length) setMarkdownItems(rows);
  }, []);

  const confirmMarkdown = useCallback(
    async (params: { pct: number; startDate: string; endDate: string }) => {
      if (!markdownItems) return;
      setSchedulingMarkdown(true);
      try {
        const res = await createMarkdownSale({
          item_ids: markdownItems.map((r) => r.item_id),
          pct: params.pct,
          start_date: params.startDate,
          end_date: params.endDate,
        });
        showToast(`Scheduled "${res.name}" — ${res.items} listings at ${res.pct}% off`, "success");
        setMarkdownItems(null);
        await refreshMarkdowns();
      } catch (e) {
        showToast(e instanceof Error ? e.message : "Markdown scheduling failed", "error");
      } finally {
        setSchedulingMarkdown(false);
      }
    },
    [markdownItems, refreshMarkdowns, showToast]
  );

  const removeMarkdown = useCallback(
    async (promotionId: string) => {
      try {
        await deleteMarkdownSale(promotionId);
        showToast("Markdown sale cancelled", "success");
        await refreshMarkdowns();
      } catch (e) {
        showToast(e instanceof Error ? e.message : "Cancel failed", "error");
      }
    },
    [refreshMarkdowns, showToast]
  );

  return {
    markdowns,
    syncingAds,
    boosting,
    reverting,
    markdownItems,
    schedulingMarkdown,
    runSyncAds,
    runAdBoost,
    runRevertBoosts,
    openMarkdownModal,
    confirmMarkdown,
    dismissMarkdownModal: () => setMarkdownItems(null),
    removeMarkdown,
  };
}
