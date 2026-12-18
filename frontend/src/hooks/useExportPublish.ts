import type { Action } from "@/hooks/useAppState";
import type { CardkingdomValidation } from "@/lib/api";
import {
  addToCardkingdomQueue,
  bulkPublishToEbay,
  exportCsv,
  exportTcgplayerCsv,
  getEbayPublishStatus,
  validateCardkingdomBuylist,
} from "@/lib/api";
import { cardkingdomExportItems, downloadCardkingdomCsv } from "@/lib/cardkingdomExport";
import { blobToDataURL, getCardFullPreview } from "@/lib/sessionStorage";
import { describeSkippedCards, type TcgplayerSkippedCard } from "@/lib/tcgplayerSkipped";
import type { CardEntry, CsvExportPlatform, EbayExportSettings, EbayListingItem, ExportPlatform } from "@/types";
import { displayName } from "@/types";
import { useCallback, useEffect, useState } from "react";

export function missingPhotosNotice(count: number): string | null {
  if (count <= 0) return null;
  const cards = count === 1 ? "1 card has" : `${count} cards have`;
  return `${cards} no photo in this CSV. Add photos to ${count === 1 ? "it" : "them"} in eBay before listing.`;
}

export function useExportPublish({
  effectiveListings,
  settings,
  cards,
  dispatch,
  language = "en",
  sessionId,
  useCatalogImages = false,
  onExported,
  onQueuedForCardkingdom,
}: {
  effectiveListings: EbayListingItem[];
  settings: EbayExportSettings;
  cards: CardEntry[];
  dispatch: React.Dispatch<Action>;
  language?: string;
  sessionId?: string;
  /** List the matched card's catalog art plus a stock card back instead of the scans. */
  useCatalogImages?: boolean;
  onExported?: (platform: ExportPlatform) => void;
  /** Queued cards leave the session's export set, so Review re-reads the queue. */
  onQueuedForCardkingdom?: () => void;
}) {
  const [isExporting, setIsExporting] = useState(false);
  const [exportingPlatform, setExportingPlatform] = useState<CsvExportPlatform | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const [cardkingdomPreflight, setCardkingdomPreflight] = useState<CardkingdomValidation | null>(null);
  const [cardkingdomQueued, setCardkingdomQueued] = useState<{
    cards: number;
    added: number;
    updated: number;
    total: number;
  } | null>(null);
  const [ebayConnected, setEbayConnected] = useState<boolean | null>(null);
  const [isPublishing, setIsPublishing] = useState(false);
  const [publishingCardIds, setPublishingCardIds] = useState<Set<string>>(new Set());
  const [publishProgress, setPublishProgress] = useState<{
    total: number;
    completed: number;
    errors: number;
    skippedDuplicates?: number;
    currentCard: string | null;
  } | null>(null);
  const [publishSummary, setPublishSummary] = useState<{
    total: number;
    published: number;
    errors: number;
    skipped?: number;
    skippedDuplicates?: number;
    deferred?: number;
  } | null>(null);
  const [imageUploadErrors, setImageUploadErrors] = useState<
    { cardName: string; cardNumber: string; setName: string; error: string }[]
  >([]);
  const [publishConfirmPending, setPublishConfirmPending] = useState(false);
  const [unscheduledInfo, setUnscheduledInfo] = useState<{ unscheduled: number; total: number }>({
    unscheduled: 0,
    total: 0,
  });

  useEffect(() => {
    getEbayPublishStatus()
      .then((s) => setEbayConnected(s.can_publish))
      .catch(() => setEbayConnected(false));
  }, []);

  const handleCsvDownload = async (platform: CsvExportPlatform) => {
    if (effectiveListings.length === 0) return;
    setIsExporting(true);
    setExportingPlatform(platform);
    setExportError(null);
    setExportNotice(null);
    try {
      let listings = effectiveListings;
      if (platform === "cardkingdom") {
        setCardkingdomPreflight(await validateCardkingdomBuylist(listings, language));
        return;
      }
      if (platform === "ebay") {
        const now = Date.now();
        listings = effectiveListings.filter(
          (l) => !l.scheduled_upload_time || new Date(l.scheduled_upload_time).getTime() >= now
        );
        if (listings.length === 0) {
          setExportError("All listings have expired scheduled times. Update or clear the schedules before exporting.");
          setIsExporting(false);
          setExportingPlatform(null);
          return;
        }
      }
      const base = platform === "tcgplayer" ? "tcgplayer_pokemon_inventory" : "ebay_pokemon_listings";
      const downloadName = `${base}_${new Date().toISOString().slice(0, 10)}.csv`;
      let blob: Blob;
      let skipped: TcgplayerSkippedCard[] = [];
      let skippedTotal = 0;
      if (platform === "tcgplayer") {
        ({ blob, skipped, skippedTotal } = await exportTcgplayerCsv(
          listings,
          settings,
          language,
          true,
          sessionId,
          undefined,
          downloadName
        ));
      } else {
        const exported = await exportCsv(listings, settings);
        blob = exported.blob;
        setExportNotice(missingPhotosNotice(exported.cardsWithoutPhotos));
      }
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = downloadName;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      if (skippedTotal > 0) setExportError(describeSkippedCards(skipped, skippedTotal));
      onExported?.(platform);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : "Export failed");
    } finally {
      setIsExporting(false);
      setExportingPlatform(null);
    }
  };

  /**
   * Finish a Card Kingdom preflight: park the picked cards on the buylist
   * queue (the default — one big order beats a dribble of small ones), or
   * download a CSV for just this session when the user asks for it outright.
   */
  const confirmCardkingdomExport = async (itemIndexes?: Set<number>, action: "queue" | "download" = "queue") => {
    if (!cardkingdomPreflight) return;
    // Queueing keeps the full quantity: Card Kingdom's buy limits are re-checked
    // when the queue is exported, and by then they may be buying more again.
    const listings =
      action === "queue"
        ? cardkingdomPreflight.results
            .filter((result) => result.accepted_quantity > 0 && (!itemIndexes || itemIndexes.has(result.item_index)))
            .map((result) => effectiveListings[result.item_index])
        : cardkingdomExportItems(cardkingdomPreflight, effectiveListings, itemIndexes);
    if (listings.length === 0) return;
    setIsExporting(true);
    setExportingPlatform("cardkingdom");
    setExportError(null);
    setCardkingdomQueued(null);
    try {
      if (action === "queue") {
        const result = await addToCardkingdomQueue(listings);
        setCardkingdomQueued({ ...result, cards: listings.length });
        onQueuedForCardkingdom?.();
      } else {
        await downloadCardkingdomCsv(listings, language);
      }
      setCardkingdomPreflight(null);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : action === "queue" ? "Queueing failed" : "Export failed");
    } finally {
      setIsExporting(false);
      setExportingPlatform(null);
    }
  };

  const doEbayPublish = useCallback(async () => {
    const unpublishedListings = effectiveListings.filter((l) => !l.ebay_published);
    if (unpublishedListings.length === 0) return;

    const now = Date.now();
    const expiredCount = unpublishedListings.filter(
      (l) => l.scheduled_upload_time && new Date(l.scheduled_upload_time).getTime() < now
    ).length;
    const validListings = unpublishedListings.filter(
      (l) => !l.scheduled_upload_time || new Date(l.scheduled_upload_time).getTime() >= now
    );

    if (validListings.length === 0) {
      setExportError("All listings have expired scheduled times. Update or clear the schedules before publishing.");
      return;
    }

    setIsPublishing(true);
    setExportError(null);
    setPublishSummary(null);
    setImageUploadErrors([]);
    setPublishingCardIds(new Set(validListings.flatMap((l) => l.entryIds)));
    setPublishProgress({ total: validListings.length, completed: 0, errors: 0, currentCard: null });

    try {
      const cardsByEntryId = new Map(cards.map((c) => [c.id, c]));

      async function resolveImage(blobUrl: string | undefined, idbKey: string): Promise<string | undefined> {
        const fullRes = await getCardFullPreview(idbKey);
        const url = fullRes || blobUrl;
        if (!url) return undefined;
        if (url.startsWith("blob:")) {
          const resp = await fetch(url);
          const blob = await resp.blob();
          return blobToDataURL(blob);
        }
        return url;
      }

      async function withScanImages(listing: EbayListingItem): Promise<EbayListingItem> {
        // Use the first entryId to resolve images for this listing
        const entry = cardsByEntryId.get(listing.entryIds[0] ?? "");
        const id = entry?.id ?? "";
        const [front_image_b64, back_image_b64] = await Promise.all([
          resolveImage(entry?.preview, id),
          resolveImage(entry?.backPreview, `${id}_back`),
        ]);
        return { ...listing, front_image_b64, back_image_b64 };
      }

      // With catalog images the server supplies the pictures, so skip reading the
      // full-res scans out of IndexedDB and posting them as base64 altogether.
      // Per row (the modal toggle) or batch-wide (the header checkbox) — but only
      // where there is catalog art to swap in, so the server's fall-back-to-scans
      // path has scans to fall back to.
      const usesCatalog = (l: EbayListingItem) =>
        (useCatalogImages || l.use_catalog_images === true) && Boolean(l.card.image_url_large);
      const listingsWithImages = await Promise.all(
        validListings.map(async (l) => (usesCatalog(l) ? l : withScanImages(l)))
      );

      const skuToEntryIds = new Map(validListings.map((l) => [l.custom_label, l.entryIds]));

      const skuToName = new Map(validListings.map((l) => [l.custom_label, l.card.name]));

      const result = await bulkPublishToEbay(
        listingsWithImages,
        settings,
        language,
        (r) => {
          const entryIds = skuToEntryIds.get(r.sku);
          if (entryIds && entryIds.length > 0) {
            dispatch({
              type: "MARK_PUBLISHED",
              results: entryIds.map((eid) => ({ entry_id: eid, listing_id: r.listing_id })),
            });
            setPublishingCardIds((prev) => {
              const next = new Set(prev);
              for (const eid of entryIds) next.delete(eid);
              return next;
            });
          }
        },
        (r) => {
          setPublishProgress((prev) => {
            if (!prev) return prev;
            const isCompleted = r.status === "published" || r.status === "updated_existing";
            return {
              ...prev,
              completed: prev.completed + (isCompleted ? 1 : 0),
              errors: prev.errors + (r.status === "error" ? 1 : 0),
              skippedDuplicates: (prev.skippedDuplicates ?? 0) + (r.skipped_duplicate ? 1 : 0),
              currentCard: skuToName.get(r.sku) ?? null,
            };
          });
        },
        { useCatalogImages }
      );

      const imgErrors = result.results
        .filter((r) => r.status === "error" && r.error)
        .map((r) => {
          const listing = listingsWithImages.find((l) => l.custom_label === r.sku);
          return {
            cardName: listing ? displayName(listing.card) : "Unknown",
            cardNumber: listing?.card.number ?? "",
            setName: listing?.card.set_name ?? "",
            error: r.error ?? "Unknown error",
          };
        });

      if (imgErrors.length > 0) {
        setImageUploadErrors(imgErrors);
      }

      if (result.rate_limited) {
        setExportError(
          result.stop_reason ??
            `eBay's API call limit is exhausted. Publishing stopped with ${result.deferred ?? 0} cards left to retry.`
        );
      }

      setPublishProgress((prev) =>
        prev ? { ...prev, completed: result.published, errors: result.errors, currentCard: null } : prev
      );

      setPublishSummary({
        total: result.total + expiredCount,
        published: (result.published ?? 0) + (result.updated_existing ?? 0),
        errors: result.errors,
        skipped: expiredCount || undefined,
        skippedDuplicates: result.skipped_duplicates || undefined,
        deferred: result.deferred || undefined,
      });

      // Keep progress visible briefly so user sees 100%
      setTimeout(() => setPublishProgress(null), 3000);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : "Publish failed");
      setPublishProgress(null);
    } finally {
      setIsPublishing(false);
      setPublishingCardIds(new Set());
    }
  }, [effectiveListings, settings, cards, dispatch, language, useCatalogImages]);

  const handleEbayPublish = useCallback(() => {
    const unpublishedListings = effectiveListings.filter((l) => !l.ebay_published);
    if (unpublishedListings.length === 0) return;

    const now = Date.now();
    const validListings = unpublishedListings.filter(
      (l) => !l.scheduled_upload_time || new Date(l.scheduled_upload_time).getTime() >= now
    );
    const unscheduledCount = validListings.filter((l) => !l.scheduled_upload_time).length;

    if (unscheduledCount > 0) {
      setUnscheduledInfo({ unscheduled: unscheduledCount, total: validListings.length });
      setPublishConfirmPending(true);
      return;
    }

    doEbayPublish();
  }, [effectiveListings, doEbayPublish]);

  const handleConfirmPublish = useCallback(() => {
    setPublishConfirmPending(false);
    doEbayPublish();
  }, [doEbayPublish]);

  const handleCancelPublish = useCallback(() => {
    setPublishConfirmPending(false);
  }, []);

  return {
    isExporting,
    exportingPlatform,
    exportError,
    setExportError,
    exportNotice,
    setExportNotice,
    ebayConnected,
    isPublishing,
    publishingCardIds,
    publishSummary,
    setPublishSummary,
    imageUploadErrors,
    setImageUploadErrors,
    publishProgress,
    setPublishProgress,
    publishConfirmPending,
    unscheduledInfo,
    handleCsvDownload,
    cardkingdomPreflight,
    cardkingdomQueued,
    dismissCardkingdomQueued: () => setCardkingdomQueued(null),
    confirmCardkingdomExport,
    dismissCardkingdomPreflight: () => setCardkingdomPreflight(null),
    handleEbayPublish,
    handleConfirmPublish,
    handleCancelPublish,
  };
}
