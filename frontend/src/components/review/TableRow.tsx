import ConfidenceBadge from "@/components/ConfidenceBadge";
import StorageBadge from "@/components/StorageBadge";
import NumberInput from "@/components/ui/NumberInput";
import Select, { type SelectOption } from "@/components/ui/Select";
import type { Action } from "@/hooks/useAppState";
import { guessFinish } from "@/hooks/useAppState.types";
import { formatScheduledTime, toDatetimeLocalValue } from "@/lib/format";
import { buildEbaySearchQuery, buildListingTitle, TITLE_MAX_LENGTH } from "@/lib/listingUtils";
import { getCardFullPreview } from "@/lib/sessionStorage";
import { getConditionAdjustedPrice, getVariantMarketPrice, getVariantTcgplayerUrl } from "@/pages/reviewUtils";
import type { CardEntry, EbayListingItem, EbayPriceResult } from "@/types";
import { CONDITIONS, displayName, getAvailableFinishes } from "@/types";
import { AlertTriangle, Calendar, Check, Clock3, Crown, Eye, Images, Loader2, Search, Trash2 } from "lucide-react";
import { forwardRef, memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ConditionEstimateBadge } from "./ConditionEstimateBadge";
import { EbayListingsPopover } from "./EbayListingsPopover";
import { FinishEstimateBadge } from "./FinishEstimateBadge";
import { conditionRowTint, finishStripeClass } from "./rowTint";
import { ScanDialog } from "./ScanDialog";
import { ZoomThumb } from "./ZoomThumb";

export interface TableRowProps {
  card: CardEntry;
  cardIds: string[];
  isSelected: boolean;
  isSidebarOpen: boolean;
  ebay?: EbayPriceResult;
  isFetchingEbay: boolean;
  conditionOptions: SelectOption[];
  dispatch: React.Dispatch<Action>;
  floorPrice: number;
  titleTemplate: string;
  setSidebarCardId: (id: string | null) => void;
  fetchEbayPrice: (card: CardEntry) => void;
  openPopoverCardId: string | null;
  setOpenPopoverCardId: (id: string | null) => void;
  tdClass: string;
  defaultCondition: string;
  defaultFinish: string;
  showQuantity: boolean;
  displayQuantity: number;
  isCardPublishing?: boolean;
  /** Waiting on the Card Kingdom buylist queue — excluded from every other channel. */
  isCardkingdomQueued?: boolean;
  sessionLanguage: string;
  rowIndex: number;
  onRowSelect: (rowIndex: number, shiftKey: boolean) => void;
  rescanStatus?: "queued" | "active";
  "data-index"?: number;
}

export const TableRow = memo(
  forwardRef<HTMLTableRowElement, TableRowProps>(function TableRow(
    {
      card,
      cardIds,
      isSelected,
      isSidebarOpen,
      ebay,
      isFetchingEbay,
      conditionOptions,
      dispatch,
      floorPrice,
      titleTemplate,
      setSidebarCardId,
      fetchEbayPrice,
      openPopoverCardId,
      setOpenPopoverCardId,
      tdClass,
      defaultCondition,
      defaultFinish,
      showQuantity,
      displayQuantity,
      isCardPublishing,
      isCardkingdomQueued,
      sessionLanguage,
      rowIndex,
      onRowSelect,
      rescanStatus,
      "data-index": dataIndex,
    },
    ref
  ) {
    const [editingSchedule, setEditingSchedule] = useState(false);
    const match = card.result?.top_match;
    const listing = card.listing;
    const [editingTitle, setEditingTitle] = useState(false);
    const [titleDraft, setTitleDraft] = useState("");
    const browseButtonRef = useRef<HTMLButtonElement>(null);
    const isPopoverOpen = openPopoverCardId === card.id;
    const [showScans, setShowScans] = useState(false);
    const [fullFront, setFullFront] = useState<string | null>(null);
    const [fullBack, setFullBack] = useState<string | null>(null);
    useEffect(() => {
      if (!showScans) return;
      let cancelled = false;
      // Intentionally silent: preview loading is best-effort, failure is non-critical
      getCardFullPreview(card.id)
        .then((url) => {
          if (!cancelled && url) setFullFront(url);
        })
        .catch(() => {
          /* best-effort preview */
        });
      getCardFullPreview(`${card.id}_back`)
        .then((url) => {
          if (!cancelled && url) setFullBack(url);
        })
        .catch(() => {
          /* best-effort preview */
        });
      return () => {
        cancelled = true;
      };
    }, [showScans, card.id]);

    const finishOptions = useMemo<SelectOption[]>(() => {
      const available = getAvailableFinishes(listing?.card);
      return available.map((f) => ({ label: f, value: f }));
    }, [listing?.card]);

    const onToggleSelect = useCallback(
      (e: React.MouseEvent<HTMLInputElement>) => {
        onRowSelect(rowIndex, e.shiftKey);
      },
      [rowIndex, onRowSelect]
    );

    const onUpdateListing = useCallback(
      (listingUpdate: Partial<EbayListingItem>) => {
        for (const id of cardIds) {
          dispatch({ type: "UPDATE_LISTING", id, listing: listingUpdate });
        }
      },
      [cardIds, dispatch]
    );

    const onRemove = useCallback(() => {
      for (const id of cardIds) {
        dispatch({ type: "REMOVE_CARD", id });
      }
    }, [cardIds, dispatch]);

    const onOpenSidebar = useCallback(() => setSidebarCardId(card.id), [card.id, setSidebarCardId]);

    const onFetchEbay = useCallback(() => {
      fetchEbayPrice(card);
      setOpenPopoverCardId(card.id);
    }, [card, fetchEbayPrice, setOpenPopoverCardId]);

    const onUseEbayPrice = useCallback(
      (p: number | null | undefined) => {
        if (p == null) return;
        const price = Math.max(floorPrice, p);
        for (const id of cardIds) {
          dispatch({ type: "UPDATE_LISTING", id, listing: { price } });
        }
      },
      [cardIds, floorPrice, dispatch]
    );

    const onTogglePopover = useCallback(
      () => setOpenPopoverCardId(isPopoverOpen ? null : card.id),
      [card.id, isPopoverOpen, setOpenPopoverCardId]
    );

    const onClosePopover = useCallback(() => setOpenPopoverCardId(null), [setOpenPopoverCardId]);

    if (!match || !listing) return null;

    const displayTitle = listing.custom_title || buildListingTitle(card, titleTemplate, sessionLanguage);

    // "AUTO changed it" is derived, not stored: an estimate exists, the applied
    // value still matches it, and it differs from the value the default settings
    // would have pre-filled (see createListingFromResult).
    const condEst = card.result?.condition_estimate;
    const conditionAutoChanged =
      !!condEst && listing.condition === condEst.condition && listing.condition !== defaultCondition;
    const finEst = card.result?.finish_estimate;
    const finishAutoChanged =
      (!defaultFinish || defaultFinish === "auto") &&
      !!finEst &&
      listing.finish === finEst.finish &&
      listing.finish !== guessFinish(listing.card);
    const autoRingClass = "rounded-md ring-2 ring-amber-400/60 dark:ring-amber-500/50";
    const autoRingTitle = "Set by scan AUTO (differs from your default)";

    const rowTint = isSelected ? "bg-accent/5" : conditionRowTint(listing.condition) || "bg-transparent";
    const rowStripe = finishStripeClass(listing.finish);

    const startEditTitle = () => {
      setTitleDraft(displayTitle);
      setEditingTitle(true);
    };

    const commitTitle = () => {
      setEditingTitle(false);
      const generated = buildListingTitle(card, titleTemplate, sessionLanguage);
      const trimmed = titleDraft.trim().slice(0, TITLE_MAX_LENGTH);
      onUpdateListing({ custom_title: trimmed === generated ? undefined : trimmed || undefined });
    };

    return (
      <tr
        ref={ref}
        data-index={dataIndex}
        data-card-id={card.id}
        className={`group/row transition-colors hover:bg-elevated/40 ${rowTint} ${rowStripe} ${
          isSidebarOpen ? "!bg-accent/8 outline outline-2 outline-offset-[-2px] outline-accent" : ""
        } ${isCardkingdomQueued ? "opacity-60" : ""}`}
      >
        {/* Checkbox */}
        <td className="px-1 py-1.5">
          <div className="flex flex-col items-center gap-1">
            <input
              type="checkbox"
              checked={isSelected}
              onChange={() => {}}
              onClick={onToggleSelect}
              className="h-3.5 w-3.5 rounded border-border-input bg-transparent text-accent focus:ring-accent focus:ring-offset-surface"
            />
            {rescanStatus === "active" ? (
              <span title="Rescanning now">
                <Loader2 size={12} className="animate-spin text-accent" />
              </span>
            ) : rescanStatus === "queued" ? (
              <span title="Waiting in rescan queue">
                <Clock3 size={12} className="text-amber-500" />
              </span>
            ) : isCardkingdomQueued ? (
              <span title="On the Card Kingdom buylist queue — held back from eBay and TCGplayer">
                <Crown size={12} className="text-amber-400" />
              </span>
            ) : listing.ebay_published ? (
              <span title={listing.ebay_listing_id ? `Listed: ${listing.ebay_listing_id}` : "Published to eBay"}>
                <Check size={12} className="text-green-500" strokeWidth={3} />
              </span>
            ) : isCardPublishing ? (
              <Loader2 size={12} className="animate-spin text-content-muted" />
            ) : null}
            {listing.use_catalog_images && (
              <span title="Listing the catalog art instead of this card's scans">
                <Images size={12} className="text-accent" />
              </span>
            )}
          </div>
        </td>

        {/* Combined scan + match images */}
        <td className="px-2 py-1.5">
          <div className="group flex gap-1">
            <ZoomThumb src={card.preview} alt="Scan" cardId={card.id} />
            <ZoomThumb
              src={match.card.image_url_small}
              hoverSrc={match.card.image_url_large}
              alt={displayName(match.card)}
              onClick={onOpenSidebar}
            />
          </div>
        </td>

        {/* Listing title (editable) */}
        <td className={tdClass}>
          <div className="group/title relative">
            <textarea
              rows={3}
              value={editingTitle ? titleDraft : displayTitle}
              readOnly={!editingTitle}
              onChange={(e) => setTitleDraft(e.target.value.replace(/\n/g, "").slice(0, TITLE_MAX_LENGTH))}
              onClick={() => {
                if (!editingTitle) startEditTitle();
              }}
              onFocus={() => {
                if (!editingTitle) startEditTitle();
              }}
              onBlur={commitTitle}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitTitle();
                }
                if (e.key === "Escape") setEditingTitle(false);
              }}
              maxLength={TITLE_MAX_LENGTH}
              className={`w-full cursor-text resize-none rounded-lg border px-1.5 py-1 text-sm leading-snug text-content-primary outline-none ${
                editingTitle ? "border-accent bg-elevated ring-1 ring-accent" : "border-transparent bg-transparent"
              }`}
            />
            {editingTitle && (
              <span
                className={`pointer-events-none absolute bottom-1 right-2 text-[10px] ${
                  titleDraft.length >= TITLE_MAX_LENGTH ? "text-red-600 dark:text-red-400" : "text-content-faint"
                }`}
              >
                {titleDraft.length}/{TITLE_MAX_LENGTH}
              </span>
            )}
            {!editingTitle && card.storage && (
              <StorageBadge locationLabel={card.storage.locationLabel} position={card.storage.position} />
            )}
          </div>
        </td>

        {/* Listing Price */}
        <td className={`${tdClass} text-right`}>
          <NumberInput
            value={listing.price ?? ""}
            onChange={(val) => onUpdateListing({ price: val })}
            step={0.01}
            min={0.01}
            placeholder="Auto"
            className="w-20"
          />
          {listing.existing_listing && (
            <a
              href={`https://www.ebay.com/itm/${listing.existing_listing.ebay_item_id}`}
              target="_blank"
              rel="noopener noreferrer"
              className="mt-0.5 block text-[10px] font-medium text-orange-600 hover:underline dark:text-orange-400"
              title={listing.existing_listing.title}
            >
              Listed
            </a>
          )}
        </td>

        {/* Finish */}
        <td className={`${tdClass} hidden md:table-cell`}>
          <div className="flex flex-col items-start gap-0.5">
            <div
              className={`w-full min-w-0 ${finishAutoChanged ? autoRingClass : ""}`}
              title={finishAutoChanged ? autoRingTitle : undefined}
            >
              <Select
                className="w-full min-w-0"
                options={finishOptions}
                value={listing.finish}
                onChange={(val) => {
                  if (val) {
                    onUpdateListing({ finish: val });
                  }
                }}
                isSearchable={false}
                isDisabled={finishOptions.length <= 1}
                compact
              />
            </div>
            {card.result?.finish_estimate && (
              <FinishEstimateBadge
                estimate={card.result.finish_estimate}
                currentFinish={listing.finish}
                availableFinishes={finishOptions.map((o) => o.value)}
                onApply={(finish) => onUpdateListing({ finish })}
              />
            )}
          </div>
        </td>

        {/* TCG Market Price */}
        <td className={`${tdClass} hidden text-right font-mono font-medium tabular-nums md:table-cell`}>
          {(() => {
            const nm = getVariantMarketPrice(match.card, listing.finish);
            if (nm == null) return <span className="text-content-faint">--</span>;
            const adj = getConditionAdjustedPrice(match.card, listing.finish, listing.condition);
            const tcgUrl = getVariantTcgplayerUrl(match.card, listing.finish);
            const nmEl = tcgUrl ? (
              <a
                href={tcgUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="text-green-600 hover:underline dark:text-green-400"
              >
                ${nm.toFixed(2)}
              </a>
            ) : (
              <span className="text-green-600 dark:text-green-400">${nm.toFixed(2)}</span>
            );
            // NM (or unknown) condition: adjusted equals market, show a single line.
            if (adj == null || adj === nm) return nmEl;
            return (
              <div className="flex flex-col items-end leading-tight">
                <span>
                  {nmEl} <span className="text-[10px] text-content-faint">NM</span>
                </span>
                <span className="text-green-600 dark:text-green-400">
                  ${adj.toFixed(2)} <span className="text-[10px] text-content-faint">{listing.condition}</span>
                </span>
              </div>
            );
          })()}
        </td>

        {/* eBay Prices */}
        <td className={`${tdClass} hidden text-right md:table-cell`}>
          {ebay && !isFetchingEbay && (
            <div className="space-y-0.5">
              {ebay.sold_median != null ? (
                <button
                  onClick={() => onUseEbayPrice(ebay.sold_median)}
                  className="block w-full text-right text-xs font-medium text-blue-600 hover:text-blue-300 dark:text-blue-400"
                  title={`Sold median (${ebay.sold_count} sold). Click to use.`}
                >
                  ${ebay.sold_median.toFixed(2)} <span className="text-content-faint">sold</span>
                </button>
              ) : ebay.active_median != null ? (
                <button
                  onClick={() => onUseEbayPrice(ebay.active_median)}
                  className="block w-full text-right text-xs font-medium text-blue-600 hover:text-blue-300 dark:text-blue-400"
                  title={`Active median (${ebay.active_listings} listed). Click to use.`}
                >
                  ${ebay.active_median.toFixed(2)} <span className="text-content-faint">listed</span>
                </button>
              ) : (
                <span className="text-xs text-content-faint">N/A</span>
              )}
            </div>
          )}
          <button
            ref={browseButtonRef}
            onClick={ebay ? onTogglePopover : onFetchEbay}
            className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium transition-all ${
              isPopoverOpen
                ? "bg-accent/15 text-accent"
                : ebay
                  ? "text-content-muted hover:bg-elevated hover:text-content-secondary"
                  : "border border-border/60 px-2 py-1 text-content-muted hover:border-accent/40 hover:bg-accent/5 hover:text-accent"
            }`}
            title={ebay ? "Browse eBay listings" : "Fetch eBay prices"}
          >
            {isFetchingEbay ? <Loader2 size={10} className="animate-spin" /> : <Search size={10} />}
            {ebay ? "Browse" : "eBay"}
          </button>
          {isPopoverOpen && match && (
            <EbayListingsPopover
              q={buildEbaySearchQuery(card)}
              defaultQuery={displayTitle}
              anchorRef={browseButtonRef}
              onUsePrice={(p) => {
                onUseEbayPrice(p);
                onClosePopover();
              }}
              onClose={onClosePopover}
            />
          )}
        </td>

        {/* Condition */}
        <td className={tdClass}>
          <div className="flex flex-col items-start gap-0.5">
            <div className="flex w-full items-center gap-1">
              <div
                className={`min-w-0 flex-1 ${conditionAutoChanged ? autoRingClass : ""}`}
                title={conditionAutoChanged ? autoRingTitle : undefined}
              >
                <Select
                  className="w-full min-w-0"
                  options={conditionOptions}
                  value={listing.condition}
                  onChange={(val) => {
                    if (!val) return;
                    const opt = CONDITIONS.find((c) => c.label === val);
                    if (opt) {
                      onUpdateListing({ condition: opt.label, condition_id: opt.id });
                    }
                  }}
                  isSearchable={false}
                  compact
                />
              </div>
              {card.backPreview && (
                <button
                  onClick={() => setShowScans((v) => !v)}
                  className="rounded p-0.5 text-content-muted hover:bg-elevated hover:text-content-secondary"
                  title="Inspect front & back scans"
                >
                  <Eye size={14} />
                </button>
              )}
            </div>
            {card.result?.condition_estimate && (
              <ConditionEstimateBadge
                estimate={card.result.condition_estimate}
                currentCondition={listing.condition}
                onApply={(condition) => {
                  const opt = CONDITIONS.find((c) => c.label === condition);
                  if (opt) {
                    onUpdateListing({ condition: opt.label, condition_id: opt.id });
                  }
                }}
              />
            )}
          </div>
          {showScans && (
            <ScanDialog
              card={card}
              fullFront={fullFront}
              fullBack={fullBack}
              dispatch={dispatch}
              onClose={() => setShowScans(false)}
            />
          )}
        </td>

        {/* Confidence */}
        <td className={`${tdClass} hidden md:table-cell`}>
          <div className="flex items-center gap-1">
            <ConfidenceBadge confidence={match.confidence} showLabel={false} />
            {match.set_verification?.verified === false && (
              <span title="Set symbol mismatch — this card may be from a different set">
                <AlertTriangle size={13} className="text-amber-500" />
              </span>
            )}
          </div>
        </td>

        {/* Scheduled Upload Time */}
        <td className={`${tdClass} hidden md:table-cell`}>
          {editingSchedule ? (
            <input
              type="datetime-local"
              defaultValue={listing.scheduled_upload_time ? toDatetimeLocalValue(listing.scheduled_upload_time) : ""}
              onBlur={(e) => {
                setEditingSchedule(false);
                const val = e.target.value;
                onUpdateListing({
                  scheduled_upload_time: val ? new Date(val).toISOString() : undefined,
                });
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                if (e.key === "Escape") setEditingSchedule(false);
              }}
              className="input-field w-44 py-1 text-xs"
              autoFocus
            />
          ) : (
            <button
              onClick={() => setEditingSchedule(true)}
              className="group/sched flex items-center gap-1 text-left"
              title={
                listing.scheduled_upload_time
                  ? new Date(listing.scheduled_upload_time).toLocaleString()
                  : "Click to schedule"
              }
            >
              {listing.scheduled_upload_time ? (
                <span className="whitespace-nowrap text-xs text-content-secondary">
                  {formatScheduledTime(listing.scheduled_upload_time)}
                </span>
              ) : (
                <span className="flex items-center gap-1 text-xs text-content-faint">
                  <Calendar size={11} className="opacity-0 transition-opacity group-hover/row:opacity-100" />
                  <span className="opacity-0 transition-opacity group-hover/row:opacity-100">Schedule</span>
                  <span className="group-hover/row:hidden">--</span>
                </span>
              )}
            </button>
          )}
        </td>

        {/* Quantity (only when combining duplicates) */}
        {showQuantity && (
          <td className={`${tdClass} text-center`}>
            <span className="inline-flex h-6 min-w-[1.5rem] items-center justify-center rounded-full bg-elevated px-2 text-xs font-medium tabular-nums text-content-secondary">
              {displayQuantity}
            </span>
          </td>
        )}

        {/* Delete */}
        <td className="px-2 py-2">
          <button
            onClick={onRemove}
            className="rounded p-1 text-content-faint hover:bg-red-50 hover:text-red-600 dark:text-red-400 dark:hover:bg-red-950"
          >
            <Trash2 size={14} />
          </button>
        </td>
      </tr>
    );
  })
);
