import { Toast } from "@/components/inventory/Toast";
import { useToast } from "@/hooks/useToast";
import {
  type ChannelMove,
  confirmMove,
  getChannelRegistry,
  getOversellConflicts,
  listPendingMoves,
  type OversellConflict,
  type RegistryCard,
  runChannelAudit,
} from "@/lib/api";
import { downloadCsv } from "@/lib/download";
import { useVirtualizer } from "@tanstack/react-virtual";
import { AlertTriangle, Check, Download, Globe, Loader2, RefreshCw, Search } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

// Per-marketplace accent. Channels we don't sync yet still render if they ever appear.
const PLATFORM_STYLE: Record<string, string> = {
  ebay: "bg-blue-500/15 text-blue-400",
  tcgplayer: "bg-purple-500/15 text-purple-400",
  shopify: "bg-green-500/15 text-green-400",
};

// Status dot: only 'listed' is live/advertised; the rest are off-market.
const STATUS_DOT: Record<string, string> = {
  listed: "bg-green-400",
  pending: "bg-amber-400",
  sold: "bg-slate-400",
  ended: "bg-content-tertiary",
};

export default function ChannelsPage() {
  const { toast, showToast } = useToast();
  const [cards, setCards] = useState<RegistryCard[]>([]);
  const [registryQuery, setRegistryQuery] = useState("");
  const [multiChannelOnly, setMultiChannelOnly] = useState(false);
  const registryScrollRef = useRef<HTMLDivElement>(null);
  const [platforms, setPlatforms] = useState<string[]>([]);
  const [conflicts, setConflicts] = useState<OversellConflict[]>([]);
  const [removals, setRemovals] = useState<ChannelMove[]>([]);
  const [loading, setLoading] = useState(true);
  const [auditing, setAuditing] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [reg, conf, moves] = await Promise.all([getChannelRegistry(), getOversellConflicts(), listPendingMoves()]);
      setCards(reg.cards);
      setPlatforms(reg.platforms);
      setConflicts(conf.conflicts);
      setRemovals(moves.moves.filter((m) => m.direction === "oversell_removal"));
    } catch {
      showToast("Couldn't load channel data", "error");
    } finally {
      setLoading(false);
    }
  }, [showToast]);

  useEffect(() => {
    load();
  }, [load]);

  const handleAudit = async () => {
    setAuditing(true);
    try {
      const { total } = await runChannelAudit();
      showToast(total ? `${total} oversell conflict(s) found` : "All channels in sync", total ? "error" : "success");
      await load();
    } catch {
      showToast("Audit failed", "error");
    } finally {
      setAuditing(false);
    }
  };

  const handleRemovalDone = async (move: ChannelMove) => {
    setBusyId(move.id);
    try {
      const result = await confirmMove(move.id);
      if (result.status === "partial") {
        showToast(`${result.completed ?? 0} published; ${result.pending ?? 0} still pending`, "error");
      } else if (result.status === "error") {
        showToast(result.error || "Couldn't complete move", "error");
      } else {
        showToast("Marked removed on TCGplayer", "success");
      }
      await load();
    } catch {
      showToast("Couldn't mark as removed", "error");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="mx-auto max-w-[90rem] px-3 py-4 md:px-6 md:py-8">
      <div className="mb-6 flex flex-wrap items-center gap-4">
        <div className="flex items-center gap-2.5">
          <Globe size={22} className="text-accent" />
          <h1 className="text-2xl font-bold text-content-primary">Channels</h1>
        </div>
        <p className="text-sm text-content-tertiary">
          One physical card, every marketplace — kept in sync so a sale anywhere comes down everywhere.
        </p>
        <button
          onClick={handleAudit}
          disabled={auditing}
          className="ml-auto flex items-center gap-2 rounded-md bg-overlay/[0.06] px-3 py-1.5 text-sm font-medium text-content-primary transition-colors hover:bg-overlay/[0.1] disabled:opacity-50"
        >
          {auditing ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
          Run sync audit
        </button>
      </div>

      {/* Oversell alarm — a card sold on one channel but still live on another. */}
      {conflicts.length > 0 && (
        <div className="mb-5 rounded-lg border border-red-800 bg-red-950/40 p-4">
          <div className="mb-2 flex items-center gap-2 font-medium text-red-400">
            <AlertTriangle size={16} />
            {conflicts.length} oversell conflict{conflicts.length > 1 ? "s" : ""} — sold but still listed elsewhere
          </div>
          <ul className="space-y-1 text-sm text-red-300/90">
            {conflicts.map((c) => (
              <li key={c.storage_location}>
                <span className="font-mono">{c.storage_location}</span> — sold on{" "}
                <span className="font-medium">{c.sold_on}</span>, still listed on{" "}
                <span className="font-medium">{c.still_listed_on}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Pending TCGplayer removals: the card sold elsewhere; upload the CSV to remove it there. */}
      {removals.length > 0 && (
        <div className="mb-5 rounded-lg border border-amber-800 bg-amber-950/30 p-4">
          <div className="mb-3 font-medium text-amber-400">
            {removals.length} TCGplayer removal{removals.length > 1 ? "s" : ""} to finish
          </div>
          <div className="space-y-2">
            {removals.map((m) => {
              const card = m.card_summary?.[0];
              return (
                <div
                  key={m.id}
                  className="flex flex-wrap items-center gap-3 rounded-md bg-overlay/[0.03] px-3 py-2 text-sm"
                >
                  <span className="font-mono text-content-tertiary">{m.storage_locations?.[0]}</span>
                  <span className="text-content-primary">{card ? `${card.card_name} · ${card.set_name}` : ""}</span>
                  <div className="ml-auto flex items-center gap-2">
                    {m.removal_csv && (
                      <button
                        onClick={() => downloadCsv(m.removal_csv, `tcgplayer_removal_${m.id}.csv`)}
                        className="flex items-center gap-1.5 rounded-md bg-overlay/[0.06] px-2.5 py-1 text-content-primary hover:bg-overlay/[0.1]"
                      >
                        <Download size={13} /> CSV
                      </button>
                    )}
                    <button
                      onClick={() => handleRemovalDone(m)}
                      disabled={busyId === m.id}
                      className="flex items-center gap-1.5 rounded-md bg-green-500/15 px-2.5 py-1 text-green-400 hover:bg-green-500/25 disabled:opacity-50"
                    >
                      {busyId === m.id ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />}
                      Done
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Live channels */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <span className="text-xs uppercase tracking-wide text-content-tertiary">Live channels:</span>
        {platforms.length === 0 && <span className="text-sm text-content-tertiary">none yet</span>}
        {platforms.map((p) => (
          <span
            key={p}
            className={`rounded-md px-2 py-0.5 text-xs font-medium ${PLATFORM_STYLE[p] ?? "bg-overlay/[0.06] text-content-secondary"}`}
          >
            {p}
          </span>
        ))}
      </div>

      {/* Registry: where every physical card is listed across channels. */}
      {loading ? (
        <div className="flex items-center gap-2 py-12 text-content-tertiary">
          <Loader2 size={16} className="animate-spin" /> Loading registry…
        </div>
      ) : cards.length === 0 ? (
        <div className="rounded-lg border border-overlay/10 py-12 text-center text-content-tertiary">
          Nothing listed yet. Cards appear here once they are live on a marketplace.
        </div>
      ) : (
        <RegistryList
          cards={cards}
          query={registryQuery}
          onQueryChange={setRegistryQuery}
          multiChannelOnly={multiChannelOnly}
          onMultiChannelOnlyChange={setMultiChannelOnly}
          scrollRef={registryScrollRef}
        />
      )}

      <Toast toast={toast} />
    </div>
  );
}

/**
 * The registry is one row per physical card across every marketplace — 32k+
 * rows on a real inventory. Rendering them all was ~260k DOM nodes, which a
 * phone does not survive, so rows are virtualized and searchable.
 *
 * Plain divs rather than a <table>: only two columns, and a table needs spacer
 * rows plus a fixed layout to virtualize correctly.
 */
function RegistryList({
  cards,
  query,
  onQueryChange,
  multiChannelOnly,
  onMultiChannelOnlyChange,
  scrollRef,
}: {
  cards: RegistryCard[];
  query: string;
  onQueryChange: (v: string) => void;
  multiChannelOnly: boolean;
  onMultiChannelOnlyChange: (v: boolean) => void;
  scrollRef: React.RefObject<HTMLDivElement | null>;
}) {
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return cards.filter((c) => {
      if (multiChannelOnly && c.platforms.length < 2) return false;
      if (!q) return true;
      return (
        c.storage_location.toLowerCase().includes(q) || c.platforms.some((p) => p.platform.toLowerCase().includes(q))
      );
    });
  }, [cards, query, multiChannelOnly]);

  const virtualizer = useVirtualizer({
    count: filtered.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 44,
    overscan: 10,
  });

  const multiChannelCount = useMemo(() => cards.filter((c) => c.platforms.length > 1).length, [cards]);

  return (
    <div className="rounded-lg border border-overlay/[0.08]">
      <div className="flex flex-wrap items-center gap-2 border-b border-overlay/10 p-3">
        <div className="relative min-w-0 flex-1">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-faint" />
          <input
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
            placeholder="Filter by storage location or marketplace…"
            className="input-field w-full pl-9"
          />
        </div>
        <label className="flex min-h-11 items-center gap-2 whitespace-nowrap px-1 text-sm text-content-secondary">
          <input
            type="checkbox"
            checked={multiChannelOnly}
            onChange={(e) => onMultiChannelOnlyChange(e.target.checked)}
            className="h-4 w-4 rounded border-border-input bg-transparent text-accent focus:ring-accent focus:ring-offset-surface"
          />
          Multi-channel only
          <span className="tabular-nums text-content-faint">({multiChannelCount})</span>
        </label>
      </div>

      <div className="flex border-b border-overlay/10 bg-overlay/[0.02] px-4 py-2.5 text-xs uppercase tracking-wide text-content-tertiary">
        <span className="w-40 shrink-0 font-medium">Storage</span>
        <span className="font-medium">Listed on</span>
      </div>

      {filtered.length === 0 ? (
        <div className="py-10 text-center text-sm text-content-tertiary">No cards match this filter.</div>
      ) : (
        <div ref={scrollRef} className="max-h-[60dvh] overflow-auto overscroll-contain">
          <div className="relative" style={{ height: virtualizer.getTotalSize() }}>
            {virtualizer.getVirtualItems().map((vRow) => {
              const card = filtered[vRow.index];
              if (!card) return null;
              return (
                <div
                  key={card.storage_location}
                  className="absolute inset-x-0 top-0 flex flex-wrap items-center gap-y-1 border-b border-overlay/[0.04] px-4 py-2.5 text-sm"
                  style={{ height: vRow.size, transform: `translateY(${vRow.start}px)` }}
                >
                  <span className="w-40 shrink-0 truncate font-mono text-content-secondary">
                    {card.storage_location}
                  </span>
                  <div className="flex min-w-0 flex-wrap gap-1.5">
                    {card.platforms.map((p) => (
                      <span
                        key={p.platform}
                        className={`flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs font-medium ${
                          PLATFORM_STYLE[p.platform] ?? "bg-overlay/[0.06] text-content-secondary"
                        }`}
                      >
                        <span className={`h-1.5 w-1.5 rounded-full ${STATUS_DOT[p.status] ?? "bg-content-tertiary"}`} />
                        {p.platform}
                        {p.price != null && <span className="opacity-70">${p.price.toFixed(2)}</span>}
                      </span>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div className="border-t border-overlay/10 px-4 py-2 text-xs text-content-faint">
        Showing {filtered.length.toLocaleString()} of {cards.length.toLocaleString()}
      </div>
    </div>
  );
}
