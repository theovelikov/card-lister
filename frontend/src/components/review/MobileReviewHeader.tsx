import { Modal } from "@/components/ui/Modal";
import type { SelectOption } from "@/components/ui/Select";
import Select from "@/components/ui/Select";
import { Sheet, SheetRow } from "@/components/ui/Sheet";
import ModelTrainingPanel from "@/components/watcher/ModelTrainingPanel";
import type { Action } from "@/hooks/useAppState";
import type { CsvExportPlatform, EbayExportSettings } from "@/types";
import {
  AlertTriangle,
  Brain,
  Calendar,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  DollarSign,
  Download,
  Filter,
  Images,
  Layers,
  Link2,
  Loader2,
  MoreVertical,
  Pencil,
  RefreshCw,
  Search,
  Upload,
  X,
} from "lucide-react";
import { useState } from "react";

/**
 * The Review page's mobile chrome, in two rows instead of five.
 *
 * On a phone this page used to open with a session header, a stats/export
 * panel, a filter toolbar and a bulk-action strip stacked on top of each other
 * — around 565 CSS px, more than half the screen, before the first card. All of
 * it was desktop layout surviving at 390px.
 *
 * What's left on screen is what you can't work without: which session you're
 * in, how much is in it, and Publish. Session switching and renaming, the CSV
 * exports, model training, the filters and the price refreshes all still exist
 * — one tap away in the two sheets below, where they cost no vertical space
 * until they're wanted.
 */
interface MobileReviewHeaderProps {
  sessionName: string | null;
  game: string;
  onRename: (name: string) => void;
  prevId: string | null;
  nextId: string | null;
  onNavigateSession: (id: string) => void;

  identifiedCount: number;
  needsReviewCount: number;
  cardBackCount: number;
  wearCount: number;
  listingsCount: number;
  selectedCount: number;
  totalMarketValue: number;
  totalListedValue: number;

  isExporting: boolean;
  exportingPlatform: CsvExportPlatform | null;
  isPublishing: boolean;
  ebayConnected: boolean | null;
  settings: EbayExportSettings;
  /** Publish the matched card's catalog art instead of this session's scans. */
  useCatalogImages: boolean;
  onDownloadCsv: (platform: CsvExportPlatform) => void;
  onPublish: () => void;
  onUseCatalogImagesChange: (value: boolean) => void;
  onNavigateSettings: () => void;

  tableSearch: string;
  setTableSearch: (v: string) => void;
  filterReview: boolean;
  setFilterReview: (v: boolean) => void;
  filterCardBack: boolean;
  setFilterCardBack: (v: boolean) => void;
  filterPublished: "all" | "published" | "unpublished";
  setFilterPublished: (v: "all" | "published" | "unpublished") => void;
  filterSet: string | null;
  setFilterSet: (v: string | null) => void;
  filterFinish: string | null;
  setFilterFinish: (v: string | null) => void;
  setOptions: SelectOption[];
  finishFilterOptions: SelectOption[];
  fetchAllEbayPrices: () => void;
  refreshTcgPrices: () => void;
  isRefreshingTcgPrices: boolean;
  showSchedulePanel: boolean;
  setShowSchedulePanel: (v: boolean) => void;
  trainingPct: number | null;
  dispatch: React.Dispatch<Action>;
}

export function MobileReviewHeader(props: MobileReviewHeaderProps) {
  const {
    sessionName,
    game,
    onRename,
    prevId,
    nextId,
    onNavigateSession,
    identifiedCount,
    needsReviewCount,
    cardBackCount,
    wearCount,
    listingsCount,
    selectedCount,
    totalMarketValue,
    totalListedValue,
    isExporting,
    exportingPlatform,
    isPublishing,
    ebayConnected,
    settings,
    useCatalogImages,
    onDownloadCsv,
    onPublish,
    onUseCatalogImagesChange,
    onNavigateSettings,
    tableSearch,
    setTableSearch,
    filterReview,
    setFilterReview,
    filterCardBack,
    setFilterCardBack,
    filterPublished,
    setFilterPublished,
    filterSet,
    setFilterSet,
    filterFinish,
    setFilterFinish,
    setOptions,
    finishFilterOptions,
    fetchAllEbayPrices,
    refreshTcgPrices,
    isRefreshingTcgPrices,
    showSchedulePanel,
    setShowSchedulePanel,
    trainingPct,
  } = props;

  const [menuOpen, setMenuOpen] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [searching, setSearching] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [draft, setDraft] = useState("");
  const [showTraining, setShowTraining] = useState(false);

  const missingPolicies: string[] = [];
  if (!settings.fulfillment_policy_id) missingPolicies.push("Shipping");
  if (!settings.payment_policy_id) missingPolicies.push("Payment");
  if (!settings.return_policy_id) missingPolicies.push("Return");
  if (!settings.merchant_location_key) missingPolicies.push("Location");
  const policiesConfigured = missingPolicies.length === 0;

  const activeFilters =
    (filterReview ? 1 : 0) +
    (filterCardBack ? 1 : 0) +
    (filterPublished !== "all" ? 1 : 0) +
    (filterSet ? 1 : 0) +
    (filterFinish ? 1 : 0);

  const scope = selectedCount > 0 ? `${selectedCount} selected` : `${listingsCount} cards`;

  const publishButton = () => {
    if (ebayConnected === false || !policiesConfigured) {
      return (
        <button
          onClick={onNavigateSettings}
          className="flex h-9 items-center gap-1 rounded-lg bg-yellow-500/15 px-2.5 text-xs font-semibold text-yellow-600 dark:text-yellow-400"
          aria-label={
            ebayConnected === false ? "Connect eBay account" : `Missing policies: ${missingPolicies.join(", ")}`
          }
        >
          {ebayConnected === false ? <Link2 size={14} /> : <AlertTriangle size={14} />}
          Setup
        </button>
      );
    }
    return (
      <button
        onClick={onPublish}
        disabled={isPublishing || listingsCount === 0}
        className="flex h-9 items-center gap-1.5 rounded-lg px-3 text-xs font-semibold text-white disabled:opacity-50"
        style={{ backgroundColor: "#0064D2" }}
        aria-label={`Publish ${scope} to eBay`}
      >
        {isPublishing ? <Loader2 size={14} className="animate-spin" /> : <Upload size={14} />}
        Publish
      </button>
    );
  };

  return (
    <>
      {/* Both rows own themselves now — the app's mobile top bar is gone, so the
          session name and Publish sit in the page and stick to the top of the
          scroller with the stats. ~74px total, where the shell bar plus this row
          used to cost ~145px. */}
      <div className="sticky top-0 z-20 -mx-3 mb-2 border-b border-overlay/[0.06] bg-page/95 px-3 backdrop-blur-sm md:hidden">
        <div className="flex items-center gap-1.5 pt-1.5">
          <button
            onClick={() => setMenuOpen(true)}
            className="flex min-w-0 flex-1 items-center gap-1 py-1 text-left"
            aria-label="Session menu"
          >
            <span className="truncate text-base font-semibold text-content-primary">{sessionName || "Review"}</span>
            <ChevronDown size={15} className="flex-shrink-0 text-content-muted" />
          </button>
          {publishButton()}
          <button
            onClick={() => setMenuOpen(true)}
            aria-label="More actions"
            className="flex h-9 w-8 flex-shrink-0 items-center justify-center rounded-lg text-content-secondary active:bg-overlay/[0.08]"
          >
            <MoreVertical size={19} />
          </button>
        </div>

        {/* The numbers you glance at, plus search and filters. */}
        <div className="flex items-center gap-2 py-1.5">
          {searching ? (
            <div className="relative flex-1">
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-content-muted" />
              <input
                autoFocus
                type="text"
                value={tableSearch}
                onChange={(e) => setTableSearch(e.target.value)}
                placeholder="Name or set..."
                className="input-field h-9 w-full py-0 pl-8 pr-8 text-base"
              />
              <button
                onClick={() => {
                  setTableSearch("");
                  setSearching(false);
                }}
                aria-label="Close search"
                className="absolute right-1 top-1/2 flex h-8 w-8 -translate-y-1/2 items-center justify-center text-content-muted"
              >
                <X size={16} />
              </button>
            </div>
          ) : (
            <>
              <p className="min-w-0 flex-1 truncate text-xs tabular-nums text-content-muted">
                <span className="font-semibold text-content-secondary">{identifiedCount}</span> cards
                <span className="mx-1.5 text-content-faint">·</span>
                <span className="font-mono font-semibold text-accent">${totalListedValue.toFixed(0)}</span>
                <span className="mx-1 text-content-faint">/</span>
                <span className="font-mono text-green-600 dark:text-green-400">${totalMarketValue.toFixed(0)}</span>
                {needsReviewCount > 0 && (
                  <>
                    <span className="mx-1.5 text-content-faint">·</span>
                    <span className="text-yellow-600 dark:text-yellow-400">{needsReviewCount} mismatch</span>
                  </>
                )}
              </p>
              <button
                onClick={() => setSearching(true)}
                aria-label="Search cards"
                className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg text-content-secondary active:bg-overlay/[0.08]"
              >
                <Search size={17} />
              </button>
            </>
          )}
          <button
            onClick={() => setFiltersOpen(true)}
            aria-label="Filters"
            className={`flex h-8 flex-shrink-0 items-center gap-1 rounded-lg px-2 text-xs font-medium ${
              activeFilters > 0 ? "bg-accent/15 text-accent" : "text-content-secondary active:bg-overlay/[0.08]"
            }`}
          >
            <Filter size={16} />
            {activeFilters > 0 && <span className="tabular-nums">{activeFilters}</span>}
          </button>
        </div>
      </div>

      {/* Session + actions sheet */}
      <Sheet open={menuOpen} onClose={() => setMenuOpen(false)} title={sessionName || "Review"}>
        <div className="mb-2 flex items-center gap-2">
          <button
            onClick={() => {
              if (prevId) {
                onNavigateSession(prevId);
                setMenuOpen(false);
              }
            }}
            disabled={!prevId}
            className="flex h-11 flex-1 items-center justify-center gap-1 rounded-lg border border-border text-sm font-medium text-content-secondary disabled:opacity-30"
          >
            <ChevronLeft size={17} /> Previous
          </button>
          <button
            onClick={() => {
              if (nextId) {
                onNavigateSession(nextId);
                setMenuOpen(false);
              }
            }}
            disabled={!nextId}
            className="flex h-11 flex-1 items-center justify-center gap-1 rounded-lg border border-border text-sm font-medium text-content-secondary disabled:opacity-30"
          >
            Next <ChevronRight size={17} />
          </button>
        </div>

        <p className="px-1 pb-2 text-xs text-content-muted">
          {identifiedCount} identified
          {needsReviewCount > 0 && ` · ${needsReviewCount} set mismatch`}
          {cardBackCount > 0 && ` · ${cardBackCount} back-side up`}
          {wearCount > 0 && ` · ${wearCount} with wear`}
        </p>

        {renaming ? (
          <input
            autoFocus
            type="text"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={() => {
              const trimmed = draft.trim();
              if (trimmed) onRename(trimmed);
              setRenaming(false);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.currentTarget.blur();
              if (e.key === "Escape") setRenaming(false);
            }}
            className="input-field mb-1 h-11 w-full text-base"
          />
        ) : (
          <SheetRow
            icon={Pencil}
            label="Rename session"
            onClick={() => {
              setDraft(sessionName || "");
              setRenaming(true);
            }}
          />
        )}

        <SheetRow
          icon={exportingPlatform === (game === "mtg" ? "cardkingdom" : "tcgplayer") ? Loader2 : Download}
          spin={exportingPlatform === (game === "mtg" ? "cardkingdom" : "tcgplayer")}
          label={game === "mtg" ? "Card Kingdom buylist" : "Download TCGplayer CSV"}
          hint={scope}
          disabled={isExporting || listingsCount === 0}
          onClick={() => {
            onDownloadCsv(game === "mtg" ? "cardkingdom" : "tcgplayer");
            setMenuOpen(false);
          }}
        />
        <SheetRow
          icon={exportingPlatform === "ebay" ? Loader2 : Download}
          spin={exportingPlatform === "ebay"}
          label="Download eBay CSV"
          hint={scope}
          disabled={isExporting || listingsCount === 0 || ebayConnected === false}
          onClick={() => {
            onDownloadCsv("ebay");
            setMenuOpen(false);
          }}
        />
        <SheetRow
          icon={Images}
          label="Catalog images"
          hint={useCatalogImages ? "on" : "off"}
          active={useCatalogImages}
          onClick={() => onUseCatalogImagesChange(!useCatalogImages)}
        />
        <SheetRow
          icon={Calendar}
          label="Schedule uploads"
          disabled={identifiedCount === 0 || ebayConnected === false}
          onClick={() => {
            setShowSchedulePanel(!showSchedulePanel);
            setMenuOpen(false);
          }}
        />
        <SheetRow
          icon={trainingPct != null ? Loader2 : Brain}
          spin={trainingPct != null}
          label={trainingPct != null ? `Training ${trainingPct}%` : "Train scan models"}
          onClick={() => {
            setShowTraining(true);
            setMenuOpen(false);
          }}
        />
      </Sheet>

      {/* Filters sheet */}
      <Sheet open={filtersOpen} onClose={() => setFiltersOpen(false)} title="Filters">
        <SheetRow
          icon={Filter}
          label="Set mismatches only"
          active={filterReview}
          onClick={() => setFilterReview(!filterReview)}
        />
        {cardBackCount > 0 && (
          <SheetRow
            icon={Layers}
            label={`Card backs only (${cardBackCount})`}
            active={filterCardBack}
            onClick={() => setFilterCardBack(!filterCardBack)}
          />
        )}
        <SheetRow
          icon={Check}
          label={
            filterPublished === "all"
              ? "Published: all"
              : filterPublished === "published"
                ? "Published only"
                : "Unpublished only"
          }
          active={filterPublished !== "all"}
          onClick={() =>
            setFilterPublished(
              filterPublished === "all" ? "unpublished" : filterPublished === "unpublished" ? "published" : "all"
            )
          }
        />
        <div className="space-y-2 py-2">
          <Select
            options={setOptions}
            value={filterSet}
            onChange={setFilterSet}
            placeholder="Any set"
            isSearchable
            isClearable
          />
          <Select
            options={finishFilterOptions}
            value={filterFinish}
            onChange={setFilterFinish}
            placeholder="Any finish"
            isSearchable={false}
            isClearable
          />
        </div>
        <SheetRow
          icon={DollarSign}
          label="Fetch eBay prices"
          onClick={() => {
            fetchAllEbayPrices();
            setFiltersOpen(false);
          }}
        />
        <SheetRow
          icon={RefreshCw}
          spin={isRefreshingTcgPrices}
          label={isRefreshingTcgPrices ? "Refreshing TCG prices..." : "Refresh TCG prices"}
          hint={selectedCount > 0 ? `${selectedCount} selected` : "all cards"}
          disabled={isRefreshingTcgPrices}
          onClick={() => {
            refreshTcgPrices();
            setFiltersOpen(false);
          }}
        />
      </Sheet>

      {showTraining && (
        <Modal
          onClose={() => setShowTraining(false)}
          closeOnEscape
          panelClassName="max-h-[85dvh] w-full max-w-lg overflow-auto rounded-xl border border-border bg-surface p-5 shadow-xl"
        >
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-base font-semibold text-content-primary">Train scan models</h2>
            <button
              onClick={() => setShowTraining(false)}
              className="rounded p-2 text-content-muted"
              aria-label="Close"
            >
              <X size={18} />
            </button>
          </div>
          <ModelTrainingPanel />
        </Modal>
      )}
    </>
  );
}
