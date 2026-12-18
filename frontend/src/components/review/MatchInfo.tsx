import ConfidenceBadge from "@/components/ConfidenceBadge";
import NumberInput from "@/components/ui/NumberInput";
import Select, { type SelectOption } from "@/components/ui/Select";
import { PRICED_LANGUAGES, REVIEW_LANGUAGE_OPTIONS } from "@/lib/constants";
import { effectiveLanguage } from "@/lib/listingUtils";
import { getConditionAdjustedPrice, getVariantMarketPrice, getVariantTcgplayerUrl } from "@/pages/reviewUtils";
import type { CardEntry, EbayListingItem, EbayPriceResult } from "@/types";
import { CONDITIONS, displayName, getAvailableFinishes } from "@/types";
import { AlertTriangle, Images } from "lucide-react";
import { useMemo } from "react";
import { ConditionEstimateBadge } from "./ConditionEstimateBadge";
import { FinishEstimateBadge } from "./FinishEstimateBadge";

const LANGUAGE_OPTIONS: SelectOption[] = REVIEW_LANGUAGE_OPTIONS.map((o) => ({ label: o.label, value: o.value }));

export function MatchInfo({
  result,
  listing,
  ebay,
  conditionOptions,
  sessionLanguage,
  onUpdateListing,
}: {
  result: NonNullable<CardEntry["result"]>;
  listing?: EbayListingItem;
  ebay?: EbayPriceResult;
  conditionOptions: SelectOption[];
  sessionLanguage: string;
  onUpdateListing: (update: Partial<EbayListingItem>) => void;
}) {
  const finishOptions = useMemo<SelectOption[]>(() => {
    const available = getAvailableFinishes(result.top_match.card);
    return available.map((f) => ({ label: f, value: f }));
  }, [result.top_match.card]);

  const cardLanguage = effectiveLanguage(sessionLanguage, result.top_match.card.language, listing?.language);
  // No catalog art means there is nothing to swap the scans for — the publish
  // would fall straight back to them, so don't offer the choice.
  const hasCatalogArt = Boolean(result.top_match.card.image_url_large);
  // Only English and Japanese have a TCGplayer catalog, so any other language
  // is priced off the English printing — say so rather than implying otherwise.
  const pricedOffEnglish = !PRICED_LANGUAGES.has(cardLanguage);

  const tcgMarket = listing ? getVariantMarketPrice(result.top_match.card, listing.finish) : null;
  const tcgUrl = getVariantTcgplayerUrl(result.top_match.card, listing?.finish);
  const tcgAdjusted = listing
    ? getConditionAdjustedPrice(result.top_match.card, listing.finish, listing.condition)
    : null;

  return (
    <div className="mt-4 rounded-lg border border-border bg-elevated/50 px-3 py-2.5">
      <p className="font-semibold text-content-primary">{displayName(result.top_match.card)}</p>
      <p className="text-sm text-content-secondary">{result.top_match.card.set_name}</p>
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[13px] text-content-tertiary">
        <span>
          #{result.top_match.card.physical_collector_number || result.top_match.card.number}
          {result.top_match.card.rarity && ` · ${result.top_match.card.rarity}`}
        </span>
        <span className="min-w-0 truncate">· via {result.top_match.method}</span>
        <ConfidenceBadge confidence={result.top_match.confidence} showLabel={false} />
      </div>
      {result.top_match.set_verification?.verified === false && (
        <div className="mt-2 flex items-center gap-1.5 rounded bg-amber-50 px-2 py-1.5 text-xs text-amber-700 dark:bg-amber-950/30 dark:text-amber-400">
          <AlertTriangle size={12} className="flex-shrink-0" />
          <span>
            Set mismatch — scanned {result.top_match.set_verification.ocr_number ?? "?"}/
            {result.top_match.set_verification.ocr_total ?? "?"}, expected #
            {result.top_match.set_verification.expected_number}/
            {result.top_match.set_verification.expected_total ?? "?"}
          </span>
        </div>
      )}

      {/* Prices */}
      <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
        {tcgMarket != null &&
          (tcgUrl ? (
            <a
              href={tcgUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-green-600 hover:underline dark:text-green-400"
            >
              TCG ${tcgMarket.toFixed(2)}
            </a>
          ) : (
            <span className="font-medium text-green-600 dark:text-green-400">TCG ${tcgMarket.toFixed(2)}</span>
          ))}
        {tcgAdjusted != null && tcgAdjusted !== tcgMarket && (
          <span className="font-medium text-green-600 dark:text-green-400">
            {listing?.condition} ${tcgAdjusted.toFixed(2)}
          </span>
        )}
        {listing && (
          <span className="inline-flex items-center gap-1 text-content-secondary">
            List
            <NumberInput
              value={listing.price ?? ""}
              onChange={(val) => onUpdateListing({ price: val })}
              step={0.01}
              min={0.01}
              placeholder="Auto"
              className="w-20"
            />
          </span>
        )}
        {ebay?.sold_median != null && (
          <span className="text-blue-600 dark:text-blue-400">
            eBay ${ebay.sold_median.toFixed(2)} <span className="text-content-faint">sold</span>
          </span>
        )}
        {ebay?.sold_median == null && ebay?.active_median != null && (
          <span className="text-blue-600 dark:text-blue-400">
            eBay ${ebay.active_median.toFixed(2)} <span className="text-content-faint">listed</span>
          </span>
        )}
      </div>

      {/* Condition & Finish */}
      {listing && (
        <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <div className="flex items-center gap-1.5">
            <span className="text-[10px] font-medium text-content-faint">Finish</span>
            <Select
              options={finishOptions}
              value={listing.finish}
              onChange={(val) => {
                if (val) onUpdateListing({ finish: val });
              }}
              isSearchable={false}
              isDisabled={finishOptions.length <= 1}
              compact
              className="w-44"
            />
            {result.finish_estimate && (
              <FinishEstimateBadge
                estimate={result.finish_estimate}
                currentFinish={listing.finish}
                availableFinishes={finishOptions.map((o) => o.value)}
                onApply={(finish) => onUpdateListing({ finish })}
              />
            )}
          </div>
          <div className="flex items-center gap-1.5">
            <span className="text-[10px] font-medium text-content-faint">Cond</span>
            <Select
              options={conditionOptions}
              value={listing.condition}
              onChange={(val) => {
                if (!val) return;
                const opt = CONDITIONS.find((c) => c.label === val);
                if (opt) onUpdateListing({ condition: opt.label, condition_id: opt.id });
              }}
              isSearchable={false}
              compact
              className="w-24 flex-shrink-0"
            />
            {result.condition_estimate && (
              <ConditionEstimateBadge
                estimate={result.condition_estimate}
                currentCondition={listing.condition}
                onApply={(condition) => {
                  const opt = CONDITIONS.find((c) => c.label === condition);
                  if (opt) onUpdateListing({ condition: opt.label, condition_id: opt.id });
                }}
              />
            )}
          </div>
          <div className="flex items-center gap-1.5">
            <span className="text-[10px] font-medium text-content-faint">Lang</span>
            <Select
              options={LANGUAGE_OPTIONS}
              value={cardLanguage}
              onChange={(val) => {
                if (val) onUpdateListing({ language: val });
              }}
              isSearchable={false}
              compact
              className="w-32 flex-shrink-0"
            />
          </div>
          <button
            type="button"
            onClick={() => onUpdateListing({ use_catalog_images: !listing.use_catalog_images })}
            disabled={!hasCatalogArt}
            title={
              hasCatalogArt
                ? "List the catalog art instead of this card's scans — for a scan the stock picture beats"
                : "No catalog image for this printing — nothing to list in place of the scans"
            }
            className={`flex flex-shrink-0 items-center gap-1 rounded-md px-1.5 py-1 text-[11px] transition-colors disabled:pointer-events-none disabled:opacity-30 ${
              listing.use_catalog_images
                ? "bg-accent/20 text-accent"
                : "text-content-muted hover:bg-elevated hover:text-content-secondary"
            }`}
          >
            <Images size={13} />
            Catalog image
          </button>
        </div>
      )}

      {listing && pricedOffEnglish && tcgMarket != null && (
        <p className="mt-1.5 text-[11px] text-content-muted">
          No TCGplayer data for this language — price shown is the English printing's.
        </p>
      )}

      {listing && tcgMarket == null && (
        <p className="mt-1.5 text-[11px] text-content-muted">No market data for this printing — price it by hand.</p>
      )}

      {/* Existing/related eBay listing — only rendered when present, so an empty
          slot doesn't leave a gap above the Finish/Cond controls. */}
      {listing?.existing_listing ? (
        <div className="mt-2.5">
          <a
            href={`https://www.ebay.com/itm/${listing.existing_listing.ebay_item_id}`}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 rounded bg-orange-50 px-2 py-1 text-xs text-orange-700 hover:bg-orange-100 dark:bg-orange-950/30 dark:text-orange-400 dark:hover:bg-orange-950/50"
          >
            <span className="font-medium">
              Active listing
              {listing.existing_listing.price != null ? `: $${listing.existing_listing.price.toFixed(2)}` : ""}
            </span>
            <span className="text-orange-500 dark:text-orange-500/70">qty {listing.existing_listing.quantity}</span>
          </a>
        </div>
      ) : listing?.related_listings && listing.related_listings.length > 0 ? (
        <div className="mt-2.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-content-muted">
          <span>Related:</span>
          {listing.related_listings.slice(0, 3).map((rl) => (
            <a
              key={rl.ebay_item_id}
              href={`https://www.ebay.com/itm/${rl.ebay_item_id}`}
              target="_blank"
              rel="noopener noreferrer"
              className="text-orange-600/70 hover:text-orange-700 hover:underline dark:text-orange-400/60 dark:hover:text-orange-400"
            >
              {rl.finish && rl.finish !== listing.finish ? `${rl.finish} ` : ""}
              {rl.condition && rl.condition !== listing.condition ? `${rl.condition} ` : ""}
              {rl.price != null ? `$${rl.price.toFixed(2)}` : "—"}
            </a>
          ))}
        </div>
      ) : null}
    </div>
  );
}
