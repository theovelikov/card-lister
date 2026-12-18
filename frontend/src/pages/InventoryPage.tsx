import { CombineDuplicatesView } from "@/components/inventory/CombineDuplicatesView";
import { EbayListingsView } from "@/components/inventory/EbayListingsView";
import { ListingCreditsView } from "@/components/inventory/ListingCreditsView";
import { ListingHealthView } from "@/components/inventory/ListingHealthView";
import { LocalInventoryView } from "@/components/inventory/LocalInventoryView";
import { OrdersView } from "@/components/inventory/OrdersView";
import { PerformanceView } from "@/components/inventory/PerformanceView";
import { ShipCoverClaimsView } from "@/components/inventory/ShipCoverClaimsView";
import { LazyTab } from "@/components/LazyTab";
import { PageTabs, type PageTabItem } from "@/components/PageTabs";
import { useAppInfo } from "@/hooks/useAppInfo";
import { getCombinableGroups } from "@/lib/api";
import { MARKETPLACE_SITES } from "@/lib/constants";
import { visibleForMode } from "@/lib/devMode";
import {
  Boxes,
  CircleDollarSign,
  Combine,
  ExternalLink,
  HeartPulse,
  Package,
  Store,
  TrendingUp,
  Umbrella,
} from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

type PageTab =
  | "ebay"
  | "local"
  | "combine"
  | "orders"
  | "listing-credits"
  | "listing-health"
  | "performance"
  | "claims";

// ---------------------------------------------------------------------------
// Tabs config
// ---------------------------------------------------------------------------

const TABS: PageTabItem<PageTab>[] = [
  { key: "orders", label: "Orders", icon: Package },
  { key: "local", label: "Local Inventory", icon: Boxes },
  { key: "ebay", label: "eBay Listings", icon: Store },
  { key: "listing-credits", label: "Listing Credits", icon: CircleDollarSign, devOnly: true },
  { key: "combine", label: "Combine Duplicates", icon: Combine },
  { key: "listing-health", label: "Listing Health", icon: HeartPulse },
  { key: "performance", label: "Performance", icon: TrendingUp },
  { key: "claims", label: "ShipCover Claims", icon: Umbrella, devOnly: true },
];

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function InventoryPage() {
  const [params, setParams] = useSearchParams();
  const { devMode } = useAppInfo();
  const modeTabs = visibleForMode(TABS, devMode);
  const tab = modeTabs.find((t) => t.key === params.get("tab"))?.key ?? "orders";
  const [dupCount, setDupCount] = useState<number | null>(null);

  const setTab = (key: PageTab) => setParams({ tab: key }, { replace: true });

  useEffect(() => {
    getCombinableGroups()
      .then((data) => setDupCount((data.total_groups ?? 0) + (data.total_fuzzy_groups ?? 0)))
      .catch(() => setDupCount(0));
  }, []);

  const visibleTabs = modeTabs
    .filter((t) => {
      if (t.key === "combine") return dupCount !== null && dupCount > 0;
      return true;
    })
    .map((t) => {
      if (t.key !== "combine" || dupCount == null || dupCount <= 0) return t;
      return {
        ...t,
        badge: (
          <span className="rounded-full bg-yellow-500/15 px-1.5 py-0.5 font-mono text-[10px] text-yellow-500">
            {dupCount}
          </span>
        ),
      };
    });

  return (
    <div className="mx-auto max-w-[90rem] px-3 py-2 md:px-6 md:py-4">
      <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-2 md:mb-4">
        <h1 className="hidden text-xl font-bold tracking-tight text-content-primary md:block">Inventory</h1>
        <div className="min-w-0 flex-1 md:flex-none">
          <PageTabs tabs={visibleTabs} active={tab} onChange={setTab} />
        </div>
        {/* Icon-only next to the section picker on a phone — this used to be the
            one action in the app's top bar, which no longer exists. */}
        <a
          href={MARKETPLACE_SITES.ebay}
          target="_blank"
          rel="noopener noreferrer"
          aria-label="Open eBay"
          className="ml-auto flex h-10 flex-shrink-0 items-center gap-1.5 rounded-xl bg-overlay/[0.06] px-3 text-sm font-medium text-content-primary transition-colors hover:bg-overlay/[0.1] md:h-auto md:rounded-md md:px-2.5 md:py-1.5"
        >
          <ExternalLink size={15} />
          <span className="hidden md:inline">Open eBay</span>
        </a>
      </div>

      <LazyTab active={tab === "local"}>
        <LocalInventoryView visible={tab === "local"} />
      </LazyTab>
      <LazyTab active={tab === "ebay"}>
        <EbayListingsView visible={tab === "ebay"} />
      </LazyTab>
      <LazyTab active={tab === "combine"}>
        <CombineDuplicatesView visible={tab === "combine"} onCountChange={setDupCount} />
      </LazyTab>
      <LazyTab active={tab === "orders"}>
        <OrdersView visible={tab === "orders"} />
      </LazyTab>
      <LazyTab active={tab === "listing-health"}>
        <ListingHealthView visible={tab === "listing-health"} />
      </LazyTab>
      <LazyTab active={tab === "listing-credits"}>
        <ListingCreditsView visible={tab === "listing-credits"} />
      </LazyTab>
      <LazyTab active={tab === "performance"}>
        <PerformanceView visible={tab === "performance"} />
      </LazyTab>
      <LazyTab active={tab === "claims"}>
        <ShipCoverClaimsView visible={tab === "claims"} />
      </LazyTab>
    </div>
  );
}
