import { useToast } from "@/hooks/useToast";
import {
  getCreditForecast,
  getCreditSettings,
  getCreditStatus,
  getPendingRelists,
  getRelistProgress,
  reconcileCredits,
  runCreditGuard,
  runCreditRelist,
  saveCreditSettings,
  syncCredits,
} from "@/lib/api";
import type {
  CreditForecastCycle,
  CreditGuardRun,
  CreditRelistProgress,
  CreditRelistRun,
  CreditSettingsData,
  CreditStatus,
  PendingRelistRow,
} from "@/types";
import { useCallback, useEffect, useRef, useState } from "react";

/** Mirrors CreditSettings in app/services/listing_credits/settings.py. */
const DEFAULT_SETTINGS: CreditSettingsData = {
  cap: 11000,
  reserve: 100,
  hard_margin: 25,
  overage_allowance: 0,
  enforcement_enabled: true,
  cycle_start_day: 1,
  refresher_credit_budget: 300,
  only_relist_at_boundary: true,
  guard_enabled: false,
  max_ends_per_run: 1000,
  max_ends_per_cycle: 2000,
  relist_enabled: false,
  relist_start_day: 2,
  relist_order: "value",
  max_relists_per_run: 150,
  max_relists_per_cycle: 2000,
};

const SAVE_DEBOUNCE_MS = 500;
const PROGRESS_POLL_MS = 2000;

export function useListingCredits(visible?: boolean) {
  const { toast, showToast } = useToast();

  const [status, setStatus] = useState<CreditStatus | null>(null);
  const [forecast, setForecast] = useState<CreditForecastCycle[]>([]);
  const [settings, setSettings] = useState<CreditSettingsData>(DEFAULT_SETTINGS);
  const [queue, setQueue] = useState<PendingRelistRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [guardRun, setGuardRun] = useState<CreditGuardRun | null>(null);
  const [relistRun, setRelistRun] = useState<CreditRelistRun | null>(null);
  const [relistProgress, setRelistProgress] = useState<CreditRelistProgress | null>(null);

  // A settings burst (dragging a number input) coalesces into one PUT; the ref
  // holds the latest values so the debounced write never sends a stale snapshot.
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [s, f, cfg, q] = await Promise.all([
        getCreditStatus(),
        getCreditForecast(4),
        getCreditSettings(),
        getPendingRelists("pending", 5000),
      ]);
      setStatus(s);
      setForecast(f.cycles);
      setSettings({ ...DEFAULT_SETTINGS, ...cfg.settings });
      setQueue(q.rows);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Could not load listing credits", "error");
    } finally {
      setLoading(false);
    }
  }, [showToast]);

  useEffect(() => {
    if (visible !== false) void load();
  }, [visible, load]);

  const updateSetting = useCallback(
    <K extends keyof CreditSettingsData>(key: K, value: CreditSettingsData[K]) => {
      setSettings((prev) => ({ ...prev, [key]: value }));
      if (saveTimer.current) clearTimeout(saveTimer.current);
      saveTimer.current = setTimeout(() => {
        void saveCreditSettings({ [key]: settingsRef.current[key] })
          .then(() => getCreditStatus().then(setStatus))
          .catch((e: unknown) => showToast(e instanceof Error ? e.message : "Could not save", "error"));
      }, SAVE_DEBOUNCE_MS);
    },
    [showToast]
  );

  const reconcile = useCallback(
    async (reportedUsed: number, note?: string) => {
      try {
        const res = await reconcileCredits(reportedUsed, note);
        setStatus(res.status_after);
        showToast(`Anchored to ${reportedUsed.toLocaleString()} used`, "success");
      } catch (e) {
        showToast(e instanceof Error ? e.message : "Could not reconcile", "error");
      }
    },
    [showToast]
  );

  const resync = useCallback(async () => {
    setRunning(true);
    try {
      const res = await syncCredits();
      setStatus(await getCreditStatus());
      showToast(`Tracked ${res.listings_tracked.toLocaleString()} listings`, "success");
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Sync failed", "error");
    } finally {
      setRunning(false);
    }
  }, [showToast]);

  const runGuard = useCallback(
    async (dryRun: boolean) => {
      setRunning(true);
      try {
        const res = await runCreditGuard(dryRun);
        setGuardRun(res);
        if (res.status === "skipped") {
          showToast(res.reason ?? "Guard skipped", "info");
        } else if (!dryRun) {
          setStatus(await getCreditStatus());
          setQueue((await getPendingRelists("pending", 5000)).rows);
          showToast(`Ended ${res.ended ?? 0} listing(s) before renewal`, "success");
        }
      } catch (e) {
        showToast(e instanceof Error ? e.message : "Guard failed", "error");
      } finally {
        setRunning(false);
      }
    },
    [showToast]
  );

  const runRelist = useCallback(
    async (dryRun: boolean, options: { ignoreBudget?: boolean } = {}) => {
      setRunning(true);
      try {
        const res = await runCreditRelist(dryRun, options);

        // A live front-load answers immediately and keeps working: it is one
        // Trading API call per listing, so it is followed by polling rather than
        // by the response.
        if ("status" in res) {
          setRelistProgress({
            active: true,
            done: 0,
            total: 0,
            relisted: 0,
            errors: 0,
            deferred: 0,
            finished_at: null,
            reason: null,
          });
          let latest = await getRelistProgress();
          while (latest.active) {
            await new Promise((resolve) => setTimeout(resolve, PROGRESS_POLL_MS));
            latest = await getRelistProgress();
            setRelistProgress(latest);
          }
          setStatus(await getCreditStatus());
          setQueue((await getPendingRelists("pending", 5000)).rows);
          showToast(`Relisted ${latest.relisted.toLocaleString()} of ${latest.total.toLocaleString()}`, "success");
          return;
        }

        setRelistRun(res);
        if (!dryRun) {
          setStatus(await getCreditStatus());
          setQueue((await getPendingRelists("pending", 5000)).rows);
          showToast(`Relisted ${res.relisted ?? 0} listing(s)`, "success");
        } else if (res.reason) {
          showToast(res.reason, "info");
        }
      } catch (e) {
        showToast(e instanceof Error ? e.message : "Relist failed", "error");
      } finally {
        setRunning(false);
      }
    },
    [showToast]
  );

  return {
    status,
    forecast,
    settings,
    queue,
    loading,
    running,
    guardRun,
    relistRun,
    relistProgress,
    toast,
    reload: load,
    updateSetting,
    reconcile,
    resync,
    runGuard,
    runRelist,
    dismissGuardRun: () => setGuardRun(null),
    dismissRelistRun: () => setRelistRun(null),
  };
}
