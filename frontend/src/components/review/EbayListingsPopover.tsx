import { searchEbayListings } from "@/lib/api";
import type { EbayListingsResult } from "@/types";
import { ExternalLink, Loader2, RotateCw, Search, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

// ---------------------------------------------------------------------------
// Module-scoped in-memory cache for listings search results
// ---------------------------------------------------------------------------
const listingsCache = new Map<string, EbayListingsResult>();
const MAX_CACHE_ENTRIES = 50;

export function EbayListingsPopover({
  q,
  defaultQuery,
  anchorRef,
  onUsePrice,
  onClose,
}: {
  q: string;
  defaultQuery?: string;
  anchorRef: React.RefObject<HTMLElement | null>;
  onUsePrice: (price: number) => void;
  onClose: () => void;
}) {
  const [tab, setTab] = useState<"sold" | "active">("active");
  const [result, setResult] = useState<EbayListingsResult | null>(null);
  const [loading, setLoading] = useState(true);
  const popoverRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const [activeQuery, setActiveQuery] = useState(q);
  const [queryDraft, setQueryDraft] = useState(defaultQuery || q);
  const [editingQuery, setEditingQuery] = useState(false);
  const queryInputRef = useRef<HTMLInputElement>(null);
  const isQueryModified = activeQuery !== q;

  useEffect(() => {
    function updatePosition() {
      const anchor = anchorRef.current;
      if (!anchor) return;
      const rect = anchor.getBoundingClientRect();
      const popoverW = Math.min(400, window.innerWidth - 16);
      const popoverH = 420;
      let left = rect.right - popoverW;
      if (left < 8) left = 8;
      if (left + popoverW > window.innerWidth - 8) left = window.innerWidth - popoverW - 8;
      const spaceBelow = window.innerHeight - rect.bottom;
      const top = spaceBelow >= popoverH + 8 ? rect.bottom + 4 : rect.top - popoverH - 4;
      setPos({ top, left });
    }
    updatePosition();
    window.addEventListener("scroll", updatePosition, true);
    window.addEventListener("resize", updatePosition);
    return () => {
      window.removeEventListener("scroll", updatePosition, true);
      window.removeEventListener("resize", updatePosition);
    };
  }, [anchorRef]);

  useEffect(() => {
    let cancelled = false;
    const cacheKey = `${activeQuery}::${tab}`;

    // Check in-memory cache first
    const cached = listingsCache.get(cacheKey);
    if (cached) {
      setResult(cached);
      setLoading(false);
      return;
    }

    setLoading(true);
    searchEbayListings(activeQuery, tab === "sold", 15)
      .then((data) => {
        // Evict oldest entries if cache is full
        if (listingsCache.size >= MAX_CACHE_ENTRIES) {
          const firstKey = listingsCache.keys().next().value;
          if (firstKey !== undefined) listingsCache.delete(firstKey);
        }
        listingsCache.set(cacheKey, data);
        if (!cancelled) setResult(data);
      })
      .catch(() => {
        if (!cancelled) setResult({ listings: [], api_available: false, search_url: "" });
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeQuery, tab]);

  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      if (
        popoverRef.current &&
        !popoverRef.current.contains(e.target as Node) &&
        anchorRef.current &&
        !anchorRef.current.contains(e.target as Node)
      ) {
        onClose();
      }
    };
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (editingQuery) {
          setEditingQuery(false);
          setQueryDraft(activeQuery);
        } else {
          onClose();
        }
      }
    };
    document.addEventListener("mousedown", handleClick);
    document.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("mousedown", handleClick);
      document.removeEventListener("keydown", handleKey);
    };
  }, [onClose, anchorRef, editingQuery, activeQuery]);

  const commitQuery = () => {
    const trimmed = queryDraft.trim();
    if (trimmed && trimmed !== activeQuery) {
      setActiveQuery(trimmed);
    }
    setEditingQuery(false);
  };

  const resetQuery = () => {
    setActiveQuery(q);
    setQueryDraft(q);
    setEditingQuery(false);
  };

  const listings = result?.listings ?? [];

  if (!pos) return null;

  return createPortal(
    <div
      ref={popoverRef}
      style={{ position: "fixed", top: pos.top, left: pos.left }}
      className="z-50 w-[calc(100vw-1rem)] max-w-[400px] rounded-xl border border-border-input bg-surface shadow-dropdown"
    >
      {/* Search query bar */}
      <div className="border-b border-border px-3 py-2">
        <div className="flex items-center gap-1.5">
          <Search size={13} className="flex-shrink-0 text-content-muted" />
          {editingQuery ? (
            <input
              ref={queryInputRef}
              type="text"
              value={queryDraft}
              onChange={(e) => setQueryDraft(e.target.value)}
              onBlur={commitQuery}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitQuery();
                }
                if (e.key === "Escape") {
                  e.preventDefault();
                  setEditingQuery(false);
                  setQueryDraft(activeQuery);
                }
              }}
              className="min-w-0 flex-1 bg-transparent text-xs text-content-primary outline-none placeholder:text-content-faint"
              placeholder="eBay search query..."
              autoFocus
            />
          ) : (
            <button
              onClick={() => {
                setEditingQuery(true);
                setTimeout(() => queryInputRef.current?.select(), 0);
              }}
              className="min-w-0 flex-1 truncate text-left text-xs text-content-secondary transition-colors hover:text-content-primary"
              title="Click to edit search query"
            >
              {activeQuery}
            </button>
          )}
          {isQueryModified && (
            <button
              onClick={resetQuery}
              className="flex-shrink-0 rounded p-0.5 text-content-muted transition-colors hover:text-accent"
              title="Reset to original query"
            >
              <RotateCw size={11} />
            </button>
          )}
        </div>
      </div>

      {/* Tab header */}
      <div className="flex items-center justify-between border-b border-border px-3 py-1.5">
        <div className="flex gap-1">
          {(["sold", "active"] as const).map((t) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                tab === t ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
              }`}
            >
              {t === "sold" ? "Recently Sold" : "Active"}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-1">
          {result?.search_url && (
            <a
              href={result.search_url}
              target="_blank"
              rel="noreferrer"
              className="rounded p-0.5 text-content-muted transition-colors hover:text-accent"
              title="Open on eBay"
            >
              <ExternalLink size={13} />
            </a>
          )}
          <button
            onClick={onClose}
            className="rounded p-0.5 text-content-muted transition-colors hover:text-content-secondary"
          >
            <X size={14} />
          </button>
        </div>
      </div>

      {/* Content */}
      <div className="max-h-[340px] overflow-y-auto">
        {loading ? (
          <div className="flex items-center justify-center py-8">
            <Loader2 size={18} className="animate-spin text-content-muted" />
          </div>
        ) : !result?.api_available ? (
          <div className="px-4 py-6 text-center">
            <p className="mb-2 text-xs text-content-muted">
              {tab === "sold" ? "Sold listings unavailable." : "eBay API credentials not configured."}
            </p>
            {result?.search_url && (
              <a
                href={result.search_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 rounded-md bg-accent/15 px-3 py-1.5 text-xs font-medium text-accent transition-colors hover:bg-accent/25"
              >
                <ExternalLink size={12} />
                Search on eBay
              </a>
            )}
            <p className="mt-2 text-[10px] text-content-faint">
              {tab === "sold"
                ? "Install Playwright or configure eBay API credentials in Settings."
                : "Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET in Settings to enable."}
            </p>
          </div>
        ) : listings.length === 0 ? (
          <div className="px-4 py-6 text-center">
            <p className="mb-2 text-xs text-content-muted">No {tab === "sold" ? "sold" : "active"} listings found.</p>
            {result?.search_url && (
              <a
                href={result.search_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-[10px] text-content-muted transition-colors hover:text-accent"
              >
                <ExternalLink size={10} />
                Try searching on eBay directly
              </a>
            )}
          </div>
        ) : (
          <div className="divide-y divide-border/50">
            {listings.map((listing, i) => (
              <div key={i} className="flex items-center gap-2.5 px-3 py-2 transition-colors hover:bg-elevated/50">
                {listing.image_url ? (
                  <img
                    src={listing.image_url}
                    alt=""
                    className="h-12 w-12 flex-shrink-0 rounded border border-border-input object-cover"
                    loading="lazy"
                  />
                ) : (
                  <div className="flex h-12 w-12 flex-shrink-0 items-center justify-center rounded border border-border-input bg-elevated text-[8px] text-content-faint">
                    ?
                  </div>
                )}
                <div className="min-w-0 flex-1">
                  <a
                    href={listing.item_url}
                    target="_blank"
                    rel="noreferrer"
                    className="block truncate text-xs text-content-secondary hover:text-accent"
                    title={listing.title}
                  >
                    {listing.title}
                  </a>
                  <div className="mt-0.5 flex items-center gap-2 text-[10px] text-content-muted">
                    {listing.condition && <span>{listing.condition}</span>}
                    {listing.seller_name && <span>· {listing.seller_name}</span>}
                    {listing.sold_date && <span>· {new Date(listing.sold_date).toLocaleDateString()}</span>}
                  </div>
                </div>
                <div className="flex flex-shrink-0 flex-col items-end gap-1">
                  <span className="text-xs font-semibold text-content-primary">
                    ${(listing.price + (listing.shipping_cost ?? 0)).toFixed(2)}
                  </span>
                  {listing.shipping_cost != null && listing.shipping_cost > 0 && (
                    <span className="text-[10px] text-content-muted">+${listing.shipping_cost.toFixed(2)} ship</span>
                  )}
                  <button
                    onClick={() => onUsePrice(listing.price + (listing.shipping_cost ?? 0))}
                    className="rounded bg-accent/20 px-1.5 py-0.5 text-[10px] font-medium text-accent transition-colors hover:bg-accent/30"
                  >
                    Use
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>,
    document.body
  );
}
