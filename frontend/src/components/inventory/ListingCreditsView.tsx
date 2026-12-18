import { ListingCreditsSettingsPanel } from "@/components/inventory/ListingCreditsSettingsPanel";
import { Toast } from "@/components/inventory/Toast";
import NumberInput from "@/components/ui/NumberInput";
import { StatTile } from "@/components/ui/StatTile";
import { useListingCredits } from "@/hooks/useListingCredits";
import type { CreditForecastCycle, CreditStatus, PendingRelistRow } from "@/types";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Clock,
  ExternalLink,
  FastForward,
  Loader2,
  Play,
  RefreshCw,
  Scissors,
  Search,
  Settings2,
  ShieldAlert,
  ShieldCheck,
  Undo2,
} from "lucide-react";
import { useState } from "react";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function money(n: number): string {
  return `$${n.toFixed(2)}`;
}

function pct(used: number, cap: number): number {
  return cap > 0 ? Math.min(100, Math.max(0, (used / cap) * 100)) : 0;
}

/** Green while inside the reserve, amber approaching the cap, red past it. */
function gaugeTone(status: CreditStatus): { bar: string; text: string } {
  if (status.projected_total > status.cap) return { bar: "bg-red-500/80", text: "text-red-500" };
  if (status.projected_total > status.cap - status.reserve) return { bar: "bg-amber-500/80", text: "text-amber-500" };
  return { bar: "bg-accent/70", text: "text-content-primary" };
}

/** Human labels for ``pending_relist.ended_by`` — the queue's only provenance. */
const QUEUE_SOURCE_LABELS: Record<string, string> = {
  credit_guard: "fee guard",
  orphan_repair: "inventory repair",
  import: "pre-Sept backfill",
};

function queueSourceLabel(endedBy: string): string {
  return QUEUE_SOURCE_LABELS[endedBy] ?? endedBy.replace(/_/g, " ");
}

/** Credit kinds as they read in a spend breakdown, largest component first. */
function spendMix(status: CreditStatus): { label: string; credits: number }[] {
  const kinds: [keyof CreditStatus["recorded_by_kind"], string][] = [
    ["renewal", "renewals"],
    ["relist", "relists"],
    ["publish", "new listings"],
    ["create", "creates"],
  ];
  return kinds
    .map(([key, label]) => ({ label, credits: status.recorded_by_kind[key] ?? 0 }))
    .filter((part) => part.credits > 0)
    .sort((a, b) => b.credits - a.credits);
}

function shortDate(iso: string): string {
  return new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function cycleLabel(cycle: string): string {
  const [y, m] = cycle.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, {
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

// ---------------------------------------------------------------------------
// Sections
// ---------------------------------------------------------------------------

/**
 * The headline. Shows the *projection* rather than month-to-date usage: every
 * active listing renews at least once a cycle, so a cycle's outcome is settled
 * on day one and the counter alone always looks fine until it suddenly doesn't.
 */
function BudgetGauge({ status }: { status: CreditStatus }) {
  const tone = gaugeTone(status);
  const usedPct = pct(status.used, status.cap);
  const projectedPct = pct(status.projected_total, status.cap);
  const over = status.projected_total > status.cap;
  const mix = spendMix(status);
  // Two largest components on the tile; the whole mix, refresher included, on hover.
  const spentHint = mix
    .slice(0, 2)
    .map((part) => `${part.credits.toLocaleString()} ${part.label}`)
    .join(" · ");
  const spentDetail = [
    ...mix.map((part) => `${part.credits.toLocaleString()} ${part.label}`),
    `${status.refresher_spent.toLocaleString()} of ${status.refresher_budget.toLocaleString()} by the refresher`,
  ].join("\n");
  // The pool the guard can still shed once shedding opens. Smaller than the
  // overage means waiting is no longer enough and the catalogue has to shrink.
  const poolTooSmall = status.fee_line_date !== null && status.renewals_after_fee_line < status.over_by;

  return (
    <div className="rounded-xl border border-border bg-surface p-5">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-content-primary">{cycleLabel(status.cycle)} listing credits</h3>
          <p className="text-[11px] text-content-faint">
            Day {status.day_of_cycle} of {status.cycle_days} · {status.days_remaining} left
          </p>
        </div>
        <p className={`font-mono text-3xl font-semibold tabular-nums ${tone.text}`}>
          {status.projected_total.toLocaleString()}
          <span className="text-base font-normal text-content-faint"> / {status.cap.toLocaleString()}</span>
        </p>
      </div>

      {/* Solid = already spent, translucent = projected renewals still to come. */}
      <div className="relative h-4 w-full overflow-hidden rounded bg-overlay/5">
        <div
          className={`absolute inset-y-0 left-0 rounded ${tone.bar} opacity-40`}
          style={{ width: `${projectedPct}%` }}
        />
        <div className={`absolute inset-y-0 left-0 rounded ${tone.bar}`} style={{ width: `${usedPct}%` }} />
        {status.reserve > 0 && (
          <div
            className="absolute inset-y-0 w-px bg-content-primary/40"
            style={{ left: `${pct(status.cap - status.reserve, status.cap)}%` }}
            title={`Reserve starts here (${status.reserve} held back)`}
          />
        )}
      </div>
      <div className="mt-1.5 flex justify-between text-[10px] text-content-faint">
        <span>{status.used.toLocaleString()} spent</span>
        <span>{status.projected_renewals_remaining.toLocaleString()} renewals still due</span>
      </div>

      {over && (
        <div className="mt-3 flex items-start gap-2 rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-800 dark:bg-red-950/40 dark:text-red-400">
          <AlertTriangle size={14} className="mt-0.5 shrink-0" />
          <span>
            Projected <strong>{status.over_by.toLocaleString()}</strong> over the cap — about{" "}
            <strong>{money(status.projected_overage_cost)}</strong> in $0.25 insertion fees.
          </span>
        </div>
      )}

      {status.fee_line_date && (
        <p className="mt-3 text-[11px] text-content-muted">
          Free credits last until <strong className="text-content-secondary">{shortDate(status.fee_line_date)}</strong>
          {status.guard_shed_from && <> · the guard starts shedding {shortDate(status.guard_shed_from)}</>} ·{" "}
          {status.renewals_after_fee_line.toLocaleString()} renewals land after the line
          {poolTooSmall ? (
            <span className="text-amber-500">
              {" "}
              — fewer than the {status.over_by.toLocaleString()} over, so waiting can no longer cover it and the
              catalogue has to shrink.
            </span>
          ) : (
            <>, {(status.renewals_after_fee_line - status.over_by).toLocaleString()} more than the overage needs.</>
          )}
        </p>
      )}

      <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <StatTile
          label="Spent so far"
          value={status.used.toLocaleString()}
          hint={spentHint}
          title={spentDetail}
          tone="soft"
        />
        <StatTile
          label="Active listings"
          value={status.active_listings.toLocaleString()}
          hint={`sustainable max ${status.sustainable_active_max.toLocaleString()}`}
          tone={status.excess_active > 0 ? "hard" : "default"}
        />
        <StatTile
          label="Renewals this cycle"
          value={status.projected_renewals_total.toLocaleString()}
          hint={
            status.double_renewers > 0 ? `${status.double_renewers.toLocaleString()} renew twice` : "one per listing"
          }
        />
        <StatTile
          label="Headroom"
          value={status.headroom.toLocaleString()}
          tone={status.headroom < 0 ? "neg" : "pos"}
          hint="after projection"
        />
      </div>

      {status.excess_active > 0 && (
        <p className="mt-3 text-[11px] text-content-muted">
          Every active listing renews once a month, so the active count <em>is</em> the monthly burn. At{" "}
          {status.active_listings.toLocaleString()} listings you are{" "}
          <strong className="text-amber-500">{status.excess_active.toLocaleString()}</strong> above what{" "}
          {status.cap.toLocaleString()} credits can carry.
        </p>
      )}
    </div>
  );
}

/**
 * Multi-cycle renewal projection. A 31-day cycle can breach the cap on renewals
 * alone — this is where that shows up weeks before the counter reacts.
 */
function ForecastTable({ cycles }: { cycles: CreditForecastCycle[] }) {
  return (
    <div className="rounded-xl border border-border bg-surface p-5">
      <h3 className="mb-1 text-sm font-semibold text-content-primary">Renewal forecast</h3>
      <p className="mb-3 text-[11px] text-content-faint">
        Projected from today's active set. A 31-day cycle costs more because ~1 listing in 17 renews twice.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border text-[11px] uppercase tracking-wider text-content-faint">
              <th className="py-1.5 pr-3 text-left font-medium">Cycle</th>
              <th className="py-1.5 pr-3 text-right font-medium">Days</th>
              <th className="py-1.5 pr-3 text-right font-medium">Renewals</th>
              <th className="py-1.5 pr-3 text-right font-medium">Renew ×2</th>
              <th className="py-1.5 pr-3 text-right font-medium">Headroom</th>
              <th className="py-1.5 text-right font-medium">If unmanaged</th>
            </tr>
          </thead>
          <tbody>
            {cycles.map((c) => (
              <tr key={c.cycle} className="border-b border-border/50 last:border-0">
                <td className="py-1.5 pr-3 text-content-primary">{cycleLabel(c.cycle)}</td>
                <td className="py-1.5 pr-3 text-right font-mono tabular-nums text-content-faint">{c.cycle_days}</td>
                <td className="py-1.5 pr-3 text-right font-mono tabular-nums text-content-primary">
                  {c.renewals.toLocaleString()}
                </td>
                <td className="py-1.5 pr-3 text-right font-mono tabular-nums text-content-faint">
                  {c.double_renewers ? c.double_renewers.toLocaleString() : "—"}
                </td>
                <td
                  className={`py-1.5 pr-3 text-right font-mono tabular-nums ${
                    c.headroom < 0 ? "text-red-500" : "text-content-primary"
                  }`}
                >
                  {c.headroom > 0 ? `+${c.headroom.toLocaleString()}` : c.headroom.toLocaleString()}
                </td>
                <td className="py-1.5 text-right font-mono tabular-nums text-content-faint">
                  {c.over_by > 0 ? money(c.overage_cost) : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** Per-day spend so far, then projected renewals — the shape that reveals a cliff. */
function BurnDown({ status }: { status: CreditStatus }) {
  const points = status.burn_down;
  if (points.length === 0) return null;
  const peak = Math.max(...points.map((p) => (p.actual ?? 0) + (p.forecast ?? 0)), 1);

  return (
    <div className="rounded-xl border border-border bg-surface p-5">
      <h3 className="mb-1 text-sm font-semibold text-content-primary">Daily burn-down</h3>
      <p className="mb-3 text-[11px] text-content-faint">Solid = spent · outlined = projected renewals</p>
      <div className="max-h-64 space-y-1 overflow-y-auto pr-1">
        {points.map((p) => {
          const value = (p.actual ?? 0) + (p.forecast ?? 0);
          const isForecast = p.actual === null;
          return (
            <div key={p.date} className="flex items-center gap-2">
              <span className="w-16 shrink-0 font-mono text-[10px] tabular-nums text-content-faint">
                {p.date.slice(5)}
              </span>
              <div className="h-3 flex-1 overflow-hidden rounded bg-overlay/5">
                <div
                  className={`h-full rounded ${isForecast ? "bg-accent/30" : "bg-accent/70"}`}
                  style={{ width: `${(value / peak) * 100}%` }}
                />
              </div>
              <span className="w-12 shrink-0 text-right font-mono text-[10px] tabular-nums text-content-tertiary">
                {value.toLocaleString()}
              </span>
              <span className="w-14 shrink-0 text-right font-mono text-[10px] tabular-nums text-content-faint">
                {p.cumulative.toLocaleString()}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function RelistQueue({ rows, total }: { rows: PendingRelistRow[]; total: number }) {
  const [query, setQuery] = useState("");
  const [shown, setShown] = useState(100);
  const normalized = query.trim().toLowerCase();
  const filtered = normalized
    ? rows.filter(
        (row) => row.item_id.toLowerCase().includes(normalized) || (row.title ?? "").toLowerCase().includes(normalized)
      )
    : rows;
  const visible = filtered.slice(0, shown);

  return (
    <div className="rounded-xl border border-border bg-surface p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-content-primary">Relist queue</h3>
          <p className="text-[11px] text-content-faint">
            {total.toLocaleString()} waiting. Oldest queued listings run first when the credit budget permits.
          </p>
        </div>
        <div className="relative w-full sm:w-72">
          <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-content-faint" />
          <input
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setShown(100);
            }}
            placeholder="Search title or item ID"
            className="input-field w-full py-1.5 pl-8 text-xs"
          />
        </div>
      </div>

      <div className="max-h-[32rem] overflow-auto rounded-lg border border-border">
        <table className="w-full min-w-[44rem] text-left text-xs">
          <thead className="sticky top-0 z-10 bg-inset text-[10px] uppercase tracking-wider text-content-faint">
            <tr>
              <th className="px-3 py-2 font-medium">Listing</th>
              <th className="px-3 py-2 text-right font-medium">Cards</th>
              <th className="px-3 py-2 font-medium">Why</th>
              <th className="px-3 py-2 font-medium">Queued</th>
              <th className="px-3 py-2 font-medium">Attempts</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((row) => (
              <tr key={row.item_id} className="border-t border-border/60 align-top hover:bg-overlay/[0.025]">
                <td className="max-w-xl px-3 py-2.5">
                  <p className="truncate font-medium text-content-primary" title={row.title ?? row.item_id}>
                    {row.title || "Untitled listing"}
                  </p>
                  <a
                    href={`https://www.ebay.com/itm/${row.item_id}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="mt-0.5 inline-flex items-center gap-1 font-mono text-[10px] text-content-faint hover:text-accent"
                  >
                    {row.item_id} <ExternalLink size={10} />
                  </a>
                  {row.last_error && <p className="mt-1 text-[10px] text-red-500">{row.last_error}</p>}
                </td>
                <td className="px-3 py-2.5 text-right font-mono tabular-nums text-content-secondary">
                  {row.row_ids.length.toLocaleString()}
                </td>
                <td className="whitespace-nowrap px-3 py-2.5 capitalize text-content-muted" title={row.reason ?? ""}>
                  {queueSourceLabel(row.ended_by)}
                </td>
                <td className="whitespace-nowrap px-3 py-2.5 text-content-muted">
                  {new Date(row.ended_at).toLocaleString()}
                </td>
                <td className="px-3 py-2.5 font-mono tabular-nums text-content-muted">{row.attempts}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {visible.length === 0 && <p className="px-3 py-8 text-center text-xs text-content-faint">No matches.</p>}
      </div>

      {visible.length < filtered.length && (
        <button
          type="button"
          onClick={() => setShown((count) => count + 100)}
          className="mt-3 inline-flex items-center gap-1.5 text-xs font-medium text-content-secondary hover:text-content-primary"
        >
          <ChevronDown size={13} /> Show 100 more
        </button>
      )}
    </div>
  );
}

/** Seller Hub's own number, which supersedes whatever we derived. */
function ReconcilePanel({
  status,
  onReconcile,
}: {
  status: CreditStatus;
  onReconcile: (used: number, note?: string) => void;
}) {
  const [value, setValue] = useState<number | undefined>(undefined);

  return (
    <div className="rounded-xl border border-border bg-surface p-5">
      <h3 className="mb-1 text-sm font-semibold text-content-primary">Reconcile with Seller Hub</h3>
      <p className="mb-3 text-[11px] text-content-faint">
        We reconstruct usage locally — eBay publishes no remaining-credit API. Entering the real number replaces our
        derived history for this cycle; later spend is counted on top.
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-content-muted">Listings used this cycle</label>
          <NumberInput value={value} onChange={setValue} min={0} className="w-32" placeholder="e.g. 8420" />
        </div>
        <button
          type="button"
          disabled={value == null}
          onClick={() => value != null && onReconcile(value)}
          className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-40"
        >
          Set anchor
        </button>
        {status.reconcile_anchor && (
          <p className="text-[11px] text-content-faint">
            Anchored at {status.reconcile_anchor.reported.toLocaleString()} on{" "}
            {new Date(status.reconcile_anchor.as_of).toLocaleString()}
          </p>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// View
// ---------------------------------------------------------------------------

export function ListingCreditsView({ visible }: { visible?: boolean }) {
  const c = useListingCredits(visible);
  const [showSettings, setShowSettings] = useState(false);
  const [showQueue, setShowQueue] = useState(false);

  if (c.loading && !c.status) {
    return (
      <div className="flex items-center gap-2 p-8 text-sm text-content-muted">
        <Loader2 size={16} className="animate-spin" /> Loading listing credits…
      </div>
    );
  }
  if (!c.status) return null;

  // A stale-snapshot skip carries a reason and nothing else, so the counters
  // below only exist on a run that actually planned.
  const guardPlan = c.guardRun && c.guardRun.status !== "skipped" ? c.guardRun : null;
  const guardTargets = typeof guardPlan?.targets === "number" ? guardPlan.targets : (guardPlan?.targets?.length ?? 0);
  const queued = c.status.pending_relist.pending ?? 0;
  const expired = c.status.pending_relist.expired ?? 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/25 bg-emerald-500/5 px-2.5 py-1.5 text-xs text-emerald-500">
            <CheckCircle2 size={13} /> Auto-renewals tracked every 3 hours
          </span>
          <span
            className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs ${
              c.settings.guard_enabled
                ? "border-emerald-500/25 bg-emerald-500/5 text-emerald-500"
                : "border-amber-500/25 bg-amber-500/5 text-amber-500"
            }`}
          >
            {c.settings.guard_enabled ? <ShieldCheck size={13} /> : <ShieldAlert size={13} />}
            {c.settings.guard_enabled ? "Automatic fee guard on" : "Automatic renewal guard off"}
          </span>
          <button
            type="button"
            onClick={() => setShowSettings((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 text-sm text-content-secondary transition-colors hover:text-content-primary"
          >
            <Settings2 size={14} /> Settings
          </button>
          <button
            type="button"
            onClick={() => void c.resync()}
            disabled={c.running}
            className="inline-flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 text-sm text-content-secondary transition-colors hover:text-content-primary disabled:opacity-40"
          >
            {c.running ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} Sync now
          </button>
        </div>
        {c.status.snapshot_age_hours != null && (
          <span className="inline-flex items-center gap-1 text-[11px] text-content-faint">
            <Clock size={11} /> inventory snapshot {c.status.snapshot_age_hours.toFixed(1)}h old
          </span>
        )}
      </div>

      {showSettings && <ListingCreditsSettingsPanel settings={c.settings} onUpdate={c.updateSetting} />}

      <BudgetGauge status={c.status} />
      <ForecastTable cycles={c.forecast} />

      {/* Jobs */}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-xl border border-border bg-surface p-5">
          <div className="mb-2 flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent/15">
              <Scissors size={15} className="text-accent" />
            </span>
            <div>
              <h3 className="text-sm font-semibold text-content-primary">End before renewal</h3>
              <p className="text-[11px] text-content-faint">
                {c.settings.guard_enabled ? "Running automatically" : "Off — dry-run first"}
              </p>
            </div>
          </div>
          <p className="mb-3 text-[11px] text-content-muted">
            A listing that is dark across its renewal costs nothing that cycle. Picks by renewal date, then sheds the
            deadest stock first — no sales before any sale, no watchers before any watcher, fewest views before most.
            Every untouched listing is exhausted before one a buyer is circling is considered.
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => void c.runGuard(true)}
              disabled={c.running}
              className="rounded-md border border-border px-3 py-1.5 text-sm text-content-secondary transition-colors hover:text-content-primary disabled:opacity-40"
            >
              Preview plan
            </button>
            <button
              type="button"
              onClick={() => void c.runGuard(false)}
              disabled={c.running || guardTargets === 0}
              className="inline-flex items-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Play size={13} /> End {guardTargets > 0 ? guardTargets.toLocaleString() : ""}
            </button>
          </div>
          {guardPlan && (
            <div className="mt-3 grid grid-cols-3 gap-2.5">
              <StatTile label="Would end" value={guardTargets.toLocaleString()} tone="soft" />
              <StatTile label="Credits saved" value={guardPlan.credits_saved.toLocaleString()} tone="pos" />
              <StatTile
                label="Still over"
                value={guardPlan.shortfall.toLocaleString()}
                tone={guardPlan.shortfall > 0 ? "neg" : "muted"}
              />
            </div>
          )}
          {guardPlan && guardPlan.target_engagement && guardTargets > 0 && (
            <p className="mt-2 text-[11px] text-content-muted">
              {guardPlan.target_engagement.untouched.toLocaleString()} never viewed or watched
              {guardPlan.target_engagement.viewed > 0 &&
                ` · ${guardPlan.target_engagement.viewed.toLocaleString()} viewed`}
              {guardPlan.target_engagement.watched > 0 && (
                <span className="text-amber-500">
                  {" "}
                  · {guardPlan.target_engagement.watched.toLocaleString()} watched
                </span>
              )}
              {guardPlan.target_engagement.sold > 0 && (
                <span className="text-rose-500"> · {guardPlan.target_engagement.sold.toLocaleString()} with sales</span>
              )}
            </p>
          )}
          {guardPlan && guardPlan.shortfall > 0 && (
            <p className="mt-2 text-[11px] text-amber-500">
              The safety valves could not close the gap — raise the per-run limit or shrink the catalogue.
            </p>
          )}
          {c.guardRun?.reason && <p className="mt-2 text-[11px] text-content-muted">{c.guardRun.reason}</p>}
        </div>

        <div className="rounded-xl border border-border bg-surface p-5">
          <div className="mb-2 flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent/15">
              <Undo2 size={15} className="text-accent" />
            </span>
            <div>
              <h3 className="text-sm font-semibold text-content-primary">Bring listings back</h3>
              <p className="text-[11px] text-content-faint">
                {queued.toLocaleString()} queued
                {expired > 0 && <span className="text-amber-500"> · {expired.toLocaleString()} expired</span>}
              </p>
              {/* Who put them there. Without this a few hundred rows appearing
                  overnight look like leftovers from a batch already relisted. */}
              {c.status.pending_relist_sources.length > 0 && (
                <p className="text-[11px] text-content-muted">
                  {c.status.pending_relist_sources
                    .map(
                      (src) =>
                        `${src.count.toLocaleString()} ended by the ${queueSourceLabel(src.ended_by)}` +
                        (src.latest_ended_at
                          ? `, latest ${new Date(src.latest_ended_at).toLocaleDateString(undefined, {
                              month: "short",
                              day: "numeric",
                            })}`
                          : "")
                    )
                    .join(" · ")}
                </p>
              )}
            </div>
          </div>
          <p className="mb-3 text-[11px] text-content-muted">
            Relisting costs a credit too, so the queue drains only into real headroom — paced across the cycle, and
            never on day 1 of a 31-day month. <strong className="text-content-secondary">Relist all</strong> takes the
            other trade: spend now, because a credit spent today buys thirty days of visibility and the same credit
            paced to the 25th buys five. It leaves the cycle over the cap on purpose, for the guard to shed at renewal
            boundaries — where ending a listing forfeits no days already paid for.
          </p>
          <p className="mb-3 rounded-lg border border-border bg-inset px-3 py-2 text-[11px] text-content-muted">
            Add ended listings from <strong className="text-content-secondary">Local Inventory</strong> by running the
            inventory audit, opening Orphans, and choosing{" "}
            <strong className="text-content-secondary">Queue for safe relist</strong>. Local rows stay available while
            they wait.
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => setShowQueue((value) => !value)}
              disabled={queued === 0}
              className="rounded-md border border-border px-3 py-1.5 text-sm text-content-secondary transition-colors hover:text-content-primary disabled:opacity-40"
            >
              {showQueue ? "Hide queue" : "View queue"}
            </button>
            <button
              type="button"
              onClick={() => void c.runRelist(true)}
              disabled={c.running}
              className="rounded-md border border-border px-3 py-1.5 text-sm text-content-secondary transition-colors hover:text-content-primary disabled:opacity-40"
            >
              Preview plan
            </button>
            <button
              type="button"
              onClick={() => void c.runRelist(false)}
              disabled={c.running || !c.relistRun || c.relistRun.targets === 0}
              className="inline-flex items-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Play size={13} /> Relist {c.relistRun?.targets ? c.relistRun.targets.toLocaleString() : ""}
            </button>
            <button
              type="button"
              onClick={() => void c.runRelist(false, { ignoreBudget: true })}
              disabled={c.running || queued === 0}
              title="Restore the whole queue now and let the guard shed the overage at renewal boundaries"
              className="inline-flex items-center gap-1.5 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-sm font-medium text-amber-500 transition-colors hover:bg-amber-500/20 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <FastForward size={13} /> Relist all {queued.toLocaleString()}
            </button>
          </div>
          {c.relistProgress && (
            <div className="mt-3 rounded-lg border border-border bg-inset px-3 py-2">
              <div className="flex items-center justify-between text-[11px] text-content-secondary">
                <span className="inline-flex items-center gap-1.5">
                  {c.relistProgress.active && <Loader2 size={11} className="animate-spin" />}
                  {c.relistProgress.active ? "Relisting" : "Finished"} {c.relistProgress.done.toLocaleString()} of{" "}
                  {c.relistProgress.total.toLocaleString()}
                </span>
                <span className="font-mono tabular-nums text-content-faint">
                  {c.relistProgress.relisted.toLocaleString()} back up
                  {c.relistProgress.errors > 0 && (
                    <span className="text-red-500"> · {c.relistProgress.errors.toLocaleString()} failed</span>
                  )}
                  {c.relistProgress.deferred > 0 && (
                    <span className="text-amber-500"> · {c.relistProgress.deferred.toLocaleString()} deferred</span>
                  )}
                </span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded bg-overlay/10">
                <div
                  className="h-full rounded bg-accent transition-[width]"
                  style={{
                    width: `${c.relistProgress.total ? (c.relistProgress.done / c.relistProgress.total) * 100 : 0}%`,
                  }}
                />
              </div>
            </div>
          )}
          {c.relistRun?.reason && <p className="mt-2 text-[11px] text-content-muted">{c.relistRun.reason}</p>}
          {expired > 0 && (
            <p className="mt-2 text-[11px] text-amber-500">
              {expired.toLocaleString()} passed eBay's 90-day relist window — those can only come back as new listings.
            </p>
          )}
        </div>
      </div>

      {showQueue && <RelistQueue rows={c.queue} total={queued} />}

      <BurnDown status={c.status} />
      <ReconcilePanel status={c.status} onReconcile={c.reconcile} />

      <Toast toast={c.toast} />
    </div>
  );
}
