import NumberInput from "@/components/ui/NumberInput";
import Toggle from "@/components/ui/Toggle";
import type { CreditSettingsData } from "@/types";

interface Props {
  settings: CreditSettingsData;
  onUpdate: <K extends keyof CreditSettingsData>(key: K, value: CreditSettingsData[K]) => void;
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div>
      <label className="mb-1 block text-xs font-medium text-content-muted">{label}</label>
      {children}
      {hint && <p className="mt-0.5 max-w-[16rem] text-[10px] text-content-faint">{hint}</p>}
    </div>
  );
}

function Section({ title, blurb, children }: { title: string; blurb: string; children: React.ReactNode }) {
  return (
    <div className="mt-4 border-t border-border pt-4 first:mt-0 first:border-0 first:pt-0">
      <h4 className="text-xs font-semibold text-content-primary">{title}</h4>
      <p className="mb-3 text-[10px] text-content-faint">{blurb}</p>
      <div className="flex flex-wrap items-end gap-6">{children}</div>
    </div>
  );
}

export function ListingCreditsSettingsPanel({ settings, onUpdate }: Props) {
  return (
    <div className="rounded-xl border border-border bg-surface p-5">
      <Section
        title="Budget"
        blurb="The store's monthly free-listing allotment, and how much of it to hold in reserve."
      >
        <Field label="Monthly cap" hint="Free listings included with the store subscription.">
          <NumberInput
            value={settings.cap}
            onChange={(v) => onUpdate("cap", v ?? 11000)}
            min={1}
            step={100}
            className="w-28"
          />
        </Field>
        <Field label="Reserve" hint="Held back for new listings; renewals get shed once the projection passes it.">
          <NumberInput
            value={settings.reserve}
            onChange={(v) => onUpdate("reserve", v ?? 0)}
            min={0}
            step={50}
            className="w-24"
          />
        </Field>
        <Field label="Safety margin" hint="Stop this far short of the cap so a forecast error doesn't cost fees.">
          <NumberInput
            value={settings.hard_margin}
            onChange={(v) => onUpdate("hard_margin", v ?? 0)}
            min={0}
            className="w-24"
          />
        </Field>
        <Field label="Overage allowance" hint="Credits you've chosen to buy at $0.25 each this cycle.">
          <NumberInput
            value={settings.overage_allowance}
            onChange={(v) => onUpdate("overage_allowance", v ?? 0)}
            min={0}
            step={25}
            className="w-24"
          />
        </Field>
        <Field label="Cycle starts on day" hint="1 = calendar month. Change it if your eBay invoice date differs.">
          <NumberInput
            value={settings.cycle_start_day}
            onChange={(v) => onUpdate("cycle_start_day", v ?? 1)}
            min={1}
            max={28}
            className="w-20"
          />
        </Field>
        <Field label="Enforce cap" hint="Blocks new publishes and relists once recorded spend reaches the ceiling.">
          <Toggle checked={settings.enforcement_enabled} onChange={(v) => onUpdate("enforcement_enabled", v)} />
        </Field>
      </Section>

      <Section
        title="Refresher"
        blurb="Relisting stale listings costs a credit each. Its own pool, so it can't crowd out new inventory."
      >
        <Field label="Refresher budget" hint="Credits per cycle the auto-refresher may spend.">
          <NumberInput
            value={settings.refresher_credit_budget}
            onChange={(v) => onUpdate("refresher_credit_budget", v ?? 0)}
            min={0}
            step={25}
            className="w-24"
          />
        </Field>
        <Field
          label="Only relist at renewal"
          hint="At the boundary the credit is spent anyway, so the relist is free. Off-boundary it costs extra."
        >
          <Toggle checked={settings.only_relist_at_boundary} onChange={(v) => onUpdate("only_relist_at_boundary", v)} />
        </Field>
      </Section>

      <Section
        title="End before renewal"
        blurb="When the cycle is projected to overrun, ends the deadest listings still due to renew this cycle — never one whose renewal is still free."
      >
        <Field label="Enabled" hint="Off by default — this ends live listings.">
          <Toggle checked={settings.guard_enabled} onChange={(v) => onUpdate("guard_enabled", v)} />
        </Field>
        <Field label="Max ends per run">
          <NumberInput
            value={settings.max_ends_per_run}
            onChange={(v) => onUpdate("max_ends_per_run", v ?? 1000)}
            min={1}
            step={50}
            className="w-24"
          />
        </Field>
      </Section>

      <Section
        title="Bring back"
        blurb="Restores queued listings once a cycle has headroom, paced so it doesn't create a renewal spike."
      >
        <Field label="Enabled" hint="Off by default.">
          <Toggle checked={settings.relist_enabled} onChange={(v) => onUpdate("relist_enabled", v)} />
        </Field>
        <Field label="Start on day" hint="Day 1 of a 31-day cycle costs 2 credits per relist, so hold until day 2.">
          <NumberInput
            value={settings.relist_start_day}
            onChange={(v) => onUpdate("relist_start_day", v ?? 2)}
            min={1}
            max={28}
            className="w-20"
          />
        </Field>
        <Field label="Max relists per run">
          <NumberInput
            value={settings.max_relists_per_run}
            onChange={(v) => onUpdate("max_relists_per_run", v ?? 150)}
            min={1}
            step={25}
            className="w-24"
          />
        </Field>
        <Field label="Order" hint="Value first keeps proven earners live when the budget is tight.">
          <select
            value={settings.relist_order}
            onChange={(e) => onUpdate("relist_order", e.target.value as "value" | "fifo")}
            className="rounded-md border border-border bg-inset px-2 py-1.5 text-sm text-content-primary"
          >
            <option value="value">Highest value first</option>
            <option value="fifo">Longest dark first</option>
          </select>
        </Field>
      </Section>
    </div>
  );
}
