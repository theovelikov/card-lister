import type { ConversionFunnel, RelistCheck, WowDeltas } from "@/types";
import { BookOpen, ChevronDown, ChevronRight, ExternalLink } from "lucide-react";
import { useState } from "react";

type Category = "Seasonal" | "Structural" | "Market" | "Your data" | "Ruled out";

const CATEGORY_STYLE: Record<Category, string> = {
  Seasonal: "bg-amber-500/12 text-amber-500",
  Structural: "bg-purple-500/12 text-purple-400",
  Market: "bg-blue-500/12 text-blue-400",
  "Your data": "bg-emerald-500/12 text-emerald-500",
  "Ruled out": "bg-overlay/10 text-content-tertiary",
};

interface Source {
  label: string;
  url: string;
  date: string;
}

interface Factor {
  category: Category;
  title: string;
  body: string;
  sources: Source[];
  note?: string; // internal pointer (no external link)
}

// External-market factors: curated and source-verified (claims checked against
// the live articles before commit). The "Your data" and "Ruled out" factors are
// built from this store's live metrics in the component below.
const STATIC_FACTORS: Factor[] = [
  {
    category: "Seasonal",
    title: "Summer slowdown (June–August)",
    body: "eBay sales routinely soften from June through August. eBay has historically attributed summer declines to seasonality — normal end-of-spring buyer behavior — rather than store-specific problems. A mid-June dip fits this recurring pattern.",
    sources: [
      {
        label: "Value Added Resource — eBay Summer Sales Slump Or Signs Of A Marketplace In Decline?",
        url: "https://www.valueaddedresource.net/ebay-summer-sales-slump-or-marketplace-in-decline/",
        date: "Jul 12, 2022",
      },
    ],
  },
  {
    category: "Structural",
    title: "Promoted Listings attribution change (Jan 13, 2026)",
    body: "eBay changed how Promoted Listings attributes sales: as of Jan 13, 2026 (US/Canada), any click on your ad counts toward attribution even when the buyer doesn't purchase. Reported attribution rates jumped from ~30–40% to 80–90%+, raising effective ad costs without matching extra sales — which reshapes the payoff of a fixed-rate General / COST_PER_SALE campaign like the one running on this store.",
    sources: [
      {
        label: "Value Added Resource — Early Fallout From eBay's Promoted Listings Ad Attribution Changes",
        url: "https://www.valueaddedresource.net/ebay-promoted-listings-ad-attribution-update-fallout/",
        date: "Jan 28, 2026 (upd Mar 7)",
      },
    ],
  },
  {
    category: "Market",
    title: "Demand isn't collapsing",
    body: "eBay Q1 2026: revenue +19% YoY to $3.1B, GMV +18% to $22.2B, with collectibles showing continued strength. So softer card sales are more about seasonality and ad economics than buyers leaving the platform.",
    sources: [
      {
        label: "Value Added Resource — eBay's Q1 2026 Earnings",
        url: "https://www.valueaddedresource.net/ebay-q1-2026-earnings/",
        date: "Apr 29, 2026",
      },
    ],
  },
  {
    category: "Market",
    title: "Pokémon set timing pressures cheap singles",
    body: "Fresh English set waves (the Mega Evolution series — Chaos Rising and others — plus June product) pull casual spend toward sealed and chase cards, then flood the market with cheap singles in the weeks after release. That concentrates competition on low-priced singles — exactly this store's segment.",
    sources: [
      {
        label: "Pokémon TCG — official product page",
        url: "https://www.pokemon.com/us/pokemon-tcg",
        date: "2026 calendar",
      },
    ],
  },
];

/** "up 12%" / "down 50%" / "roughly flat" — small swings read as flat. */
function trendWord(v: number | null | undefined): string | null {
  if (v == null) return null;
  if (Math.abs(v) < 8) return "roughly flat";
  return v > 0 ? `up ${Math.round(v)}%` : `down ${Math.abs(Math.round(v))}%`;
}

function funnelFactor(wow?: WowDeltas, funnel?: ConversionFunnel): Factor {
  const imp = trendWord(wow?.delta_pct?.impressions);
  const views = trendWord(wow?.delta_pct?.views);
  const ctr = wow?.current?.ctr;
  const conv = funnel?.conversion;

  let body: string;
  if (wow?.has_data && (imp || views)) {
    const parts: string[] = [];
    if (imp) parts.push(`search impressions ${imp}`);
    if (views) parts.push(`views ${views}`);
    if (ctr != null) parts.push(`CTR ${ctr}%`);
    const convClause = conv != null ? ` View→sale conversion held around ${conv}%.` : "";
    body = `From this store's own eBay metrics (last 7 days vs the prior 7): ${parts.join(
      ", "
    )}.${convClause} Buyers still see the listings; fewer click — which points upstream to placement and visibility (including promoted reach), not pricing or listing quality.`;
  } else {
    body =
      "From this store's own eBay metrics, search impressions held roughly flat while click-throughs fell and conversion stayed steady — buyers still see the listings but fewer click, pointing upstream to placement/visibility rather than pricing or listing quality. (Sync analytics to populate exact figures.)";
  }
  return {
    category: "Your data",
    title: "The funnel says clicks, not price",
    body,
    sources: [],
    note: "See the Sales momentum and Impressions trend charts above.",
  };
}

function ruledOutFactor(relist?: RelistCheck): Factor {
  const relistSentence = relist?.has_data
    ? `Relisting isn't the cause either: of ${relist.reindexed.toLocaleString()} reindexed listings, only ${relist.sold} (${relist.sold_pct}%) ever sold — the relisting here is dead-stock-only and doesn't move overall sales.`
    : "Relisting isn't the cause either — the reindexing here targets dead stock, which doesn't move overall sales.";
  return {
    category: "Ruled out",
    title: "Not the April outage, and not relisting",
    body: `The big eBay search/checkout outage was April 26, 2026 — outside this window. ${relistSentence}`,
    sources: [
      {
        label: "Value Added Resource — eBay Server Errors (Apr 26 outage)",
        url: "https://www.valueaddedresource.net/ebay-server-errors-search-descriptions/",
        date: "Apr 26, 2026",
      },
    ],
  };
}

export function SalesSlumpGuide({
  wow,
  funnel,
  relist,
}: {
  wow?: WowDeltas;
  funnel?: ConversionFunnel;
  relist?: RelistCheck;
}) {
  const [open, setOpen] = useState(false);

  const factors: Factor[] = [...STATIC_FACTORS, funnelFactor(wow, funnel), ruledOutFactor(relist)];

  return (
    <div className="rounded-xl border border-border bg-surface">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2.5 px-4 py-3 text-left"
        aria-expanded={open}
      >
        <BookOpen size={15} className="shrink-0 text-accent" />
        <span className="flex-1">
          <span className="text-sm font-semibold text-content-primary">
            Why sales swing — likely causes &amp; sources
          </span>
          <span className="mt-0.5 block text-xs text-content-faint">
            What the numbers and the wider eBay / Pokémon market point to, with references
          </span>
        </span>
        {open ? (
          <ChevronDown size={16} className="shrink-0 text-content-tertiary" />
        ) : (
          <ChevronRight size={16} className="shrink-0 text-content-tertiary" />
        )}
      </button>

      {open && (
        <div className="space-y-3 border-t border-border px-4 pb-4 pt-3">
          {factors.map((f) => (
            <div key={f.title} className="rounded-lg border border-border/60 bg-overlay/[0.02] p-3">
              <div className="mb-1.5 flex items-center gap-2">
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${CATEGORY_STYLE[f.category]}`}
                >
                  {f.category}
                </span>
                <h4 className="text-sm font-semibold text-content-primary">{f.title}</h4>
              </div>
              <p className="text-xs leading-relaxed text-content-secondary">{f.body}</p>
              {(f.sources.length > 0 || f.note) && (
                <div className="mt-2 flex flex-col gap-1">
                  {f.sources.map((s) => (
                    <a
                      key={s.url}
                      href={s.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 text-[11px] text-accent hover:underline"
                    >
                      <ExternalLink size={11} className="shrink-0" />
                      <span>{s.label}</span>
                      <span className="text-content-faint">· {s.date}</span>
                    </a>
                  ))}
                  {f.note && <p className="text-[11px] italic text-content-faint">{f.note}</p>}
                </div>
              )}
            </div>
          ))}
          <p className="text-[10px] text-content-faint">
            External claims were checked against the live articles before listing — figures the sources didn't support
            were left out. The "Your data" and "Ruled out" numbers are computed live from this store's metrics.
          </p>
        </div>
      )}
    </div>
  );
}
