import { buyRate, needsManualEntry } from "@/hooks/useCardkingdomOffers";
import type { CardkingdomOffer } from "@/types";
import { AlertTriangle, Check, ExternalLink, MapPin } from "lucide-react";
import type { CSSProperties } from "react";

interface Props {
  offer: CardkingdomOffer;
  isSelected: boolean;
  creditMultiplier: number;
  gridCols: string;
  style: CSSProperties;
  onToggleSelect: (slot: string) => void;
}

/** Green once Card Kingdom is paying most of market, amber mid, muted below. */
function rateTone(rate: number): string {
  if (rate >= 0.8) return "text-green-600 dark:text-green-400";
  if (rate >= 0.5) return "text-amber-500";
  return "text-content-tertiary";
}

function money(value: number | null): string {
  return value == null ? "—" : `$${value.toFixed(2)}`;
}

export function CardkingdomOfferRow({ offer, isSelected, creditMultiplier, gridCols, style, onToggleSelect }: Props) {
  const rate = buyRate(offer);
  const manual = needsManualEntry(offer);
  const selectable = Boolean(offer.ck_cash) && !offer.queued;

  return (
    <div
      style={{ ...style, gridTemplateColumns: gridCols }}
      className={`grid items-center border-b border-border text-sm ${isSelected ? "bg-accent/[0.06]" : ""}`}
    >
      <div className="flex items-center justify-center px-1">
        <input
          type="checkbox"
          checked={isSelected}
          disabled={!selectable}
          onChange={() => onToggleSelect(offer.storage_location)}
          className="accent-accent disabled:opacity-30"
        />
      </div>

      <div className="flex justify-center">
        {offer.image_url ? (
          <img src={offer.image_url} alt="" className="h-12 w-9 rounded-sm object-cover" loading="lazy" />
        ) : (
          <div className="h-12 w-9 rounded-sm bg-overlay/[0.06]" />
        )}
      </div>

      <div className="min-w-0 px-3">
        <div className="flex items-center gap-1.5">
          <span className="truncate font-medium text-content-primary">{offer.card_name}</span>
          {offer.queued && (
            <span className="inline-flex flex-shrink-0 items-center gap-0.5 rounded bg-accent/15 px-1.5 py-0.5 text-[10px] font-medium text-accent">
              <Check size={9} />
              Queued
            </span>
          )}
          {manual && (
            <span
              className="inline-flex flex-shrink-0 items-center gap-0.5 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-500"
              title={
                offer.ck_variation
                  ? `Card Kingdom lists this as "${offer.ck_variation}" — their CSV import can't name a variation, so add it to the sell cart by hand.`
                  : "More than one Card Kingdom product matched — add this one by hand."
              }
            >
              <AlertTriangle size={9} />
              {offer.ck_variation || "Ambiguous"}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5 truncate text-xs text-content-tertiary">
          <MapPin size={9} className="flex-shrink-0" />
          <span className="font-mono">{offer.storage_location}</span>
          <span className="truncate">
            {offer.set_name} · {offer.finish} · {offer.condition}
          </span>
        </div>
      </div>

      <div className="px-2 text-right font-mono tabular-nums text-content-primary">{money(offer.ck_cash)}</div>
      <div className="px-2 text-right font-mono text-xs tabular-nums text-content-tertiary">
        {offer.ck_cash == null ? "—" : money(offer.ck_cash * creditMultiplier)}
      </div>
      <div className="px-2 text-right font-mono tabular-nums text-content-secondary">{money(offer.market_price)}</div>
      <div
        className={`px-2 text-right font-mono font-semibold tabular-nums ${rate == null ? "text-content-faint" : rateTone(rate)}`}
      >
        {rate == null ? "—" : `${Math.round(rate * 100)}%`}
      </div>
      <div className="px-2 text-right font-mono text-xs tabular-nums text-content-tertiary">
        {money(offer.ebay_price)}
      </div>
      <div className="px-2 text-right font-mono text-xs tabular-nums text-content-faint">
        {offer.days_listed == null ? "—" : `${offer.days_listed}d`}
      </div>
      <div className="px-2 text-right font-mono text-xs tabular-nums text-content-faint">{offer.views ?? "—"}</div>

      <div className="flex items-center justify-center">
        {offer.ck_product_url && (
          <a
            href={offer.ck_product_url}
            target="_blank"
            rel="noopener noreferrer"
            title="Open on Card Kingdom"
            className="rounded p-1 text-content-tertiary transition-colors hover:bg-overlay/[0.06] hover:text-content-primary"
          >
            <ExternalLink size={13} />
          </a>
        )}
      </div>
    </div>
  );
}
