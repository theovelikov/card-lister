import { Modal } from "@/components/ui/Modal";
import NumberInput from "@/components/ui/NumberInput";
import { StatTile } from "@/components/ui/StatTile";
import { usePriceAuditAuto } from "@/hooks/usePriceAuditAuto";
import { relativeTime } from "@/lib/format";
import type { PriceAuditAutoPlannedItem, PriceAuditAutoRunResult } from "@/types";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  Clock,
  Loader2,
  Play,
  Search as SearchIcon,
  Sparkles,
} from "lucide-react";
import { useState } from "react";
import { Toast } from "./Toast";

// Cap how many planned rows we render inline; the rest collapse into a "+N more".
const MAX_VISIBLE_ROWS = 8;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function money(n: number): string {
  return `$${Math.abs(n).toFixed(2)}`;
}

function signedMoney(n: number): string {
  if (n > 0) return `+${money(n)}`;
  if (n < 0) return `−${money(n)}`;
  return money(0);
}

/** Toggleable chip for a single update direction. */
function DirectionChip({ active, label, onToggle }: { active: boolean; label: string; onToggle: () => void }) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={active}
      onClick={onToggle}
      className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition-colors ${
        active
          ? "border-accent/40 bg-accent/15 text-accent"
          : "border-border bg-inset text-content-tertiary hover:text-content-primary"
      }`}
    >
      <span
        className={`flex h-3.5 w-3.5 items-center justify-center rounded-[4px] border ${
          active ? "border-accent bg-accent text-white" : "border-content-faint/50"
        }`}
      >
        {active && <Check size={10} strokeWidth={3} />}
      </span>
      {label}
    </button>
  );
}

/** A single planned reprice row: title, current → target, direction-colored delta. */
function PlannedRow({ item }: { item: PriceAuditAutoPlannedItem }) {
  const change = item.target_price - item.ebay_price;
  const isRaise = item.direction === "underpriced";
  const chipClass = isRaise
    ? "bg-green-500/15 text-green-600 dark:text-green-400"
    : "bg-red-500/15 text-red-600 dark:text-red-400";

  return (
    <div className="flex items-center gap-3 px-3 py-1.5 text-xs">
      <span className="min-w-0 flex-1 truncate text-content-secondary" title={item.title}>
        {item.title}
      </span>
      <span className="shrink-0 font-mono tabular-nums text-content-faint">
        {money(item.ebay_price)} <span className="text-content-faint/60">→</span>{" "}
        <span className="text-content-primary">{money(item.target_price)}</span>
      </span>
      <span
        className={`inline-flex shrink-0 items-center gap-0.5 rounded px-1.5 py-0.5 font-mono tabular-nums ${chipClass}`}
      >
        {isRaise ? <ArrowUp size={11} /> : <ArrowDown size={11} />}
        {signedMoney(change)}
      </span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Result breakdown
// ---------------------------------------------------------------------------

function ResultBreakdown({ result, onDismiss }: { result: PriceAuditAutoRunResult; onDismiss: () => void }) {
  const shownItems = result.items.slice(0, MAX_VISIBLE_ROWS);
  const overflow = result.items.length - shownItems.length;

  let netTone: "pos" | "neg" | "muted" = "muted";
  if (result.net_change > 0) netTone = "pos";
  else if (result.net_change < 0) netTone = "neg";

  return (
    <div className="border-t border-border bg-inset/40 px-5 py-4">
      <div className="mb-2.5 flex items-center justify-between">
        <p className="text-xs font-semibold text-content-secondary">
          {result.dry_run ? "Planned this run" : "Last run result"}
          <span className="ml-2 font-normal text-content-faint">
            {result.checked.toLocaleString()} listing{result.checked === 1 ? "" : "s"} checked
          </span>
        </p>
        <button onClick={onDismiss} className="text-[11px] text-content-faint hover:text-content-secondary">
          Dismiss
        </button>
      </div>

      <div className="grid grid-cols-3 gap-2.5">
        <StatTile label="Planned" value={result.planned.toLocaleString()} tone="soft" hint="pass filters" />
        <StatTile
          label="Skipped by filter"
          value={result.skipped_by_filter.toLocaleString()}
          tone="muted"
          hint="outside window"
        />
        <StatTile label="Net change" value={signedMoney(result.net_change)} tone={netTone} hint="sum of moves" />
      </div>

      {!result.dry_run && (result.updated != null || result.errors != null) && (
        <p className="mt-2.5 text-[11px] text-content-faint">
          <span className="font-medium text-content-secondary">{result.updated ?? 0}</span> updated
          {result.errors ? (
            <>
              {" · "}
              <span className="font-medium text-red-500">{result.errors}</span> errors
            </>
          ) : null}
        </p>
      )}

      {result.items.length > 0 && (
        <div className="mt-3 overflow-hidden rounded-lg border border-border bg-surface">
          <div className="max-h-64 divide-y divide-border overflow-y-auto">
            {shownItems.map((item) => (
              <PlannedRow key={item.item_id} item={item} />
            ))}
          </div>
          {overflow > 0 && (
            <div className="border-t border-border px-3 py-1.5 text-[11px] text-content-faint">
              +{overflow.toLocaleString()} more
            </div>
          )}
        </div>
      )}

      {result.dry_run && result.planned > 0 && (
        <p className="mt-2.5 text-[11px] text-content-faint">
          Looks right? Press <span className="font-medium text-content-secondary">Run now</span> to apply, or enable{" "}
          <span className="font-medium text-content-secondary">Auto-update daily</span> above to let it run on its own.
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Run-now confirmation modal
// ---------------------------------------------------------------------------

function ConfirmRunModal({
  plannedCount,
  onConfirm,
  onCancel,
}: {
  plannedCount: number | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <Modal
      onClose={onCancel}
      closeOnEscape
      panelClassName="w-full max-w-md rounded-xl border border-border bg-surface p-6 shadow-dropdown"
    >
      <div className="mb-4 flex items-center gap-3">
        <AlertTriangle size={24} className="shrink-0 text-yellow-500" />
        <h3 className="text-lg font-semibold text-content-primary">Run price update now</h3>
      </div>
      <p className="mb-2 text-sm text-content-muted">
        This applies the audit's flagged price gaps to your eBay listings right now
        {plannedCount != null ? ` — ${plannedCount} listing${plannedCount === 1 ? "" : "s"} in the last preview` : ""}.
      </p>
      <p className="mb-6 text-xs text-content-faint">
        Each listing is revised via the eBay API. This cannot be undone automatically.
      </p>
      <div className="flex justify-end gap-3">
        <button
          onClick={onCancel}
          className="rounded-lg border border-border px-4 py-2 text-sm font-medium text-content-primary transition-colors hover:bg-elevated"
        >
          Cancel
        </button>
        <button
          onClick={onConfirm}
          className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white shadow-md shadow-accent/25 transition-colors hover:bg-accent-hover"
        >
          Run now
        </button>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Panel
// ---------------------------------------------------------------------------

export function PriceAuditAutoPanel({ visible }: { visible?: boolean }) {
  const auto = usePriceAuditAuto(visible);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const { settings, lastRun, running, runResult } = auto;

  const enabled = settings.auto_update_enabled;
  const unitSuffix = settings.change_unit;

  let netTone = "text-content-faint";
  if (lastRun && lastRun.net_change > 0) netTone = "text-green-600 dark:text-green-400";
  else if (lastRun && lastRun.net_change < 0) netTone = "text-red-600 dark:text-red-400";

  const handleConfirmRun = () => {
    setConfirmOpen(false);
    auto.run(false);
  };

  return (
    <div className="mt-3 overflow-hidden rounded-xl border border-border bg-surface">
      {/* Header */}
      <div className="from-accent/8 flex items-start justify-between gap-4 border-b border-border bg-gradient-to-r to-transparent px-5 py-4">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent/15">
            <Sparkles size={18} className="text-accent" />
          </div>
          <div>
            <h3 className="flex items-center gap-2 text-sm font-semibold text-content-primary">
              Automatic price updates
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                  enabled
                    ? "bg-green-500/15 text-green-600 dark:text-green-400"
                    : "bg-content-faint/15 text-content-faint"
                }`}
              >
                {enabled ? "On · daily" : "Off"}
              </span>
            </h3>
            <p className="mt-1 max-w-xl text-xs leading-relaxed text-content-muted">
              Applies the audit's flagged price gaps once a day:{" "}
              <span className="font-medium text-green-600 dark:text-green-400">raises underpriced</span> listings and{" "}
              <span className="font-medium text-red-600 dark:text-red-400">lowers overpriced</span> ones, within the
              change window you set. Refreshes TCGplayer market prices each run; graded slabs are never auto-updated (no
              comp fetches, no price pushes).
            </p>
          </div>
        </div>

        {/* Enable toggle — controls the automatic daily run */}
        <button
          type="button"
          role="switch"
          aria-checked={enabled}
          onClick={() => auto.updateSetting("auto_update_enabled", !enabled)}
          className="flex shrink-0 items-center gap-2.5 rounded-lg px-1 py-1 text-xs font-medium text-content-secondary transition-colors hover:text-content-primary"
        >
          <span className="whitespace-nowrap">Auto-update daily</span>
          <span
            className={`relative inline-flex h-5 w-9 items-center rounded-full transition-colors ${
              enabled ? "bg-accent" : "bg-content-faint/30"
            }`}
          >
            <span
              className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
                enabled ? "translate-x-4" : "translate-x-0.5"
              }`}
            />
          </span>
        </button>
      </div>

      {/* Config row */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-5 py-3">
        <div className="flex items-center gap-1.5">
          <DirectionChip
            active={settings.update_underpriced}
            label="Raise underpriced"
            onToggle={() => auto.updateSetting("update_underpriced", !settings.update_underpriced)}
          />
          <DirectionChip
            active={settings.update_overpriced}
            label="Lower overpriced"
            onToggle={() => auto.updateSetting("update_overpriced", !settings.update_overpriced)}
          />
        </div>

        <div className="flex items-center gap-1.5 text-[11px] text-content-muted">
          <span
            className="text-content-faint"
            title="Only apply moves whose size (|target − eBay|) falls in this range. Empty = open bound."
          >
            Move
          </span>
          <NumberInput
            value={settings.min_change ?? ""}
            onChange={(v) => auto.updateSetting("min_change", v ?? null)}
            min={0}
            step={unitSuffix === "%" ? 1 : 0.5}
            placeholder="min"
            prefix={unitSuffix === "$" ? "$" : undefined}
            className="w-[68px]"
          />
          <span className="text-content-faint">–</span>
          <NumberInput
            value={settings.max_change ?? ""}
            onChange={(v) => auto.updateSetting("max_change", v ?? null)}
            min={0}
            step={unitSuffix === "%" ? 1 : 0.5}
            placeholder="max"
            prefix={unitSuffix === "$" ? "$" : undefined}
            className="w-[68px]"
          />
          <div className="flex overflow-hidden rounded-md border border-border">
            {(["$", "%"] as const).map((u) => (
              <button
                key={u}
                onClick={() => auto.updateSetting("change_unit", u)}
                className={`px-1.5 py-1 text-[11px] font-medium transition-colors ${
                  unitSuffix === u ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
                }`}
              >
                {u}
              </button>
            ))}
          </div>
        </div>

        {lastRun && (
          <span className="ml-auto inline-flex items-center gap-1.5 text-[11px] text-content-muted">
            <Clock size={11} />
            Last run {relativeTime(Date.parse(lastRun.ran_at) / 1000)} · {lastRun.updated} updated
            {lastRun.errors > 0 && <span className="text-red-500">, {lastRun.errors} errors</span>}
            {" · "}
            <span className={netTone}>{signedMoney(lastRun.net_change)}</span>
          </span>
        )}
      </div>

      {/* Actions */}
      <div className="flex flex-wrap items-center gap-2.5 px-5 pb-4">
        <button
          onClick={() => auto.run(true)}
          disabled={running}
          className="inline-flex items-center gap-2 rounded-lg border border-border px-4 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
        >
          {running ? <Loader2 size={15} className="animate-spin" /> : <SearchIcon size={15} />}
          Preview
        </button>
        <button
          onClick={() => setConfirmOpen(true)}
          disabled={running}
          className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white shadow-md shadow-accent/25 transition-colors hover:bg-accent-hover disabled:opacity-60"
        >
          {running ? <Loader2 size={15} className="animate-spin" /> : <Play size={15} />}
          Run now
        </button>
        <span className="text-[11px] text-content-faint">
          Preview is a dry run — counts only, no eBay changes. Run now applies the plan immediately.
        </span>
      </div>

      {/* Plan / result breakdown */}
      {runResult && <ResultBreakdown result={runResult} onDismiss={auto.dismissResult} />}

      {confirmOpen && (
        <ConfirmRunModal
          plannedCount={runResult?.dry_run ? runResult.planned : null}
          onConfirm={handleConfirmRun}
          onCancel={() => setConfirmOpen(false)}
        />
      )}

      <Toast toast={auto.toast} />
    </div>
  );
}
