import { useToast } from "@/hooks/useToast";
import {
  getPriceAuditAutoSettings,
  getPriceAuditAutoStatus,
  runPriceAuditAutoNow,
  savePriceAuditAutoSettings,
} from "@/lib/api";
import type { PriceAuditAutoLastRun, PriceAuditAutoRunResult, PriceAuditAutoSettings } from "@/types";
import { useCallback, useEffect, useRef, useState } from "react";

// ---------------------------------------------------------------------------
// Defaults
// ---------------------------------------------------------------------------

const DEFAULT_SETTINGS: PriceAuditAutoSettings = {
  auto_update_enabled: false,
  update_underpriced: true,
  update_overpriced: true,
  change_unit: "$",
  min_change: null,
  max_change: null,
};

/** True when the server-side settings are still the untouched defaults. */
function isPristine(s: PriceAuditAutoSettings): boolean {
  return (
    s.auto_update_enabled === DEFAULT_SETTINGS.auto_update_enabled &&
    s.update_underpriced === DEFAULT_SETTINGS.update_underpriced &&
    s.update_overpriced === DEFAULT_SETTINGS.update_overpriced &&
    s.change_unit === DEFAULT_SETTINGS.change_unit &&
    s.min_change === DEFAULT_SETTINGS.min_change &&
    s.max_change === DEFAULT_SETTINGS.max_change
  );
}

/** Read a numeric value stored by the manual audit filter, if present. */
function readStoredChange(key: string): number | null {
  const v = localStorage.getItem(key);
  if (v == null || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/**
 * Seed the change window from the manual audit-filter localStorage keys. Used
 * only client-side as the initial values before the user has saved anything —
 * we never PUT these back on their own.
 */
function seedFromLocalStorage(base: PriceAuditAutoSettings): PriceAuditAutoSettings {
  const unit = localStorage.getItem("price-audit-change-unit");
  return {
    ...base,
    change_unit: unit === "%" ? "%" : "$",
    min_change: readStoredChange("price-audit-min-change"),
    max_change: readStoredChange("price-audit-max-change"),
  };
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

export function usePriceAuditAuto(visible?: boolean) {
  const [settings, setSettings] = useState<PriceAuditAutoSettings>(DEFAULT_SETTINGS);
  const [settingsLoaded, setSettingsLoaded] = useState(false);

  const [lastRun, setLastRun] = useState<PriceAuditAutoLastRun | null>(null);
  const [running, setRunning] = useState(false);
  const [runResult, setRunResult] = useState<PriceAuditAutoRunResult | null>(null);

  const { toast, showToast } = useToast();

  // The debounced save reads the latest committed settings from a ref, so a
  // rapid burst of edits coalesces into a single PUT of the final value.
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const saveTimerRef = useRef<ReturnType<typeof setTimeout>>(undefined);

  // ---------------------------------------------------------------------------
  // Load settings + last-run status on mount / when the tab becomes visible
  // ---------------------------------------------------------------------------

  useEffect(() => {
    if (!visible) return;
    getPriceAuditAutoSettings()
      .then((data) => {
        const merged = { ...DEFAULT_SETTINGS, ...data.settings };
        // Never-saved settings (all defaults): seed the change window from the
        // manual audit filter so the two stay in sync — client-side only.
        setSettings(isPristine(merged) ? seedFromLocalStorage(merged) : merged);
      })
      .catch(() => {})
      .finally(() => setSettingsLoaded(true));
    getPriceAuditAutoStatus()
      .then((data) => setLastRun(data.last_run))
      .catch(() => {});
  }, [visible]);

  useEffect(() => {
    return () => {
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    };
  }, []);

  // ---------------------------------------------------------------------------
  // Settings — save on change (debounced). Never fires on load: only the user's
  // updateSetting schedules a PUT.
  // ---------------------------------------------------------------------------

  const scheduleSave = useCallback(() => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      savePriceAuditAutoSettings(settingsRef.current)
        .then(() => showToast("Settings saved", "success"))
        .catch(() => showToast("Failed to save settings", "error"));
    }, 500);
  }, [showToast]);

  const updateSetting = useCallback(
    <K extends keyof PriceAuditAutoSettings>(key: K, value: PriceAuditAutoSettings[K]) => {
      setSettings((prev) => {
        const next = { ...prev, [key]: value };
        settingsRef.current = next;
        return next;
      });
      scheduleSave();
    },
    [scheduleSave]
  );

  // ---------------------------------------------------------------------------
  // Run: preview (dry-run) or apply
  // ---------------------------------------------------------------------------

  const run = useCallback(
    async (dryRun: boolean) => {
      setRunning(true);
      setRunResult(null);
      try {
        const result = await runPriceAuditAutoNow(dryRun);
        setRunResult(result);
        if (dryRun) {
          showToast(`Plan: ${result.planned} update${result.planned === 1 ? "" : "s"} ready`, "success");
        } else {
          const updated = result.updated ?? 0;
          showToast(`Updated ${updated} listing${updated === 1 ? "" : "s"}`, "success");
          const status = await getPriceAuditAutoStatus();
          setLastRun(status.last_run);
        }
      } catch (e) {
        showToast(e instanceof Error ? e.message : "Auto price update failed", "error");
      } finally {
        setRunning(false);
      }
    },
    [showToast]
  );

  const dismissResult = useCallback(() => setRunResult(null), []);

  return {
    settings,
    settingsLoaded,
    lastRun,
    running,
    runResult,
    toast,
    updateSetting,
    run,
    dismissResult,
  };
}
