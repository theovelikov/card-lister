import ConfidenceBadge from "@/components/ConfidenceBadge";
import StorageBadge from "@/components/StorageBadge";
import NumberInput from "@/components/ui/NumberInput";
import Select from "@/components/ui/Select";
import { buildListingTitle, TITLE_MAX_LENGTH } from "@/lib/listingUtils";
import { getCardFullPreview } from "@/lib/sessionStorage";
import type { EbayListingItem } from "@/types";
import { CONDITIONS, displayName } from "@/types";
import { AlertTriangle, Check, ChevronRight, Clock3, Crown, Images, Loader2, Trash2 } from "lucide-react";
import { forwardRef, memo, useCallback, useEffect, useState } from "react";
import { ConditionEstimateBadge } from "./ConditionEstimateBadge";
import { conditionRowTint, finishStripeClass } from "./rowTint";
import { ScanDialog } from "./ScanDialog";
import type { TableRowProps } from "./TableRow";
import { ZoomThumb } from "./ZoomThumb";

/**
 * One review row as a card, for phones.
 *
 * The desktop table cannot survive at 390px: its always-visible columns carry
 * 381px of hard pixel widths, so the title column — the actual content — is
 * squeezed to zero and `table-layout: fixed` spills every cell over its
 * neighbour. Rather than fight that with breakpoints, phones get this instead.
 *
 * Deliberately narrower in scope than the table row. Finish, TCG market price,
 * confidence detail and scheduling are not here; they live one tap away in the
 * match sidebar, which is already full-screen on mobile. What stays is what you
 * actually do while holding a stack of cards: read the title, fix the price,
 * fix the condition, and delete a bad scan.
 */
export const MobileReviewCard = memo(
  forwardRef<HTMLDivElement, TableRowProps>(function MobileReviewCard(
    {
      card,
      cardIds,
      isSelected,
      isSidebarOpen,
      conditionOptions,
      dispatch,
      titleTemplate,
      setSidebarCardId,
      defaultCondition,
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
    const match = card.result?.top_match;
    const listing = card.listing;
    const [editingTitle, setEditingTitle] = useState(false);
    const [titleDraft, setTitleDraft] = useState("");
    const [showScans, setShowScans] = useState(false);
    const [fullFront, setFullFront] = useState<string | null>(null);
    const [fullBack, setFullBack] = useState<string | null>(null);

    useEffect(() => {
      if (!showScans) return;
      let cancelled = false;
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

    if (!match || !listing) return null;

    const displayTitle = listing.custom_title || buildListingTitle(card, titleTemplate, sessionLanguage);

    const condEst = card.result?.condition_estimate;
    const conditionAutoChanged =
      !!condEst && listing.condition === condEst.condition && listing.condition !== defaultCondition;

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

    const tint = isSelected ? "bg-accent/10" : conditionRowTint(listing.condition) || "bg-surface";

    return (
      <div
        ref={ref}
        data-index={dataIndex}
        data-card-id={card.id}
        className={`relative overflow-hidden rounded-xl border ${
          isSidebarOpen ? "border-accent ring-2 ring-accent/40" : "border-border"
        } ${tint} ${finishStripeClass(listing.finish)} ${isCardkingdomQueued ? "opacity-60" : ""}`}
      >
        <div className="flex flex-col gap-2 p-2.5">
          {/* Identity: the two scans and the title, side by side. Everything
              you act on moved to the row below, so the space beside the
              thumbnails is no longer half empty. */}
          <div className="flex gap-2.5">
            {/* Scan and match. Tapping the scan opens the full-size viewer —
                on a phone the thumbnail is far too small to read a set number
                off, which is the whole job here. */}
            <div className="flex shrink-0 gap-1">
              <ZoomThumb
                src={card.preview}
                alt="Scan"
                cardId={card.id}
                sizeClass="h-[5.5rem] w-[3.9rem]"
                onClick={() => setShowScans(true)}
              />
              <ZoomThumb
                src={match.card.image_url_small}
                alt={displayName(match.card)}
                sizeClass="h-[5.5rem] w-[3.9rem]"
                onClick={onOpenSidebar}
              />
            </div>

            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <div className="flex items-start gap-1">
                <textarea
                  rows={editingTitle ? 4 : 3}
                  value={editingTitle ? titleDraft : displayTitle}
                  readOnly={!editingTitle}
                  onChange={(e) => setTitleDraft(e.target.value.replace(/\n/g, "").slice(0, TITLE_MAX_LENGTH))}
                  onClick={() => {
                    if (!editingTitle) startEditTitle();
                  }}
                  onBlur={commitTitle}
                  maxLength={TITLE_MAX_LENGTH}
                  className={`w-full resize-none rounded-lg border px-1.5 py-0.5 text-[14px] leading-[1.3] text-content-primary outline-none ${
                    editingTitle ? "border-accent bg-elevated ring-1 ring-accent" : "border-transparent bg-transparent"
                  }`}
                />
                <button
                  onClick={onRemove}
                  aria-label="Delete card"
                  className="-mr-0.5 -mt-0.5 shrink-0 rounded-lg p-2 text-content-faint hover:bg-elevated hover:text-red-500"
                >
                  <Trash2 size={17} />
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-1">
                <ConfidenceBadge confidence={match.confidence} showLabel={false} />
                {match.set_verification?.verified === false && (
                  <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 px-1.5 py-0.5 text-[11px] font-medium text-amber-600 dark:text-amber-400">
                    <AlertTriangle size={11} /> Set mismatch
                  </span>
                )}
                {rescanStatus === "active" && (
                  <span className="inline-flex items-center gap-1 text-[11px] text-accent">
                    <Loader2 size={11} className="animate-spin" /> Rescanning
                  </span>
                )}
                {rescanStatus === "queued" && (
                  <span className="inline-flex items-center gap-1 text-[11px] text-amber-500">
                    <Clock3 size={11} /> Queued
                  </span>
                )}
                {isCardPublishing && (
                  <span className="inline-flex items-center gap-1 text-[11px] text-content-muted">
                    <Loader2 size={11} className="animate-spin" /> Publishing
                  </span>
                )}
                {listing.ebay_published && (
                  <span className="inline-flex items-center gap-1 rounded bg-green-500/15 px-1.5 py-0.5 text-[11px] font-medium text-green-600 dark:text-green-400">
                    <Check size={11} strokeWidth={3} /> Listed
                  </span>
                )}
                {isCardkingdomQueued && (
                  <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 px-1.5 py-0.5 text-[11px] font-medium text-amber-600 dark:text-amber-400">
                    <Crown size={11} /> Buylist queue
                  </span>
                )}
                {listing.use_catalog_images && (
                  <span className="inline-flex items-center gap-1 rounded bg-accent/15 px-1.5 py-0.5 text-[11px] font-medium text-accent">
                    <Images size={11} /> Catalog image
                  </span>
                )}
                {card.storage && (
                  <StorageBadge locationLabel={card.storage.locationLabel} position={card.storage.position} inline />
                )}
                {/* Amber "scan: LP" chip, or a muted "auto" when the dropdown
                  already matches the estimate. Replaces the two-line sentence
                  this card used to spend on the same fact. */}
                {card.result?.condition_estimate && (
                  <ConditionEstimateBadge
                    estimate={card.result.condition_estimate}
                    currentCondition={listing.condition}
                    onApply={(condition) => {
                      const opt = CONDITIONS.find((c) => c.label === condition);
                      if (opt) onUpdateListing({ condition: opt.label, condition_id: opt.id });
                    }}
                  />
                )}
              </div>
            </div>
          </div>

          {/* Everything you touch, on one full-width row. Beside the
              thumbnails these fields were 93px wide; here they're ~130px and
              44px tall, and the dead column under the scans is gone. */}
          <div className="flex items-stretch gap-1.5">
            <label className="flex min-h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-overlay/[0.03]">
              <span className="sr-only">Select card</span>
              <input
                type="checkbox"
                checked={isSelected}
                onChange={() => {}}
                onClick={(e) => onRowSelect(rowIndex, e.shiftKey)}
                className="h-5 w-5 rounded border-border-input bg-transparent text-accent focus:ring-accent focus:ring-offset-surface"
              />
            </label>
            <div className="min-w-0 flex-1">
              <NumberInput
                value={listing.price ?? ""}
                onChange={(val) => onUpdateListing({ price: val })}
                step={0.01}
                min={0.01}
                placeholder="Price"
                prefix="$"
              />
            </div>
            <div className={`min-w-0 flex-1 ${conditionAutoChanged ? "rounded-md ring-2 ring-amber-400/60" : ""}`}>
              <Select
                className="w-full min-w-0"
                options={conditionOptions}
                value={listing.condition}
                onChange={(val) => {
                  if (!val) return;
                  const opt = CONDITIONS.find((c) => c.label === val);
                  if (opt) onUpdateListing({ condition: opt.label, condition_id: opt.id });
                }}
                isSearchable={false}
              />
            </div>
            <button
              onClick={onOpenSidebar}
              aria-label="Match details"
              className="flex min-h-11 w-11 shrink-0 items-center justify-center rounded-lg border border-border bg-elevated/40 text-content-secondary"
            >
              <ChevronRight size={19} />
            </button>
          </div>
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
      </div>
    );
  })
);
