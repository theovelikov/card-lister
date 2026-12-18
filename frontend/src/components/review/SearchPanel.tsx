import type { Card } from "@/types";
import { displayName } from "@/types";
import { Loader2, Search, X } from "lucide-react";
import { CardImage } from "./CardImage";

export function SearchPanel({
  sidebarSearch,
  setSidebarSearch,
  sidebarSearchResults,
  setSidebarSearchResults,
  sidebarSearchLoading,
  searchInputRef,
  cardId,
  selectSearchResult,
  gridCols,
  maxHeight,
}: {
  sidebarSearch: string;
  setSidebarSearch: (v: string) => void;
  sidebarSearchResults: Card[];
  setSidebarSearchResults: (v: Card[]) => void;
  sidebarSearchLoading: boolean;
  searchInputRef: React.RefObject<HTMLInputElement | null>;
  cardId: string;
  selectSearchResult: (cardId: string, selectedCard: Card) => void;
  gridCols: 1 | 2;
  maxHeight: string;
}) {
  return (
    <div className="mb-5">
      <div className="relative">
        <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-content-muted" />
        <input
          ref={searchInputRef}
          type="text"
          value={sidebarSearch}
          onChange={(e) => setSidebarSearch(e.target.value)}
          placeholder="Search for a different card..."
          className="input-field w-full py-2 pl-8 pr-8 text-sm"
        />
        {sidebarSearch && (
          <button
            onClick={() => {
              setSidebarSearch("");
              setSidebarSearchResults([]);
            }}
            className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-content-muted hover:text-content-secondary"
          >
            <X size={14} />
          </button>
        )}
      </div>

      {sidebarSearchLoading && (
        <div className="mt-2 flex items-center justify-center py-4">
          <Loader2 size={16} className="animate-spin text-content-muted" />
        </div>
      )}

      {!sidebarSearchLoading && sidebarSearch.trim() && sidebarSearchResults.length === 0 && (
        <div className="mt-2 rounded-lg border border-border py-4 text-center">
          <p className="text-xs text-content-muted">No cards found for "{sidebarSearch}"</p>
        </div>
      )}

      {!sidebarSearchLoading && sidebarSearchResults.length > 0 && (
        <div className={`mt-2 overflow-y-auto rounded-lg border border-border`} style={{ maxHeight }}>
          <div className="border-b border-border px-3 py-1.5">
            <p className="text-[10px] font-medium text-content-muted">Search Results ({sidebarSearchResults.length})</p>
          </div>
          {gridCols === 2 ? (
            <div className="grid grid-cols-1 gap-0 sm:grid-cols-2">
              {sidebarSearchResults.map((card) => (
                <SearchResultCard key={card.id} card={card} onClick={() => selectSearchResult(cardId, card)} grid />
              ))}
            </div>
          ) : (
            sidebarSearchResults.map((card) => (
              <SearchResultCard key={card.id} card={card} onClick={() => selectSearchResult(cardId, card)} />
            ))
          )}
        </div>
      )}
    </div>
  );
}

function SearchResultCard({ card, onClick, grid }: { card: Card; onClick: () => void; grid?: boolean }) {
  const imgSize = grid ? "h-20 w-[58px]" : "h-16 w-[46px]";
  return (
    <button
      onClick={onClick}
      className={`flex items-center gap-3 ${grid ? "border-b border-r border-border/50 p-2.5" : "w-full border-b border-border/50 p-2"} text-left transition-colors hover:bg-elevated/60`}
    >
      <div className={`${imgSize} flex-shrink-0 overflow-hidden rounded border border-border-input bg-elevated`}>
        <CardImage src={card.image_url_small} alt={displayName(card)} />
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-content-primary">{displayName(card)}</p>
        <p className="truncate text-xs text-content-muted">{card.set_name}</p>
        <p className="text-[11px] text-content-faint">
          #{card.number}
          {card.rarity && ` · ${card.rarity}`}
        </p>
      </div>
    </button>
  );
}
