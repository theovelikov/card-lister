import { CardImage } from "@/components/review/CardImage";
import { Modal } from "@/components/ui/Modal";
import { COVERAGE_SCOPES } from "@/hooks/useSetCoverage";
import { getSetCoverageDetail } from "@/lib/api";
import type { CoverageScope, SetCoverageCard, SetCoverageDetail } from "@/types";
import { Check, ExternalLink, Loader2, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

interface SetCardGridModalProps {
  setId: string;
  setName: string;
  scope: CoverageScope;
  onClose: () => void;
}

function CardTile({ card }: { card: SetCoverageCard }) {
  const caption = (
    <div className="px-1.5 py-1">
      <div className="flex items-baseline gap-1">
        <span className="shrink-0 font-mono text-[10px] text-content-faint">#{card.number}</span>
        <span className="truncate text-[11px] text-content-secondary">{card.name}</span>
      </div>
    </div>
  );

  if (card.listed && card.ebay_item_id) {
    return (
      <a
        href={`https://www.ebay.com/itm/${card.ebay_item_id}`}
        target="_blank"
        rel="noopener noreferrer"
        title={`${card.name} — view your eBay listing`}
        className="group overflow-hidden rounded-lg border border-green-500/40 bg-surface transition-all hover:border-accent hover:ring-2 hover:ring-accent/40"
      >
        <div className="relative aspect-[5/7] bg-elevated">
          <CardImage src={card.image_url_small ?? undefined} alt={card.name} className="h-full w-full object-contain" />
          <span className="absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full bg-green-500 text-white shadow">
            <Check size={12} strokeWidth={3} />
          </span>
          {card.listing_count > 1 && (
            <span className="absolute left-1 top-1 rounded-full bg-black/70 px-1.5 py-0.5 font-mono text-[9px] text-white">
              ×{card.listing_count}
            </span>
          )}
          <span className="absolute bottom-1 right-1 text-white opacity-0 transition-opacity group-hover:opacity-100">
            <ExternalLink size={11} />
          </span>
        </div>
        {caption}
      </a>
    );
  }

  return (
    <div className="overflow-hidden rounded-lg border border-dashed border-border bg-surface">
      <div className="relative aspect-[5/7] bg-elevated">
        <CardImage
          src={card.image_url_small ?? undefined}
          alt={card.name}
          className="h-full w-full object-contain opacity-40 grayscale"
        />
        <span className="absolute bottom-1 left-1 right-1 rounded bg-black/55 px-1 py-0.5 text-center text-[9px] font-medium uppercase tracking-wide text-white/90">
          Missing
        </span>
      </div>
      {caption}
    </div>
  );
}

export function SetCardGridModal({ setId, setName, scope, onClose }: SetCardGridModalProps) {
  const [detail, setDetail] = useState<SetCoverageDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [missingOnly, setMissingOnly] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getSetCoverageDetail(setId, scope)
      .then((d) => {
        if (!cancelled) setDetail(d);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load set");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [setId, scope]);

  const scopeLabel = COVERAGE_SCOPES.find((s) => s.key === scope)?.label ?? "Reverse Holo";
  const summary = detail?.summary;
  const cards = useMemo(() => {
    const all = detail?.cards ?? [];
    return missingOnly ? all.filter((c) => !c.listed) : all;
  }, [detail, missingOnly]);

  return (
    <Modal
      onClose={onClose}
      closeOnEscape
      panelClassName="mx-3 flex max-h-[88vh] w-full max-w-6xl flex-col rounded-xl border border-border bg-surface shadow-2xl"
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-3 border-b border-border px-5 py-3.5">
        <div className="min-w-0">
          <h2 className="truncate text-base font-bold text-content-primary">
            {detail?.set_name ?? setName}
            <span className="ml-2 rounded-full bg-accent/15 px-2 py-0.5 align-middle text-[11px] font-medium text-accent">
              {scopeLabel}
            </span>
          </h2>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-content-muted">
            {detail?.set_series && <span>{detail.set_series}</span>}
            {summary && (
              <>
                <span className="font-mono tabular-nums text-content-secondary">
                  {summary.listed_count}/{summary.total_in_set} listed · {summary.completion_pct}%
                </span>
                {summary.missing_count > 0 && (
                  <span className="text-content-faint">{summary.missing_count} missing</span>
                )}
              </>
            )}
          </div>
          {summary && (
            <div className="mt-2 h-2 w-56 max-w-full overflow-hidden rounded-full bg-elevated">
              <div
                className="h-full rounded-full bg-accent"
                style={{ width: `${Math.min(100, summary.completion_pct)}%` }}
              />
            </div>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <button
            onClick={() => setMissingOnly((v) => !v)}
            disabled={!detail}
            className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors disabled:opacity-50 ${
              missingOnly
                ? "border-accent/40 bg-accent/15 text-accent"
                : "border-border text-content-tertiary hover:text-content-primary"
            }`}
          >
            Missing only
          </button>
          <button
            onClick={onClose}
            aria-label="Close"
            className="rounded-lg p-1.5 text-content-tertiary transition-colors hover:bg-elevated hover:text-content-primary"
          >
            <X size={16} />
          </button>
        </div>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto px-5 py-4">
        {loading ? (
          <div className="flex items-center justify-center gap-2 py-24 text-sm text-content-muted">
            <Loader2 size={16} className="animate-spin" /> Loading cards…
          </div>
        ) : error ? (
          <p className="py-24 text-center text-sm text-red-400">{error}</p>
        ) : cards.length === 0 ? (
          <p className="py-24 text-center text-sm text-content-faint">
            {missingOnly ? "No missing cards — this set is fully listed for this scope. 🎉" : "No cards in this scope."}
          </p>
        ) : (
          <div className="grid grid-cols-3 gap-3 sm:grid-cols-4 md:grid-cols-6 lg:grid-cols-8">
            {cards.map((card) => (
              <CardTile key={card.number} card={card} />
            ))}
          </div>
        )}
      </div>

      {/* Legend */}
      <div className="flex items-center gap-4 border-t border-border px-5 py-2.5 text-[11px] text-content-faint">
        <span className="flex items-center gap-1.5">
          <span className="flex h-3.5 w-3.5 items-center justify-center rounded-full bg-green-500 text-white">
            <Check size={9} strokeWidth={3} />
          </span>
          Listed — click to open on eBay
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-3.5 w-3.5 rounded border border-dashed border-border bg-elevated opacity-60" />
          Missing
        </span>
      </div>
    </Modal>
  );
}
