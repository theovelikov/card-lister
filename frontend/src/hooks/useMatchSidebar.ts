import type { Action } from "@/hooks/useAppState.types";
import { FULL_CARD_QUAD, type CardAffine, type CardQuad, type Focal } from "@/lib/identityStrip";
import { lookupLanguage } from "@/lib/listingUtils";
import type { Card, CardEntry } from "@/types";
import { useCallback, useEffect } from "react";
import { useRotateCard } from "./useRotateCard";
import { prefetchScanCardQuads, useScanCardQuad } from "./useScanCardQuad";
import { prefetchScanMatchAlignments, useScanMatchAlignment } from "./useScanMatchAlignment";
import { useSidebarImages } from "./useSidebarImages";
import { useSidebarNav } from "./useSidebarNav";
import { useSidebarSearch } from "./useSidebarSearch";
import { useSplitPane } from "./useSplitPane";
import { useStripView } from "./useStripView";

export interface MatchSidebarState {
  splitPercent: number;
  isDraggingSplit: boolean;
  splitContainerRef: React.RefObject<HTMLDivElement | null>;
  setIsDraggingSplit: (v: boolean) => void;
  sidebarFullscreen: boolean;
  setSidebarFullscreen: (v: boolean | ((prev: boolean) => boolean)) => void;
  sidebarRef: React.RefObject<HTMLDivElement | null>;
  showBack: boolean;
  setShowBack: (v: boolean | ((prev: boolean) => boolean)) => void;
  scanImageUrl: string | null;
  scanImageLoaded: boolean;
  setScanImageLoaded: (v: boolean) => void;
  backScanImageUrl: string | null;
  backScanImageLoaded: boolean;
  setBackScanImageLoaded: (v: boolean) => void;
  matchImageUrl: string | null;
  matchImageUrlSmall: string | null;
  matchImageLoaded: boolean;
  setMatchImageLoaded: (v: boolean) => void;
  sidebarSearch: string;
  setSidebarSearch: (v: string) => void;
  sidebarSearchResults: Card[];
  setSidebarSearchResults: (v: Card[]) => void;
  sidebarSearchLoading: boolean;
  searchInputRef: React.RefObject<HTMLInputElement | null>;
  onRotate: (side: "front" | "back") => void;
  /**
   * Show a new URL for one card's cached scan — a rotation the sidebar did not
   * itself run. `previewValue` is what the card's preview holds now, which for
   * a server-side rotation is the unchanged path behind the cache-buster.
   */
  updateCachedImage: (key: string, url: string, previewValue?: string) => void;
  /** Move this card's cached scans to the other side, after a flip. */
  swapCachedImages: (cardId: string, nextPreview?: string, nextBackPreview?: string) => void;
  /** Where the card sits in each strip's image; null while being measured. */
  scanCardQuad: CardQuad | null;
  matchCardQuad: CardQuad | null;
  /** The residual scan-vs-catalog correction for the scan strip, if any. */
  scanStripAlignment: CardAffine | null;
  stripFocal: Focal;
  stripZoom: number;
  setStripFocal: (focal: Focal) => void;
  setStripZoom: (zoom: number) => void;
  resetStrip: () => void;
}

/** The matched card's image as the DB stores it: a CDN URL or /card-images path. */
const matchImageRef = (entry: CardEntry | null | undefined): string | undefined => {
  const card = entry?.result?.top_match?.card;
  return card?.image_url_large ?? card?.image_url_small ?? undefined;
};

export function useMatchSidebar({
  visibleCardIds,
  cards,
  language,
  game,
  dispatch,
}: {
  visibleCardIds: string[];
  cards: CardEntry[];
  language?: string;
  game?: string;
  dispatch: React.Dispatch<Action>;
}) {
  const { splitPercent, isDraggingSplit, splitContainerRef, setIsDraggingSplit } = useSplitPane();
  const {
    sidebarCardId,
    setSidebarCardId,
    sidebarFullscreen,
    setSidebarFullscreen,
    showBack,
    setShowBack,
    sidebarRef,
  } = useSidebarNav({ visibleCardIds });
  const sidebarCard = sidebarCardId ? (cards.find((c) => c.id === sidebarCardId) ?? null) : null;

  // Search the catalog in the language this card is being sold as: a card the
  // user re-marked Japanese should offer Japanese printings, whatever the rest
  // of the session was scanned as.
  const searchLanguage = lookupLanguage(language ?? "en", sidebarCard?.listing?.language);

  const {
    sidebarSearch,
    setSidebarSearch,
    sidebarSearchResults,
    setSidebarSearchResults,
    sidebarSearchLoading,
    searchInputRef,
  } = useSidebarSearch({ sidebarCardId, language: searchLanguage, game });

  const {
    scanImageUrl,
    scanImageLoaded,
    setScanImageLoaded,
    backScanImageUrl,
    backScanImageLoaded,
    setBackScanImageLoaded,
    matchImageUrl,
    matchImageUrlSmall,
    matchImageLoaded,
    setMatchImageLoaded,
    updateCachedImage,
    swapCachedImages,
  } = useSidebarImages({ sidebarCardId, sidebarCard, visibleCardIds, cards });

  const { stripFocal, stripZoom, setStripFocal, setStripZoom, resetStrip } = useStripView();

  // Measure the neighbors' scans ahead of time so stepping between cards doesn't
  // land on a strip that has to re-aim itself once the quad arrives.
  useEffect(() => {
    if (!sidebarCardId) return;
    const index = visibleCardIds.indexOf(sidebarCardId);
    if (index < 0) return;
    const neighbors = [visibleCardIds[index - 1], visibleCardIds[index + 1]]
      .filter(Boolean)
      .map((id) => cards.find((c) => c.id === id));
    prefetchScanCardQuads(neighbors.flatMap((c) => [c?.preview, c?.backPreview]));
    prefetchScanMatchAlignments(neighbors.map((c) => ({ preview: c?.preview, match: matchImageRef(c) })));
  }, [sidebarCardId, visibleCardIds, cards]);

  // Measured from the stored preview, not the URL on screen: the full-res copy
  // out of IndexedDB is the same photo at another size, and the quad is fractions.
  const scanCardQuad = useScanCardQuad(sidebarCard?.preview);
  const backScanCardQuad = useScanCardQuad(sidebarCard?.backPreview);
  // The right panel is a catalog image — already nothing but the card — except
  // when it is flipped to show the back scan, which is framed like any scan.
  const showingBackScan = showBack && !!backScanImageUrl;
  const matchCardQuad = showingBackScan ? backScanCardQuad : FULL_CARD_QUAD;

  // The catalog image the alignment is measured against — the stored reference,
  // not the proxied URL on screen; the backend resolves it to its own file.
  // Nothing to align against when the pair is scan-vs-back-scan.
  const alignment = useScanMatchAlignment(sidebarCard?.preview, matchImageRef(sidebarCard));
  const scanStripAlignment = showingBackScan ? null : alignment;

  const handleRotate = useRotateCard({
    cards,
    dispatch,
    getSourceOverride: useCallback(
      (_: string, side: "front" | "back") =>
        side === "front" ? (scanImageUrl ?? undefined) : (backScanImageUrl ?? undefined),
      [scanImageUrl, backScanImageUrl]
    ),
    onRotated: useCallback(
      (cardId: string, side: "front" | "back", newUrl: string, previewValue: string) => {
        const key = side === "front" ? cardId : `${cardId}_back`;
        updateCachedImage(key, newUrl, previewValue);
      },
      [updateCachedImage]
    ),
  });

  const sidebar: MatchSidebarState = {
    splitPercent,
    isDraggingSplit,
    splitContainerRef,
    setIsDraggingSplit,
    sidebarFullscreen,
    setSidebarFullscreen,
    sidebarRef,
    showBack,
    setShowBack,
    scanImageUrl,
    scanImageLoaded,
    setScanImageLoaded,
    backScanImageUrl,
    backScanImageLoaded,
    setBackScanImageLoaded,
    matchImageUrl,
    matchImageUrlSmall,
    matchImageLoaded,
    setMatchImageLoaded,
    sidebarSearch,
    setSidebarSearch,
    sidebarSearchResults,
    setSidebarSearchResults,
    sidebarSearchLoading,
    searchInputRef,
    onRotate: (side: "front" | "back") => {
      if (sidebarCardId) handleRotate(sidebarCardId, side);
    },
    updateCachedImage,
    swapCachedImages,
    scanCardQuad,
    matchCardQuad,
    scanStripAlignment,
    stripFocal,
    stripZoom,
    setStripFocal,
    setStripZoom,
    resetStrip,
  };

  return { sidebarCardId, setSidebarCardId, sidebarCard, sidebar };
}
