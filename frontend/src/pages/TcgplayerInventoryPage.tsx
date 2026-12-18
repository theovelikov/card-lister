import { LazyTab } from "@/components/LazyTab";
import { PageTabs, type PageTabItem } from "@/components/PageTabs";
import TcgplayerChurnView from "@/components/tcgplayer/TcgplayerChurnView";
import TcgplayerExportHistoryView from "@/components/tcgplayer/TcgplayerExportHistoryView";
import TcgplayerInventoryView from "@/components/tcgplayer/TcgplayerInventoryView";
import TcgplayerPullSheetView from "@/components/tcgplayer/TcgplayerPullSheetView";
import { MARKETPLACE_SITES } from "@/lib/constants";
import { Boxes, ClipboardList, ExternalLink, FileClock, Recycle } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

type PageTab = "inventory" | "churn" | "exports" | "pullsheets";

const TABS: PageTabItem<PageTab>[] = [
  { key: "pullsheets", label: "Orders", icon: ClipboardList },
  { key: "inventory", label: "Inventory", icon: Boxes },
  { key: "churn", label: "Churn", icon: Recycle },
  { key: "exports", label: "Export History", icon: FileClock },
];

export default function TcgplayerInventoryPage() {
  const [params, setParams] = useSearchParams();
  const [invRefresh, setInvRefresh] = useState(0);
  const [inventorySections, setInventorySections] = useState<string[] | undefined>(undefined);
  const tab = TABS.find((t) => t.key === params.get("tab"))?.key ?? "pullsheets";

  const setTab = (key: PageTab) => setParams({ tab: key }, { replace: true });

  const bumpInventory = () => setInvRefresh((k) => k + 1);

  // Drill down from the Churn tab: filter the Inventory tab to the given sections and switch to it.
  const onViewSections = (sections: string[]) => {
    setInventorySections(sections);
    setTab("inventory");
  };

  return (
    <div className="mx-auto max-w-[90rem] px-3 py-2 md:px-6 md:py-8">
      <div className="mb-3 flex flex-col gap-3 md:mb-6">
        <div className="hidden items-center justify-between gap-4 md:flex">
          <h1 className="text-2xl font-bold tracking-tight text-content-primary">TCGPlayer</h1>
          <a
            href={MARKETPLACE_SITES.tcgplayer}
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1.5 rounded-md bg-overlay/[0.06] px-2.5 py-1.5 text-sm font-medium text-content-primary transition-colors hover:bg-overlay/[0.1]"
          >
            <ExternalLink size={14} />
            Open TCGplayer
          </a>
        </div>
        {/* Phone: section picker plus the marketplace link that used to live in
            the app's top bar. */}
        <div className="flex items-center gap-2">
          <div className="min-w-0 flex-1 md:flex-none">
            <PageTabs tabs={TABS} active={tab} onChange={setTab} activeClass="bg-purple-500/15 text-purple-400" />
          </div>
          <a
            href={MARKETPLACE_SITES.tcgplayer}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Open TCGplayer"
            className="flex h-10 flex-shrink-0 items-center justify-center rounded-xl bg-overlay/[0.06] px-3 text-content-primary transition-colors active:bg-overlay/[0.1] md:hidden"
          >
            <ExternalLink size={15} />
          </a>
        </div>
      </div>

      <LazyTab active={tab === "inventory"}>
        <TcgplayerInventoryView refreshKey={invRefresh} initialSections={inventorySections} />
      </LazyTab>
      <LazyTab active={tab === "churn"}>
        <TcgplayerChurnView onViewSections={onViewSections} onInventoryChange={bumpInventory} />
      </LazyTab>
      <LazyTab active={tab === "exports"}>
        <TcgplayerExportHistoryView />
      </LazyTab>
      <LazyTab active={tab === "pullsheets"}>
        <TcgplayerPullSheetView onInventoryChange={bumpInventory} />
      </LazyTab>
    </div>
  );
}
