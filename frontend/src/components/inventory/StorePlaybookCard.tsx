import { ChevronDown, ChevronRight, Sparkles } from "lucide-react";
import { useState } from "react";

/** Account-level levers that don't show up per-listing — the store-wide moves
 * that lift Best Match visibility and sell-through. Static, research-derived;
 * see docs/ebay-sell-through-playbook.md. */
const LEVERS: { title: string; detail: string }[] = [
  {
    title: "Chase Top Rated Plus",
    detail:
      "Free 30-day returns + same/1-day handling unlocks the TRP seal, a Best Match boost, and a 10% final-value-fee discount. Biggest store-wide visibility lever.",
  },
  {
    title: "Free shipping, combined for lots",
    detail: "Free shipping is a positive Cassini signal; combined shipping on lots lifts average order value.",
  },
  {
    title: "Promoted Listings (General)",
    detail:
      "Cost-per-sale — you only pay when a promoted item sells. Low-risk way to buy impressions for good listings that just aren't being seen. Reserve Priority (cost-per-click) for high-margin/graded singles.",
  },
  {
    title: "Good 'Til Cancelled + Sell Similar",
    detail:
      "GTC auto-renews and keeps sales history (helps rank). Never end-and-relist — Cassini punishes it. For dead listings use Sell Similar to earn a fresh ranking boost.",
  },
  {
    title: "Send Offers to watchers",
    detail: "5–15% off the most-recent interested buyers is the single best nudge for listings sitting with watchers.",
  },
];

export function StorePlaybookCard() {
  const [open, setOpen] = useState(false);

  return (
    <div className="rounded-xl border border-border bg-surface">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-4 py-3 text-left"
        aria-expanded={open}
      >
        <Sparkles size={15} className="text-accent" />
        <span className="text-sm font-semibold text-content-primary">Store growth playbook</span>
        <span className="text-xs text-content-faint">account-level levers to lift sell-through</span>
        <span className="ml-auto text-content-faint">
          {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        </span>
      </button>
      {open && (
        <div className="grid gap-3 border-t border-border px-4 py-3 sm:grid-cols-2">
          {LEVERS.map((l) => (
            <div key={l.title} className="rounded-lg bg-elevated/40 p-3">
              <p className="text-xs font-semibold text-content-primary">{l.title}</p>
              <p className="mt-1 text-[11px] leading-relaxed text-content-muted">{l.detail}</p>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
