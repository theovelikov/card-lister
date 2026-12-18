import { Modal } from "@/components/ui/Modal";
import { useToast } from "@/hooks/useToast";
import {
  armAutofill,
  getClaimant,
  getShipcoverClaims,
  getShipcoverPacket,
  saveClaimant,
  setClaimReason,
  setShipcoverStatus,
  syncShipcoverClaims,
  type Claimant,
  type ClaimReason,
  type ShipcoverClaim,
  type ShipcoverPacket,
} from "@/lib/api";
import { AlertTriangle, Clipboard, ExternalLink, FileText, Loader2, RefreshCw, UserCog } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Toast } from "./Toast";
import { ViewHeader } from "./ViewHeader";

// ---------------------------------------------------------------------------
// Status presentation
// ---------------------------------------------------------------------------

const USER_STATUSES = new Set(["filed", "paid", "denied", "dismissed"]);

function statusBadge(status: string): { label: string; cls: string } {
  const map: Record<string, { label: string; cls: string }> = {
    eligible: { label: "Eligible", cls: "bg-emerald-500/15 text-emerald-400" },
    too_early: { label: "Too early", cls: "bg-overlay/10 text-content-tertiary" },
    expired: { label: "Expired", cls: "bg-red-500/15 text-red-400" },
    filed: { label: "Filed", cls: "bg-blue-500/15 text-blue-400" },
    paid: { label: "Paid", cls: "bg-emerald-500/20 text-emerald-300" },
    denied: { label: "Denied", cls: "bg-red-500/15 text-red-400" },
    dismissed: { label: "Dismissed", cls: "bg-overlay/5 text-content-faint" },
  };
  return map[status] ?? { label: status, cls: "bg-overlay/10 text-content-tertiary" };
}

// Days-left color for the deadline cell (only meaningful before it's filed).
function deadlineTone(daysLeft: number | null): string {
  if (daysLeft === null) return "text-content-tertiary";
  if (daysLeft < 0) return "text-red-400";
  if (daysLeft <= 10) return "text-red-400 font-semibold";
  if (daysLeft <= 25) return "text-amber-400";
  return "text-content-secondary";
}

function money(v: number | null | undefined): string {
  return `$${(v ?? 0).toFixed(2)}`;
}

// Which portal a claim is filed at, and what the row's primary button does there.
// USPS Online Claims and PIP both have mapped field selectors, so both autofill;
// an unknown label service has no form to fill, only a labels page to go look at.
const PATH_LABELS: Record<string, string> = {
  ese: "eSE → PIP",
  usps: "USPS",
  unknown: "Unknown",
};

const AUTOFILLABLE = new Set(["ese", "usps"]);

function portalLabel(claimPath: string | null): string {
  return AUTOFILLABLE.has(claimPath ?? "") ? "Autofill" : "Open Seller Hub";
}

// ---------------------------------------------------------------------------
// Packet modal
// ---------------------------------------------------------------------------

function PacketModal({ packet, onClose }: { packet: ShipcoverPacket; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await navigator.clipboard.writeText(packet.summary);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <Modal onClose={onClose} closeOnEscape panelClassName="w-full max-w-lg rounded-xl bg-surface p-5 shadow-elevated">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h3 className="text-base font-semibold text-content-primary">
            Claim packet <span className="text-sm font-normal text-content-faint">· {packet.path_label}</span>
          </h3>
          <p className="mt-0.5 text-sm text-content-muted">
            {packet.claim_path === "ese" ? (
              <>
                eBay Standard Envelope — file at the <span className="text-content-secondary">PIP claim portal</span>{" "}
                (not Seller Hub).
              </>
            ) : packet.claim_path === "usps" ? (
              <>
                USPS label — file at <span className="text-content-secondary">usps.com</span>. There is no eBay-side
                claim for these.
              </>
            ) : (
              <>
                Unknown label service — open <span className="text-content-secondary">Shipping labels</span> and check
                this tracking # to find the right portal.
              </>
            )}
          </p>
        </div>
        <div className="flex shrink-0 flex-col gap-1.5">
          <a
            href={packet.claim_url}
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1.5 rounded-md bg-accent px-2.5 py-1.5 text-xs font-medium text-white hover:bg-accent-hover"
          >
            <ExternalLink size={13} />
            {packet.claim_path === "ese"
              ? "PIP claim portal"
              : packet.claim_path === "usps"
                ? "USPS claims"
                : "Shipping labels"}
          </a>
          <a
            href={packet.order_url}
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1.5 rounded-md border border-border bg-elevated/40 px-2.5 py-1.5 text-xs font-medium text-content-secondary hover:bg-elevated"
          >
            <ExternalLink size={13} />
            View order
          </a>
        </div>
      </div>
      <pre className="mt-3 max-h-72 overflow-auto whitespace-pre-wrap rounded-lg bg-black/30 p-3 font-mono text-xs text-content-secondary">
        {packet.summary}
      </pre>
      <div className="mt-4 flex justify-end gap-2">
        <button
          onClick={copy}
          className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-elevated/40 px-3 py-1.5 text-sm text-content-secondary hover:bg-elevated"
        >
          <Clipboard size={14} />
          {copied ? "Copied!" : "Copy packet"}
        </button>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Payout modal (mark paid → record the amount the insurer reimbursed)
// ---------------------------------------------------------------------------

function PayoutModal({
  claim,
  onClose,
  onConfirm,
}: {
  claim: ShipcoverClaim;
  onClose: () => void;
  onConfirm: (amount: number) => void;
}) {
  const [amount, setAmount] = useState(String(claim.recoverable_value ?? ""));
  return (
    <Modal onClose={onClose} closeOnEscape panelClassName="w-full max-w-sm rounded-xl bg-surface p-5 shadow-elevated">
      <h3 className="text-base font-semibold text-content-primary">Record payout</h3>
      <p className="mt-0.5 text-sm text-content-muted">Order {claim.order_id}</p>
      <label className="mt-4 block text-sm text-content-secondary">
        Amount reimbursed by the insurer
        <input
          type="number"
          step="0.01"
          value={amount}
          onChange={(e) => setAmount(e.target.value)}
          className="mt-1 w-full rounded-lg border border-border bg-elevated/40 px-3 py-2 text-sm text-content-primary focus:border-accent focus:outline-none"
          autoFocus
        />
      </label>
      <div className="mt-4 flex justify-end gap-2">
        <button
          onClick={onClose}
          className="rounded-lg px-3 py-1.5 text-sm text-content-tertiary hover:text-content-primary"
        >
          Cancel
        </button>
        <button
          onClick={() => onConfirm(parseFloat(amount) || 0)}
          className="rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover"
        >
          Mark paid
        </button>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Claimant info panel (name + PayPal email the PIP form needs)
// ---------------------------------------------------------------------------

function ClaimantPanel({ value, onSave }: { value: Claimant; onSave: (c: Claimant) => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState<Claimant>(value);
  const [saving, setSaving] = useState(false);
  useEffect(() => setForm(value), [value]);

  const complete = form.first_name && form.last_name && form.paypal_email && form.ebay_username;
  const field = (key: keyof Claimant, label: string, type = "text") => (
    <label className="flex flex-col gap-1 text-xs text-content-tertiary">
      {label}
      <input
        type={type}
        value={form[key]}
        onChange={(e) => setForm({ ...form, [key]: e.target.value })}
        className="rounded-md border border-border bg-elevated/40 px-2 py-1.5 text-sm text-content-primary focus:border-accent focus:outline-none"
      />
    </label>
  );

  return (
    <div className="rounded-lg border border-border bg-surface/40">
      <button
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2 px-3 py-2 text-sm text-content-secondary"
      >
        <UserCog size={14} />
        Claimant info
        {!complete && (
          <span className="rounded-full bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-400">
            needed for autofill
          </span>
        )}
        <span className="ml-auto text-xs text-content-faint">{open ? "Hide" : "Edit"}</span>
      </button>
      {open && (
        <div className="border-t border-border px-3 py-3">
          <p className="mb-2 text-xs text-content-faint">
            The PIP claim form needs your PayPal email (payout) and name. Stored locally; used to autofill.
          </p>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {field("ebay_username", "Your eBay ID")}
            {field("paypal_email", "PayPal email", "email")}
            {field("first_name", "First name")}
            {field("last_name", "Last name")}
          </div>
          <div className="mt-3 flex justify-end">
            <button
              onClick={async () => {
                setSaving(true);
                await onSave(form);
                setSaving(false);
              }}
              disabled={saving}
              className="rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-60"
            >
              {saving ? "Saving…" : "Save"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Loss / damage toggle — changes the filing window, not just the wording
// ---------------------------------------------------------------------------

function ReasonToggle({
  reason,
  disabled,
  onChange,
}: {
  reason: ClaimReason;
  disabled: boolean;
  onChange: (reason: ClaimReason) => void;
}) {
  const options: { value: ClaimReason; label: string }[] = [
    { value: "loss", label: "Lost" },
    { value: "damage", label: "Damaged" },
  ];
  return (
    <div className="mt-1 inline-flex overflow-hidden rounded-md border border-border">
      {options.map((o) => (
        <button
          key={o.value}
          disabled={disabled || reason === o.value}
          onClick={() => onChange(o.value)}
          title={
            o.value === "damage"
              ? "Damage can be filed immediately — needs photos of the item and packaging"
              : "Loss must age before the carrier will accept a claim"
          }
          className={`px-1.5 py-0.5 text-[10px] transition-colors ${
            reason === o.value
              ? "bg-accent/20 text-accent"
              : "text-content-faint hover:bg-elevated hover:text-content-secondary disabled:hover:bg-transparent"
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Row actions (context-aware, no destructive auto-side-effects)
// ---------------------------------------------------------------------------

function RowActions({
  claim,
  onStatus,
  onPaid,
  onPacket,
  onAutofill,
}: {
  claim: ShipcoverClaim;
  onStatus: (status: string) => void;
  onPaid: () => void;
  onPacket: () => void;
  onAutofill: () => void;
}) {
  const btn = "rounded-md px-2 py-1 text-xs font-medium transition-colors";
  const fileable = !USER_STATUSES.has(claim.status) && claim.status !== "too_early";
  return (
    <div className="flex flex-wrap items-center justify-end gap-1.5">
      {fileable && (
        <button
          onClick={onAutofill}
          className={`${btn} inline-flex items-center gap-1 bg-accent/15 text-accent hover:bg-accent/25`}
          title={`Open the ${claim.path_label} claim portal`}
        >
          {portalLabel(claim.claim_path)}
          <ExternalLink size={12} />
        </button>
      )}
      <button
        onClick={onPacket}
        className={`${btn} inline-flex items-center gap-1 border border-border text-content-secondary hover:bg-elevated`}
      >
        <FileText size={12} />
        Packet
      </button>
      {!USER_STATUSES.has(claim.status) && (
        <>
          <button
            onClick={() => onStatus("filed")}
            className={`${btn} bg-blue-500/15 text-blue-400 hover:bg-blue-500/25`}
          >
            Mark filed
          </button>
          <button
            onClick={() => onStatus("dismissed")}
            className={`${btn} text-content-faint hover:text-content-tertiary`}
          >
            Dismiss
          </button>
        </>
      )}
      {claim.status === "filed" && (
        <>
          <button onClick={onPaid} className={`${btn} bg-emerald-500/15 text-emerald-400 hover:bg-emerald-500/25`}>
            Mark paid
          </button>
          <button
            onClick={() => onStatus("denied")}
            className={`${btn} bg-red-500/15 text-red-400 hover:bg-red-500/25`}
          >
            Denied
          </button>
        </>
      )}
      {(claim.status === "paid" || claim.status === "denied" || claim.status === "dismissed") && (
        <button
          onClick={() => onStatus("eligible")}
          className={`${btn} text-content-tertiary hover:text-content-primary`}
        >
          Reopen
        </button>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main view
// ---------------------------------------------------------------------------

export function ShipCoverClaimsView({ visible }: { visible: boolean }) {
  const { toast, showToast } = useToast();
  const [claims, setClaims] = useState<ShipcoverClaim[]>([]);
  const [closingSoon, setClosingSoon] = useState(0);
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [packet, setPacket] = useState<ShipcoverPacket | null>(null);
  const [payoutFor, setPayoutFor] = useState<ShipcoverClaim | null>(null);
  const [showDismissed, setShowDismissed] = useState(false);
  const [claimant, setClaimant] = useState<Claimant>({
    first_name: "",
    last_name: "",
    paypal_email: "",
    ebay_username: "",
  });

  const dismissedCount = claims.filter((c) => c.status === "dismissed").length;
  const visibleClaims = showDismissed ? claims : claims.filter((c) => c.status !== "dismissed");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getShipcoverClaims();
      setClaims(data.claims);
      setClosingSoon(data.closing_soon);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Failed to load claims", "error");
    } finally {
      setLoading(false);
      setLoaded(true);
    }
  }, [showToast]);

  useEffect(() => {
    if (visible && !loaded) {
      load();
      getClaimant()
        .then(setClaimant)
        .catch(() => {});
    }
  }, [visible, loaded, load]);

  const saveClaimantInfo = async (c: Claimant) => {
    try {
      const saved = await saveClaimant(c);
      setClaimant(saved);
      showToast("Claimant info saved", "success");
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Save failed", "error");
    }
  };

  const claimantComplete = Boolean(
    claimant.first_name && claimant.last_name && claimant.paypal_email && claimant.ebay_username
  );

  const autofill = async (c: ShipcoverClaim) => {
    // An unknown label service has no claim form to fill — just open Seller Hub.
    if (!AUTOFILLABLE.has(c.claim_path ?? "")) {
      window.open(c.claim_url, "_blank", "noopener");
      return;
    }
    // USPS Step 1 needs only tracking + ship date, both of which we always have;
    // it's PIP that can't be filled without the PayPal email and name.
    if (c.claim_path === "ese" && !claimantComplete) {
      showToast("Add your claimant info (PayPal email + name) first", "info");
      return;
    }
    // Open the portal synchronously so the browser keeps it in the user gesture
    // (avoids the pop-up blocker); arm the autofill in parallel.
    const win = window.open(c.claim_url, "_blank", "noopener");
    try {
      await armAutofill(c.order_id);
      showToast("Autofill armed — review the form, then Submit", "success");
    } catch (e) {
      if (win) win.focus();
      showToast(e instanceof Error ? e.message : "Could not arm autofill", "error");
    }
  };

  const sync = async () => {
    setSyncing(true);
    try {
      const r = await syncShipcoverClaims();
      const skips = r.skipped_no_ebay_label + r.skipped_not_shipped;
      const skipNote =
        skips > 0 ? ` · ${r.skipped_no_ebay_label} no eBay label, ${r.skipped_not_shipped} not shipped` : "";
      showToast(`Synced — ${r.detected} candidate(s), ${r.eligible} eligible now${skipNote}`, "success");
      await load();
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Sync failed", "error");
    } finally {
      setSyncing(false);
    }
  };

  const changeStatus = async (orderId: string, status: string, payout?: number) => {
    try {
      await setShipcoverStatus(orderId, { status, payout_amount: payout ?? null });
      await load();
      showToast(`Marked ${status}`, "success");
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Update failed", "error");
    }
  };

  // Loss vs damage moves the filing window (damage has no minimum wait), so the
  // backend recomputes deadline/status and we reload rather than patching locally.
  const changeReason = async (orderId: string, reason: ClaimReason) => {
    try {
      await setClaimReason(orderId, reason);
      await load();
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Could not set reason", "error");
    }
  };

  const openPacket = async (orderId: string) => {
    try {
      setPacket(await getShipcoverPacket(orderId));
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Failed to build packet", "error");
    }
  };

  return (
    <div className="space-y-4">
      <ViewHeader
        title="Shipping Claims"
        description="Refunded lost or damaged orders still inside their filing window — routed to the right portal (USPS labels → usps.com, 60 days; eBay Standard Envelope → PIP, 90 days)."
        actions={
          <button
            onClick={sync}
            disabled={syncing}
            className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white shadow-md shadow-accent/25 hover:bg-accent-hover disabled:opacity-60"
          >
            {syncing ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />}
            {syncing ? "Syncing…" : "Sync from eBay"}
          </button>
        }
      >
        <div className="flex items-center justify-between gap-3">
          <p className="text-xs text-content-faint">
            Detection is inclusive — confirm each was genuinely lost or damaged (not a return/remorse refund) and set
            which, since damage can be filed immediately. Filing is a manual portal action; this tracks deadlines and
            prepares the packet.
          </p>
          {dismissedCount > 0 && (
            <button
              onClick={() => setShowDismissed((s) => !s)}
              className="shrink-0 text-xs text-content-tertiary hover:text-content-primary"
            >
              {showDismissed ? "Hide" : "Show"} dismissed ({dismissedCount})
            </button>
          )}
        </div>
      </ViewHeader>

      <ClaimantPanel value={claimant} onSave={saveClaimantInfo} />

      {closingSoon > 0 && (
        <div className="flex items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-400">
          <AlertTriangle size={15} />
          {closingSoon} claim{closingSoon > 1 ? "s" : ""} closing within 10 days — file before the deadline or the money
          is lost.
        </div>
      )}

      {loading && !loaded ? (
        <div className="flex items-center gap-2 py-10 text-content-tertiary">
          <Loader2 size={16} className="animate-spin" /> Loading…
        </div>
      ) : visibleClaims.length === 0 ? (
        <div className="rounded-lg border border-border bg-surface/40 py-12 text-center text-sm text-content-tertiary">
          {claims.length === 0 ? (
            <>
              No claims tracked yet. Click <span className="text-content-secondary">Sync from eBay</span> to scan
              refunded orders.
            </>
          ) : (
            <>
              All {dismissedCount} claim{dismissedCount > 1 ? "s" : ""} dismissed. Use “Show dismissed” to review them.
            </>
          )}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-elevated/40 text-left text-xs uppercase tracking-wide text-content-faint">
              <tr>
                <th className="px-3 py-2 font-medium">Order / Buyer</th>
                <th className="px-3 py-2 font-medium">Items</th>
                <th className="px-3 py-2 font-medium">Path</th>
                <th className="px-3 py-2 text-right font-medium">Claimable</th>
                <th className="px-3 py-2 font-medium">Ship date</th>
                <th className="px-3 py-2 font-medium">Deadline</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {visibleClaims.map((c) => {
                const badge = statusBadge(c.status);
                const showDays = !USER_STATUSES.has(c.status);
                return (
                  <tr key={c.order_id} className="hover:bg-overlay/[0.02]">
                    <td className="px-3 py-2">
                      <a
                        href={c.order_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 font-mono text-xs text-accent hover:underline"
                        title="View order on eBay (source of truth)"
                      >
                        {c.order_id}
                        <ExternalLink size={11} />
                      </a>
                      <div className="text-xs text-content-faint">{c.buyer_name || "—"}</div>
                    </td>
                    <td className="max-w-xs px-3 py-2">
                      <div className="truncate text-content-secondary" title={c.items ?? ""}>
                        {c.items || "—"}
                      </div>
                    </td>
                    <td className="px-3 py-2">
                      <span className="inline-block rounded-full bg-overlay/10 px-2 py-0.5 text-xs text-content-tertiary">
                        {PATH_LABELS[c.claim_path ?? "unknown"] ?? "Unknown"}
                      </span>
                      <ReasonToggle
                        reason={c.reason}
                        disabled={USER_STATUSES.has(c.status)}
                        onChange={(r) => changeReason(c.order_id, r)}
                      />
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-content-secondary">
                      {money(c.claimable)}
                      {c.coverage_cap != null && (c.recoverable_value ?? 0) > c.coverage_cap && (
                        <div className="text-xs text-content-faint" title="Capped by coverage limit">
                          of {money(c.recoverable_value)}
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-2 text-content-tertiary">{c.ship_date ?? "—"}</td>
                    <td className="px-3 py-2">
                      <div className="text-content-secondary">{c.deadline ?? "—"}</div>
                      {c.status === "too_early" ? (
                        <div className="text-xs text-content-faint">can file {c.window_open ?? "—"}</div>
                      ) : (
                        showDays &&
                        c.days_left !== null && (
                          <div className={`text-xs ${deadlineTone(c.days_left)}`}>
                            {c.days_left < 0 ? `${-c.days_left}d overdue` : `${c.days_left}d left`}
                          </div>
                        )
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <span className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium ${badge.cls}`}>
                        {badge.label}
                      </span>
                      {c.status === "paid" && c.payout_amount != null && (
                        <div className="mt-0.5 text-xs text-emerald-300">{money(c.payout_amount)}</div>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <RowActions
                        claim={c}
                        onStatus={(s) => changeStatus(c.order_id, s)}
                        onPaid={() => setPayoutFor(c)}
                        onPacket={() => openPacket(c.order_id)}
                        onAutofill={() => autofill(c)}
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {packet && <PacketModal packet={packet} onClose={() => setPacket(null)} />}
      {payoutFor && (
        <PayoutModal
          claim={payoutFor}
          onClose={() => setPayoutFor(null)}
          onConfirm={(amount) => {
            const id = payoutFor.order_id;
            setPayoutFor(null);
            changeStatus(id, "paid", amount);
          }}
        />
      )}
      <Toast toast={toast} />
    </div>
  );
}
