import Select, { type SelectOption } from "@/components/ui/Select";
import { Calendar, Check, DollarSign, Filter, Layers, RefreshCw, Search, X } from "lucide-react";

interface ReviewTableToolbarProps {
  tableSearch: string;
  setTableSearch: (v: string) => void;
  filterReview: boolean;
  setFilterReview: (v: boolean) => void;
  filterCardBack: boolean;
  setFilterCardBack: (v: boolean) => void;
  cardBackCount: number;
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
  selectedCount: number;
  showSchedulePanel: boolean;
  setShowSchedulePanel: (v: boolean) => void;
  identifiedCount: number;
  ebayConnected: boolean | null;
}

export function ReviewTableToolbar({
  tableSearch,
  setTableSearch,
  filterReview,
  setFilterReview,
  filterCardBack,
  setFilterCardBack,
  cardBackCount,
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
  selectedCount,
  showSchedulePanel,
  setShowSchedulePanel,
  identifiedCount,
  ebayConnected,
}: ReviewTableToolbarProps) {
  return (
    <div className="mb-3 flex flex-wrap items-center gap-1.5 rounded-lg border border-border bg-surface/90 px-2 py-1.5 backdrop-blur-sm md:gap-1">
      <div className="relative w-full md:w-auto">
        <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-content-muted" />
        <input
          type="text"
          value={tableSearch}
          onChange={(e) => setTableSearch(e.target.value)}
          placeholder="Filter by name or set..."
          className="input-field w-full py-2 pl-8 pr-8 text-sm md:w-48 md:py-1.5 md:text-xs"
        />
        {tableSearch && (
          <button
            onClick={() => setTableSearch("")}
            className="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-content-faint hover:text-content-muted"
          >
            <X size={14} />
          </button>
        )}
      </div>

      <button
        onClick={() => setFilterReview(!filterReview)}
        className={`btn-ghost min-h-[36px] text-xs md:min-h-0 ${filterReview ? "bg-yellow-500/10 text-yellow-600 dark:text-yellow-400" : ""}`}
        title={filterReview ? "Show All" : "Set Mismatch"}
      >
        <Filter size={13} />
        <span className="hidden md:inline">{filterReview ? "Show All" : "Set Mismatch"}</span>
      </button>

      {/* Only offered when there is something to filter to — a card back is a
          scanning accident, not a state most sessions are ever in. */}
      {cardBackCount > 0 && (
        <button
          onClick={() => setFilterCardBack(!filterCardBack)}
          className={`btn-ghost min-h-[36px] text-xs md:min-h-0 ${filterCardBack ? "bg-orange-500/10 text-orange-600 dark:text-orange-400" : ""}`}
          title={filterCardBack ? "Show All" : `${cardBackCount} scanned back-side up — flip them`}
        >
          <Layers size={13} />
          <span className="hidden md:inline">{filterCardBack ? "Show All" : `Card Backs (${cardBackCount})`}</span>
        </button>
      )}

      <Select
        options={setOptions}
        value={filterSet}
        onChange={setFilterSet}
        placeholder="Set..."
        isSearchable
        isClearable
        compact
        className="hidden w-44 md:block"
      />

      <Select
        options={finishFilterOptions}
        value={filterFinish}
        onChange={setFilterFinish}
        placeholder="Finish..."
        isSearchable={false}
        isClearable
        compact
        className="hidden w-36 md:block"
      />

      <button
        onClick={() =>
          setFilterPublished(
            filterPublished === "all" ? "unpublished" : filterPublished === "unpublished" ? "published" : "all"
          )
        }
        className={`btn-ghost min-h-[36px] text-xs md:min-h-0 ${filterPublished !== "all" ? "bg-green-500/10 text-green-600 dark:text-green-400" : ""}`}
        title={
          filterPublished === "all"
            ? "Published"
            : filterPublished === "published"
              ? "Published Only"
              : "Unpublished Only"
        }
      >
        <Check size={13} />
        <span className="hidden md:inline">
          {filterPublished === "all"
            ? "Published"
            : filterPublished === "published"
              ? "Published Only"
              : "Unpublished Only"}
        </span>
      </button>

      <button
        onClick={fetchAllEbayPrices}
        className="btn-ghost min-h-[36px] text-xs md:min-h-0"
        title="Fetch eBay Prices"
      >
        <DollarSign size={13} />
        <span className="hidden md:inline">Fetch eBay Prices</span>
      </button>

      <button
        onClick={refreshTcgPrices}
        disabled={isRefreshingTcgPrices}
        className="btn-ghost min-h-[36px] text-xs disabled:opacity-50 md:min-h-0"
        title={selectedCount > 0 ? "Refresh TCG prices for selected cards" : "Refresh TCG prices for all cards"}
      >
        <RefreshCw size={13} className={isRefreshingTcgPrices ? "animate-spin" : ""} />
        <span className="hidden md:inline">{isRefreshingTcgPrices ? "Refreshing..." : "Refresh TCG Prices"}</span>
      </button>

      <div className="ml-auto flex items-center gap-1.5">
        <button
          onClick={() => setShowSchedulePanel(!showSchedulePanel)}
          disabled={identifiedCount === 0 || ebayConnected === false}
          className={`btn-ghost min-h-[36px] text-xs md:min-h-0 ${showSchedulePanel ? "bg-accent/10 text-accent" : ""}`}
          title={ebayConnected === false ? "Connect eBay account first" : "Schedule eBay uploads"}
        >
          <Calendar size={13} />
          <span className="hidden sm:inline">Schedule</span>
        </button>
      </div>
    </div>
  );
}
