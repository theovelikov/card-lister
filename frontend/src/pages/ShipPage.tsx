import { OrdersView } from "@/components/inventory/OrdersView";
import { LazyTab } from "@/components/LazyTab";
import TcgplayerPullSheetView from "@/components/tcgplayer/TcgplayerPullSheetView";
import { MARKETPLACE_SITES } from "@/lib/constants";
import { ExternalLink } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

/**
 * Everything waiting to go out the door, both marketplaces, one screen.
 *
 * Fulfilment was split across two top-level sections — eBay orders under
 * /inventory?tab=orders and TCG pull sheets under /tcgplayer?tab=pullsheets —
 * so packing a day's sales meant leaving one section, opening a drawer, and
 * finding a tab in a horizontally-scrolled strip in the other. The two queues
 * stay separate underneath (different marketplaces, different data, different
 * ship flows); this only puts them a thumb-width apart.
 */
type Channel = "ebay" | "tcgplayer";

const CHANNELS: { key: Channel; label: string; site: string; activeClass: string }[] = [
  { key: "ebay", label: "eBay", site: MARKETPLACE_SITES.ebay, activeClass: "bg-blue-500/15 text-blue-400" },
  {
    key: "tcgplayer",
    label: "TCGplayer",
    site: MARKETPLACE_SITES.tcgplayer,
    activeClass: "bg-purple-500/15 text-purple-400",
  },
];

export default function ShipPage() {
  const [params, setParams] = useSearchParams();
  const channel: Channel = params.get("channel") === "tcgplayer" ? "tcgplayer" : "ebay";
  const [, setInvRefresh] = useState(0);

  const active = CHANNELS.find((c) => c.key === channel) ?? CHANNELS[0];

  const segmented = (
    <div
      role="tablist"
      aria-label="Marketplace"
      className="flex flex-1 gap-0.5 rounded-xl border border-overlay/[0.06] bg-overlay/[0.02] p-1"
    >
      {CHANNELS.map(({ key, label, activeClass }) => {
        const isActive = key === channel;
        return (
          <button
            key={key}
            role="tab"
            aria-selected={isActive}
            onClick={() => setParams({ channel: key }, { replace: true })}
            className={`min-h-9 flex-1 rounded-lg px-3 text-sm font-medium transition-colors ${
              isActive ? `${activeClass} shadow-sm` : "text-content-tertiary"
            }`}
          >
            {label}
          </button>
        );
      })}
    </div>
  );

  return (
    <div className="mx-auto max-w-[90rem] px-3 py-2 md:px-6 md:py-6">
      <div className="mb-3 flex items-center gap-2 md:gap-3">
        <h1 className="hidden text-xl font-bold tracking-tight text-content-primary md:block">Ship</h1>
        {segmented}
        {/* The phone used to reach the marketplace from the app's top bar; that
            bar is gone, so the link rides along with the channel it opens. */}
        <a
          href={active.site}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`Open ${active.label}`}
          className="flex h-10 flex-shrink-0 items-center gap-1.5 rounded-xl bg-overlay/[0.06] px-3 text-sm font-medium text-content-primary transition-colors hover:bg-overlay/[0.1] md:h-auto md:rounded-md md:px-2.5 md:py-1.5"
        >
          <ExternalLink size={15} />
          <span className="hidden md:inline">Open {active.label}</span>
        </a>
      </div>

      <LazyTab active={channel === "ebay"}>
        <OrdersView visible={channel === "ebay"} />
      </LazyTab>
      <LazyTab active={channel === "tcgplayer"}>
        <TcgplayerPullSheetView onInventoryChange={() => setInvRefresh((k) => k + 1)} />
      </LazyTab>
    </div>
  );
}
