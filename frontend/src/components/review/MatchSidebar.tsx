import type { SelectOption } from "@/components/ui/Select";
import type { MatchSidebarState } from "@/hooks/useMatchSidebar";
import type { Card, CardEntry, EbayListingItem, EbayPriceResult } from "@/types";
import { displayName } from "@/types";
import { ArrowDown, ArrowLeftRight, ArrowUp, FlipHorizontal, Maximize2, Minimize2, RefreshCw, X } from "lucide-react";
import { AlternativeCard } from "./AlternativeCard";
import { EbayListingsInline } from "./EbayListingsInline";
import { MatchImagePair } from "./MatchImagePair";
import { MatchInfo } from "./MatchInfo";
import { SearchPanel } from "./SearchPanel";

export function MatchSidebar({
  sidebar: s,
  sidebarCard,
  sidebarCardId,
  setSidebarCardId,
  visibleCardIds,
  ebay,
  conditionOptions,
  sessionLanguage,
  onUpdateListing,
  onUseEbayPrice,
  fetchEbayPrice,
  fetchingEbay,
  swapMatch,
  selectSearchResult,
  onRescan,
  onFlipSides,
  rescanStatus,
}: {
  sidebar: MatchSidebarState;
  sidebarCard: CardEntry;
  sidebarCardId: string;
  setSidebarCardId: (id: string | null) => void;
  visibleCardIds: string[];
  ebay?: EbayPriceResult;
  conditionOptions: SelectOption[];
  sessionLanguage: string;
  onUpdateListing: (update: Partial<EbayListingItem>) => void;
  onUseEbayPrice: (price: number) => void;
  fetchEbayPrice: (card: CardEntry) => void;
  fetchingEbay: boolean;
  swapMatch: (cardId: string, altIndex: number) => void;
  selectSearchResult: (cardId: string, selectedCard: Card) => void;
  onRescan: () => void;
  onFlipSides: () => void;
  rescanStatus?: "queued" | "active";
}) {
  const result = sidebarCard.result;
  if (!result) return null;
  const hasBack = !!s.backScanImageUrl;
  const isShowingBack = s.showBack && hasBack;
  const activeMatchUrl = isShowingBack ? s.backScanImageUrl : s.matchImageUrl;
  // Back-scan is a single local image (no small variant); only the match gets the
  // progressive small→large treatment.
  const activeMatchLowRes = isShowingBack ? undefined : s.matchImageUrlSmall;
  const activeMatchLoaded = isShowingBack ? s.backScanImageLoaded : s.matchImageLoaded;
  const setActiveMatchLoaded = isShowingBack ? s.setBackScanImageLoaded : s.setMatchImageLoaded;
  const toggleBack = () => s.setShowBack((v) => !v);

  const comparisonAlt = isShowingBack ? "Scan (back)" : displayName(result.top_match.card);
  // Identity of the pair on screen, so neither panel can keep painting the
  // previous one — see PAIR_INVARIANT in ScanImagePanel. The right panel's key
  // also carries which image it is showing, so flipping to the back scan can't
  // leave the match image up under a "Your Scan (Back)" heading.
  //
  // The scan key carries the preview too, because swapping a card's two sides
  // leaves its id alone: keyed on the id only, the element would survive the
  // swap and keep painting the side that was just moved away from.
  const scanKey = `${sidebarCard.id}:${sidebarCard.preview ?? ""}`;
  const comparisonKey = `${sidebarCard.id}:${isShowingBack ? `back:${sidebarCard.backPreview ?? ""}` : "match"}`;

  return (
    <>
      {/* Scrim. Tap-outside dismissal via document mouseup is unreliable on
          iOS, so the sheet gets an explicit one. */}
      <div className="fixed inset-0 z-30 bg-black/40 md:hidden" onClick={() => setSidebarCardId(null)} aria-hidden />
      <div
        ref={s.sidebarRef}
        className="fixed inset-x-0 bottom-0 z-40 flex h-[90dvh] flex-col overflow-hidden rounded-t-2xl border-l border-overlay/[0.07] bg-surface/95 pb-[env(safe-area-inset-bottom)] shadow-dropdown backdrop-blur-xl transition-[width] duration-200 md:inset-x-auto md:right-0 md:top-0 md:h-full md:w-[480px] md:rounded-t-none md:pb-0 md:data-[fullscreen=true]:w-full"
        data-fullscreen={s.sidebarFullscreen}
      >
        {/* Grab handle — the affordance that says "this sheet closes downward".
          Desktop keeps the accent hairline instead. */}
        <button
          onClick={() => setSidebarCardId(null)}
          aria-label="Close match panel"
          className="flex w-full shrink-0 justify-center py-2.5 md:hidden"
        >
          <span className="h-1 w-10 rounded-full bg-content-faint/40" />
        </button>
        <div className="hidden h-0.5 bg-gradient-to-r from-accent to-accent-secondary md:block" />

        {/* Header */}
        <div className="flex items-center justify-between border-b border-border px-4 py-3">
          <div className="flex items-center gap-2">
            <h3 className="text-sm font-semibold text-content-primary">Change Match</h3>
            {visibleCardIds.length > 1 && (
              <span className="rounded bg-accent/20 px-1.5 py-0.5 text-sm font-medium text-accent">
                {visibleCardIds.indexOf(sidebarCardId) + 1}/{visibleCardIds.length}
              </span>
            )}
          </div>
          <div className="flex items-center gap-1">
            <button
              onClick={onRescan}
              disabled={rescanStatus !== undefined}
              className="mr-1 flex items-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium text-accent transition-colors hover:bg-accent/10 disabled:cursor-default disabled:bg-accent/10 disabled:opacity-70"
              title={
                rescanStatus === "active"
                  ? "This card is rescanning now"
                  : rescanStatus === "queued"
                    ? "This card is waiting in the rescan queue"
                    : "Rescan this card"
              }
            >
              <RefreshCw size={14} className={rescanStatus === "active" ? "animate-spin" : ""} />
              <span>{rescanStatus === "active" ? "Rescanning…" : rescanStatus === "queued" ? "Queued" : "Rescan"}</span>
            </button>
            <button
              onClick={() => {
                const idx = visibleCardIds.indexOf(sidebarCardId);
                if (idx > 0) setSidebarCardId(visibleCardIds[idx - 1]);
              }}
              disabled={visibleCardIds.indexOf(sidebarCardId) <= 0}
              className="rounded p-2 text-content-muted hover:bg-elevated hover:text-content-secondary disabled:opacity-30 disabled:hover:bg-transparent"
              title="Previous card (Arrow Left)"
            >
              <ArrowUp size={16} />
            </button>
            <button
              onClick={() => {
                const idx = visibleCardIds.indexOf(sidebarCardId);
                if (idx < visibleCardIds.length - 1) setSidebarCardId(visibleCardIds[idx + 1]);
              }}
              disabled={visibleCardIds.indexOf(sidebarCardId) >= visibleCardIds.length - 1}
              className="rounded p-2 text-content-muted hover:bg-elevated hover:text-content-secondary disabled:opacity-30 disabled:hover:bg-transparent"
              title="Next card (Arrow Right)"
            >
              <ArrowDown size={16} />
            </button>
            {/* Exchanges the two scans, for a card that went through the
                scanner the wrong way up — distinct from the toggle beside it,
                which only changes which side is on screen. */}
            {!!sidebarCard.backPreview && (
              <button
                onClick={onFlipSides}
                disabled={rescanStatus !== undefined}
                className="rounded p-1 text-content-muted hover:bg-elevated hover:text-content-secondary disabled:opacity-30 disabled:hover:bg-transparent"
                title="Flip front and back, then re-identify"
              >
                <ArrowLeftRight size={16} />
              </button>
            )}
            {hasBack && (
              <button
                onClick={toggleBack}
                className={`rounded p-1 transition-colors ${s.showBack ? "bg-accent/20 text-accent" : "text-content-muted hover:bg-elevated hover:text-content-secondary"}`}
                title={s.showBack ? "Show front (B)" : "Show back (B)"}
              >
                <FlipHorizontal size={16} />
              </button>
            )}
            <button
              onClick={() => s.setSidebarFullscreen((v) => !v)}
              className="hidden rounded p-1 text-content-muted hover:bg-elevated hover:text-content-secondary md:block"
              title={s.sidebarFullscreen ? "Exit fullscreen (F)" : "Fullscreen (F)"}
            >
              {s.sidebarFullscreen ? <Minimize2 size={16} /> : <Maximize2 size={16} />}
            </button>
            <button
              onClick={() => {
                setSidebarCardId(null);
                s.setSidebarFullscreen(false);
              }}
              className="rounded p-2.5 text-content-muted hover:bg-elevated hover:text-content-secondary md:p-1"
              title="Close (Esc)"
            >
              <X size={16} />
            </button>
          </div>
        </div>

        {s.sidebarFullscreen ? (
          /* Fullscreen: two-column layout (single column on mobile) */
          <div
            ref={s.splitContainerRef}
            className={`flex flex-1 flex-col overflow-hidden md:flex-row ${s.isDraggingSplit ? "select-none" : ""}`}
          >
            {/* Left column: images + match info + eBay */}
            <div
              style={{ flexBasis: `${s.splitPercent}%` }}
              className="flex w-full shrink-0 flex-col overflow-y-auto p-4 md:w-auto md:shrink md:p-6"
            >
              <MatchImagePair
                s={s}
                scanKey={scanKey}
                comparisonKey={comparisonKey}
                comparisonAlt={comparisonAlt}
                isShowingBack={isShowingBack}
                hasBack={hasBack}
                activeMatchUrl={activeMatchUrl}
                activeMatchLowRes={activeMatchLowRes}
                activeMatchLoaded={activeMatchLoaded}
                setActiveMatchLoaded={setActiveMatchLoaded}
                toggleBack={toggleBack}
              />

              <MatchInfo
                result={result}
                listing={sidebarCard.listing}
                ebay={ebay}
                conditionOptions={conditionOptions}
                sessionLanguage={sessionLanguage}
                onUpdateListing={onUpdateListing}
              />

              <EbayListingsInline
                card={sidebarCard}
                ebay={ebay}
                fetchEbayPrice={fetchEbayPrice}
                fetchingEbay={fetchingEbay}
                onUsePrice={onUseEbayPrice}
              />
            </div>

            {/* Draggable divider */}
            <div
              onMouseDown={() => s.setIsDraggingSplit(true)}
              className="group relative hidden w-1 flex-shrink-0 cursor-col-resize items-center justify-center border-x border-border bg-elevated/50 transition-colors hover:bg-accent/20 active:bg-accent/30 md:flex"
            >
              <div className="absolute inset-y-0 -left-1.5 -right-1.5" />
              <div className="h-8 w-0.5 rounded-full bg-content-faint/40 transition-transform group-hover:scale-x-[2]" />
            </div>

            {/* Right column: search + alternatives */}
            <div className="flex flex-1 flex-col overflow-y-auto p-4 md:p-6">
              <SearchPanel
                sidebarSearch={s.sidebarSearch}
                setSidebarSearch={s.setSidebarSearch}
                sidebarSearchResults={s.sidebarSearchResults}
                setSidebarSearchResults={s.setSidebarSearchResults}
                sidebarSearchLoading={s.sidebarSearchLoading}
                searchInputRef={s.searchInputRef}
                cardId={sidebarCard.id}
                selectSearchResult={selectSearchResult}
                gridCols={2}
                maxHeight="400px"
              />

              {result.alternatives.length > 0 ? (
                <>
                  <p className="mb-3 text-xs font-semibold text-content-muted">
                    Alternatives ({result.alternatives.length})
                  </p>
                  <div className="grid grid-cols-2 gap-2">
                    {result.alternatives.map((alt, i) => (
                      <AlternativeCard
                        key={`${alt.card.id}-${i}`}
                        alt={alt}
                        onClick={() => swapMatch(sidebarCard.id, i)}
                      />
                    ))}
                  </div>
                </>
              ) : (
                <div className="rounded-lg border border-border py-8 text-center">
                  <p className="text-sm text-content-faint">No alternative matches available.</p>
                </div>
              )}
            </div>
          </div>
        ) : (
          /* Normal sidebar: single-column scroll */
          <div className="flex-1 overflow-y-auto overscroll-contain p-4">
            <div className="mb-4">
              <MatchImagePair
                s={s}
                scanKey={scanKey}
                comparisonKey={comparisonKey}
                comparisonAlt={comparisonAlt}
                isShowingBack={isShowingBack}
                hasBack={hasBack}
                activeMatchUrl={activeMatchUrl}
                activeMatchLowRes={activeMatchLowRes}
                activeMatchLoaded={activeMatchLoaded}
                setActiveMatchLoaded={setActiveMatchLoaded}
                toggleBack={toggleBack}
              />
            </div>

            <div className="mb-4">
              <MatchInfo
                result={result}
                listing={sidebarCard.listing}
                ebay={ebay}
                conditionOptions={conditionOptions}
                sessionLanguage={sessionLanguage}
                onUpdateListing={onUpdateListing}
              />
            </div>

            <div className="mb-4">
              <SearchPanel
                sidebarSearch={s.sidebarSearch}
                setSidebarSearch={s.setSidebarSearch}
                sidebarSearchResults={s.sidebarSearchResults}
                setSidebarSearchResults={s.setSidebarSearchResults}
                sidebarSearchLoading={s.sidebarSearchLoading}
                searchInputRef={s.searchInputRef}
                cardId={sidebarCard.id}
                selectSearchResult={selectSearchResult}
                gridCols={1}
                maxHeight="300px"
              />
            </div>

            {result.alternatives.length > 0 ? (
              <>
                <p className="mb-3 text-xs font-semibold text-content-muted">
                  Alternatives ({result.alternatives.length})
                </p>
                <div className="space-y-2">
                  {result.alternatives.map((alt, i) => (
                    <AlternativeCard
                      key={`${alt.card.id}-${i}`}
                      alt={alt}
                      onClick={() => swapMatch(sidebarCard.id, i)}
                      fullWidth
                    />
                  ))}
                </div>
              </>
            ) : (
              <div className="rounded-lg border border-border py-8 text-center">
                <p className="text-sm text-content-faint">No alternative matches available.</p>
              </div>
            )}
          </div>
        )}
      </div>
    </>
  );
}
