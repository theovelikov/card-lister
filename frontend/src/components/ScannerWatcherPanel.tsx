import ExcludedSetsManager from "@/components/ExcludedSetsManager";
import Toggle from "@/components/ui/Toggle";
import ModelTrainingPanel from "@/components/watcher/ModelTrainingPanel";
import SlotConfig from "@/components/watcher/SlotConfig";
import { defaultSlot, slotFromStatus, type SlotState } from "@/components/watcher/watcherTypes";
import {
  configureWatcher,
  fetchSets,
  getEstimatorSettings,
  getWatcherStatus,
  retryWatcherErrors,
  saveEstimatorSettings,
  type CardSet,
  type EstimatorSettings,
} from "@/lib/api";
import type { WatcherStatusResponse } from "@/types";
import { AlertTriangle, Loader2, RefreshCw, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

const NUM_SLOTS = 2;

export default function ScannerWatcherPanel() {
  const [slots, setSlots] = useState<SlotState[]>(() => Array.from({ length: NUM_SLOTS }, defaultSlot));
  const [selectedSlot, setSelectedSlot] = useState(0);
  const [statusResp, setStatusResp] = useState<WatcherStatusResponse | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [allSets, setAllSets] = useState<CardSet[]>([]);
  const [retrying, setRetrying] = useState(false);
  const [estimators, setEstimators] = useState<EstimatorSettings | null>(null);

  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const savingRef = useRef(false);
  const loadGenRef = useRef(0);
  const lastSavedGenRef = useRef(0);

  const slotsRef = useRef(slots);
  slotsRef.current = slots;
  const selectedSlotRef = useRef(selectedSlot);
  selectedSlotRef.current = selectedSlot;

  useEffect(() => {
    loadStatus();
    fetchSets()
      .then(setAllSets)
      .catch(() => {});
    getEstimatorSettings()
      .then(setEstimators)
      .catch(() => {});
  }, []);

  const updateEstimators = async (patch: Partial<EstimatorSettings>) => {
    if (!estimators) return;
    const next = { ...estimators, ...patch };
    setEstimators(next);
    try {
      await saveEstimatorSettings(next);
    } catch (e: unknown) {
      setEstimators(estimators); // roll back on failure
      setError(e instanceof Error ? e.message : "Failed to save estimator settings");
    }
  };

  const loadStatus = async () => {
    try {
      const resp = await getWatcherStatus();
      setStatusResp(resp);
      setSlots((prev) =>
        prev.map((s, i) => {
          const ws = resp.watchers[i];
          if (!ws) return s;
          return {
            ...slotFromStatus(ws),
            validation: s.validation,
            validating: s.validating,
            showBrowser: s.showBrowser,
          };
        })
      );
      loadGenRef.current += 1;
      lastSavedGenRef.current = loadGenRef.current;
    } catch {
      setError("Failed to load watcher status");
    }
  };

  const pendingSaveRef = useRef(false);

  const saveConfig = useCallback(async () => {
    if (loadGenRef.current === 0) return;
    if (savingRef.current) {
      pendingSaveRef.current = true;
      return;
    }
    savingRef.current = true;
    setSaving(true);
    setError(null);
    try {
      const slot = selectedSlotRef.current;
      const cur = slotsRef.current[slot];
      await configureWatcher(slot, {
        enabled: cur.enabled,
        directory: cur.directory,
        mode: cur.mode,
        language: cur.language,
        game: cur.game,
        debounce_seconds: cur.debounce,
        move_processed: cur.moveProcessed,
        image_extensions: cur.extensions,
      });
      const resp = await getWatcherStatus();
      setStatusResp(resp);
      const ws = resp.watchers[slot];
      if (ws) {
        setSlots((prev) =>
          prev.map((s, i) =>
            i === slot
              ? {
                  ...slotFromStatus(ws),
                  validation: s.validation,
                  validating: s.validating,
                  showBrowser: s.showBrowser,
                }
              : s
          )
        );
      }
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "Save failed";
      setError(msg);
    } finally {
      setSaving(false);
      savingRef.current = false;
      if (pendingSaveRef.current) {
        pendingSaveRef.current = false;
        saveConfig();
      }
    }
  }, []);

  const debouncedSave = useCallback(() => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(saveConfig, 600);
  }, [saveConfig]);

  const cur = slots[selectedSlot];

  const updateSlot = useCallback(
    (patch: Partial<SlotState>) => {
      setSlots((prev) => prev.map((s, i) => (i === selectedSlot ? { ...s, ...patch } : s)));
    },
    [selectedSlot]
  );

  const settingsDeps = `${cur.enabled}|${cur.directory}|${cur.mode}|${cur.language}|${cur.debounce}|${cur.moveProcessed}|${cur.extensions}|${selectedSlot}`;
  useEffect(() => {
    if (loadGenRef.current === 0) return;
    if (lastSavedGenRef.current === loadGenRef.current) {
      lastSavedGenRef.current = -1;
      return;
    }
    debouncedSave();
    return () => {
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    };
  }, [settingsDeps, debouncedSave]);

  const errorSummary = statusResp?.error_summary ?? [];
  const totalErrors = errorSummary.reduce((sum, e) => sum + e.error_count, 0);

  const handleRetry = async (subfolder?: string) => {
    setRetrying(true);
    try {
      await retryWatcherErrors(subfolder);
      const resp = await getWatcherStatus();
      setStatusResp(resp);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Retry failed");
    } finally {
      setRetrying(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Slot tabs */}
      <div className="flex gap-1 rounded-lg border border-border bg-inset p-1">
        {slots.map((s, i) => {
          const isActive = i === selectedSlot;
          const dotColor = s.running
            ? "bg-green-400 shadow-[0_0_6px_rgba(74,222,128,0.5)]"
            : s.enabled
              ? "bg-yellow-400"
              : "bg-content-muted/30";
          return (
            <button
              key={i}
              onClick={() => setSelectedSlot(i)}
              className={`flex flex-1 items-center justify-center gap-2 rounded-md px-3 py-2 text-sm font-medium transition-colors ${
                isActive
                  ? "bg-surface text-content-primary shadow-sm"
                  : "text-content-muted hover:text-content-secondary"
              }`}
            >
              <span className={`h-2 w-2 rounded-full ${dotColor}`} />
              Directory {i + 1}
            </button>
          );
        })}
      </div>

      <SlotConfig slot={cur} onUpdate={updateSlot} />

      {/* Enabled toggle */}
      <div className="flex items-center justify-between rounded-lg border border-border bg-inset p-4">
        <div>
          <p className="text-sm font-medium text-content-primary">Watcher Enabled</p>
          <p className="mt-0.5 text-xs text-content-muted">Start monitoring this directory for new scans.</p>
        </div>
        <Toggle
          checked={cur.enabled}
          disabled={!cur.directory.trim()}
          onChange={async (v) => {
            updateSlot({ enabled: v });
            if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
            try {
              const s = slotsRef.current[selectedSlot];
              await configureWatcher(selectedSlot, {
                enabled: v,
                directory: s.directory,
                mode: s.mode,
                language: s.language,
                game: s.game,
                debounce_seconds: s.debounce,
                move_processed: s.moveProcessed,
                image_extensions: s.extensions,
              });
              const resp = await getWatcherStatus();
              setStatusResp(resp);
              const ws = resp.watchers[selectedSlot];
              if (ws) {
                setSlots((prev) =>
                  prev.map((sl, i) =>
                    i === selectedSlot
                      ? {
                          ...slotFromStatus(ws),
                          validation: sl.validation,
                          validating: sl.validating,
                          showBrowser: sl.showBrowser,
                        }
                      : sl
                  )
                );
              }
            } catch (e: unknown) {
              setError(e instanceof Error ? e.message : "Save failed");
            }
          }}
        />
      </div>

      {/* Per-slot status bar */}
      <div className="flex items-center justify-between rounded-lg border border-border bg-inset p-4">
        <div className="flex items-center gap-2">
          <div
            className={`h-2.5 w-2.5 rounded-full ${
              cur.running
                ? "bg-green-400 shadow-[0_0_6px_rgba(74,222,128,0.5)]"
                : cur.enabled
                  ? "bg-yellow-400"
                  : "bg-content-muted/30"
            }`}
          />
          <span className="text-sm text-content-primary">
            {cur.running ? "Watching" : cur.enabled ? "Starting..." : cur.directory ? "Stopped" : "Not configured"}
          </span>
          {statusResp?.stats && cur.running && (
            <span className="text-xs text-content-muted">
              · {statusResp.stats.files_processed} files processed
              {statusResp.stats.errors > 0 && ` · ${statusResp.stats.errors} errors`}
              {" · "}
              {statusResp.stats.sessions_created} sessions
            </span>
          )}
        </div>
        <button
          onClick={loadStatus}
          className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-content-muted transition-colors hover:text-content-primary"
        >
          <RefreshCw size={12} />
          Refresh
        </button>
      </div>

      {/* Suggest-only scan estimators (global, read per batch by the watcher).
          Both estimators are Pokemon-only -- the condition model reads the blue
          English Pokemon back, the finish model decides among Normal / Holo /
          Reverse -- so on a Magic slot they are hidden rather than disabled: a
          greyed toggle still implies it could work. */}
      {cur.game === "mtg" ? (
        <p className="rounded-lg border border-border bg-inset p-4 text-xs text-content-muted">
          Scan suggestions are Pokémon-only. Magic foil is read from the collector line (★) and the Scryfall printing,
          and condition is graded by hand.
        </p>
      ) : (
        <>
          {estimators && (
            <div className="space-y-2 rounded-lg border border-border bg-inset p-4">
              <p className="text-sm font-medium text-content-primary">Scan Suggestions</p>
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm text-content-primary">Condition estimate</p>
                  <p className="mt-0.5 text-xs text-content-muted">
                    Suggest a condition from back-scan edge/corner wear. Never overrides your choice.
                  </p>
                </div>
                <Toggle
                  checked={estimators.condition_enabled}
                  onChange={(v) => updateEstimators({ condition_enabled: v })}
                />
              </div>
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm text-content-primary">Finish &amp; pattern estimate</p>
                  <p className="mt-0.5 text-xs text-content-muted">
                    Suggest Normal / Holo / Reverse and exotic patterns (ball, energy symbol, cosmos…) from the front
                    scan. Never overrides your choice.
                  </p>
                </div>
                <Toggle checked={estimators.finish_enabled} onChange={(v) => updateEstimators({ finish_enabled: v })} />
              </div>
            </div>
          )}

          <ModelTrainingPanel />
        </>
      )}

      {allSets.length > 0 && <ExcludedSetsManager allSets={allSets} />}

      {totalErrors > 0 && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-4">
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-start gap-2.5">
              <AlertTriangle size={16} className="mt-0.5 shrink-0 text-amber-400" />
              <div className="space-y-1">
                <p className="text-sm font-medium text-amber-300">
                  {totalErrors} scan{totalErrors !== 1 ? "s" : ""} failed
                </p>
                <div className="space-y-0.5">
                  {errorSummary.map((e) => (
                    <div key={e.subfolder} className="flex items-center gap-2 text-xs text-amber-400/80">
                      <span>
                        {e.subfolder}: {e.error_count} failed
                      </span>
                      <button
                        onClick={() => handleRetry(e.subfolder)}
                        disabled={retrying}
                        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-amber-300 transition-colors hover:bg-amber-500/10 disabled:opacity-50"
                      >
                        <RotateCcw size={10} className={retrying ? "animate-spin" : ""} />
                        Retry
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            </div>
            {errorSummary.length > 1 && (
              <button
                onClick={() => handleRetry()}
                disabled={retrying}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-300 transition-colors hover:bg-amber-500/20 disabled:opacity-50"
              >
                <RotateCcw size={12} className={retrying ? "animate-spin" : ""} />
                Retry All
              </button>
            )}
          </div>
        </div>
      )}

      {error && <p className="text-sm text-red-400">{error}</p>}
      {saving && (
        <div className="flex items-center gap-1.5 text-xs text-content-muted">
          <Loader2 size={12} className="animate-spin" />
          Saving...
        </div>
      )}
    </div>
  );
}
