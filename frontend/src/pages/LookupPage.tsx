import { searchInventory, type InventorySearchResult } from "@/lib/api";
import { ExternalLink, Loader2, MapPin, PackageSearch, Search, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

/**
 * "Where is this card, and is it listed?"
 *
 * The most common thing to ask a phone while standing at the shelves, and
 * previously the most awkward: Local Inventory pulls every listing down and
 * filters in the browser, behind a drawer, a tab strip and a filter panel, in a
 * table whose columns don't fit. This asks the server instead and answers in
 * one screen — card, box, price, listed-or-not.
 */
const DEBOUNCE_MS = 250;

export default function LookupPage() {
  const [query, setQuery] = useState("");
  const [availableOnly, setAvailableOnly] = useState(true);
  const [results, setResults] = useState<InventorySearchResult[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  // Only the newest query may write results — a slow earlier request must not
  // land on top of a later one.
  const requestSeq = useRef(0);

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setResults(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    const seq = ++requestSeq.current;
    const timer = setTimeout(() => {
      searchInventory(trimmed, { availableOnly })
        .then((data) => {
          if (seq !== requestSeq.current) return;
          setResults(data.results);
          setError(null);
        })
        .catch(() => {
          if (seq !== requestSeq.current) return;
          setError("Couldn't reach the server");
          setResults([]);
        })
        .finally(() => {
          if (seq === requestSeq.current) setLoading(false);
        });
    }, DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [query, availableOnly]);

  const searchField = (
    <div className="relative flex-1">
      <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
      <input
        ref={inputRef}
        type="search"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="Card, set, number or box..."
        autoComplete="off"
        autoCorrect="off"
        spellCheck={false}
        // 16px keeps iOS from zooming the viewport on focus.
        className="input-field h-11 w-full py-0 pl-9 pr-10 text-base"
      />
      {query && (
        <button
          onClick={() => {
            setQuery("");
            inputRef.current?.focus();
          }}
          aria-label="Clear search"
          className="absolute right-1 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-lg text-content-muted"
        >
          <X size={17} />
        </button>
      )}
    </div>
  );

  return (
    <div className="mx-auto flex max-w-3xl flex-col px-3 py-2 md:px-6 md:py-6">
      <h1 className="mb-3 hidden text-xl font-bold tracking-tight text-content-primary md:block">Lookup</h1>

      <div className="sticky top-0 z-10 -mx-3 flex items-center gap-2 bg-page/95 px-3 pb-2 pt-1 backdrop-blur-sm">
        {searchField}
        <button
          onClick={() => setAvailableOnly((v) => !v)}
          aria-pressed={!availableOnly}
          className={`h-11 flex-shrink-0 rounded-lg px-3 text-xs font-semibold transition-colors ${
            availableOnly ? "bg-overlay/[0.06] text-content-secondary" : "bg-accent/15 text-accent"
          }`}
        >
          {availableOnly ? "In stock" : "All"}
        </button>
      </div>

      {loading && (
        <div className="flex items-center justify-center gap-2 py-10 text-sm text-content-muted">
          <Loader2 size={18} className="animate-spin" /> Searching...
        </div>
      )}

      {!loading && results === null && (
        <div className="flex flex-col items-center gap-2 px-6 py-16 text-center">
          <PackageSearch size={30} className="text-content-faint" />
          <p className="text-sm text-content-muted">
            Search your inventory by card name, set, number — or by storage location to see what's in a box.
          </p>
        </div>
      )}

      {!loading && results?.length === 0 && (
        <div className="px-6 py-16 text-center text-sm text-content-muted">
          {error ?? (
            <>
              Nothing matching <span className="font-medium text-content-secondary">{query.trim()}</span>
              {availableOnly && " that's still in stock"}.
            </>
          )}
        </div>
      )}

      {!loading && results && results.length > 0 && (
        <ul className="space-y-2 pb-4">
          {results.map((r) => (
            <ResultCard key={r.key} result={r} />
          ))}
        </ul>
      )}
    </div>
  );
}

function ResultCard({ result }: { result: InventorySearchResult }) {
  // Older imports only ever stored the eBay title, so name/set can be blank.
  const heading = result.card_name
    ? `${result.card_name}${result.card_number ? ` #${result.card_number}` : ""}`
    : result.title || "Untitled listing";
  const sub = [result.set_name, result.condition, result.finish !== "Normal" ? result.finish : null]
    .filter(Boolean)
    .join(" · ");

  return (
    <li className="flex gap-3 rounded-xl border border-overlay/[0.07] bg-surface p-2.5">
      {result.image_url ? (
        <img
          src={result.image_url}
          alt=""
          loading="lazy"
          className="h-[4.5rem] w-[3.2rem] flex-shrink-0 rounded-md object-cover"
        />
      ) : (
        <div className="flex h-[4.5rem] w-[3.2rem] flex-shrink-0 items-center justify-center rounded-md bg-overlay/[0.05]">
          <PackageSearch size={18} className="text-content-faint" />
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <p className="line-clamp-2 text-[15px] font-medium leading-snug text-content-primary">{heading}</p>
        {sub && <p className="truncate text-xs text-content-muted">{sub}</p>}

        <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
          {result.storage_locations.map((loc) => (
            <span
              key={loc}
              className="bg-green-500/12 inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-mono text-[11px] text-green-600 dark:text-green-400"
            >
              <MapPin size={10} />
              {loc}
            </span>
          ))}
          {result.available_count > 1 && (
            <span className="text-[11px] tabular-nums text-content-muted">×{result.available_count}</span>
          )}
        </div>
      </div>

      <div className="flex flex-shrink-0 flex-col items-end justify-between">
        <span className="font-mono text-sm font-semibold text-content-primary">
          {result.price != null ? `$${result.price.toFixed(2)}` : "—"}
        </span>
        {result.channel === "tcgplayer" && (
          <span className="pb-2 text-[10px] font-medium uppercase text-content-muted">TCGplayer</span>
        )}
        {result.channel === "ebay" && result.listed && (
          <a
            href={`https://www.ebay.com/itm/${result.ebay_item_id}`}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Open listing on eBay"
            className="flex h-9 w-9 items-center justify-center rounded-lg text-content-muted active:bg-overlay/[0.08]"
          >
            <ExternalLink size={16} />
          </a>
        )}
        {result.channel === "ebay" && !result.listed && (
          <span className="pb-2 text-[10px] font-medium uppercase text-content-faint">Not listed</span>
        )}
      </div>
    </li>
  );
}
