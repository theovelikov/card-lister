import { cardImageSrc, warmCardImages } from "@/lib/cardImage";
import { retainDecoded } from "@/lib/decodedImageCache";
import { getCardFullPreview, isServerHostedScan } from "@/lib/sessionStorage";
import type { CardEntry } from "@/types";
import { useCallback, useEffect, useRef, useState } from "react";

const FULL_RES_CACHE_MAX = 20;
// How many cards out to keep a decoded small match image. Wide because it is
// the fallback that keeps a held arrow key in sync; small images are cheap.
const SMALL_PREFETCH_RANGE = 5;
// How long navigation has to settle before paying for the neighbors' full-res
// match image and scan. Longer than a key repeat, shorter than a deliberate step.
const HEAVY_PREFETCH_SETTLE_MS = 120;

export function useSidebarImages({
  sidebarCardId,
  sidebarCard,
  visibleCardIds,
  cards,
}: {
  sidebarCardId: string | null;
  sidebarCard: CardEntry | null;
  visibleCardIds: string[];
  cards: CardEntry[];
}) {
  const [matchImageLoaded, setMatchImageLoaded] = useState(true);
  const [scanImageLoaded, setScanImageLoaded] = useState(true);
  const [backScanImageLoaded, setBackScanImageLoaded] = useState(true);
  const [scanImageFull, setScanImageFull] = useState<string | null>(null);
  const [backScanImageFull, setBackScanImageFull] = useState<string | null>(null);
  const [scanLoadedForPreview, setScanLoadedForPreview] = useState<string | undefined>(undefined);
  const [backLoadedForPreview, setBackLoadedForPreview] = useState<string | undefined>(undefined);
  // Each entry remembers which preview it was loaded for. Without that, coming
  // back to a card whose sides were flipped serves the pre-flip blob and the
  // staleness check below waves it through, because the check would be
  // comparing the card's current preview against itself.
  const fullResCache = useRef<Map<string, { url: string; preview?: string }>>(new Map());

  const cacheFullRes = useCallback((id: string, url: string, preview?: string) => {
    const cache = fullResCache.current;
    if (cache.has(id)) return;
    if (cache.size >= FULL_RES_CACHE_MAX) {
      const oldest = cache.keys().next().value;
      if (!oldest) return;
      URL.revokeObjectURL(cache.get(oldest)?.url ?? "");
      cache.delete(oldest);
    }
    cache.set(id, { url, preview });
  }, []);

  // Revoke all cached object URLs on unmount to prevent memory leaks
  useEffect(() => {
    const cache = fullResCache.current;
    return () => {
      for (const { url } of cache.values()) {
        URL.revokeObjectURL(url);
      }
      cache.clear();
    };
  }, []);

  // Load full-res scan for current sidebar card.
  //
  // A server-hosted scan is skipped: its /uploads path already points at the
  // full-resolution original, while the IndexedDB record under the same id can
  // only be a leftover from a browser-side rotation — showing that copy while
  // re-identification reads the file on disk is how the two drift apart.
  const scanIsServerHosted = isServerHostedScan(sidebarCard?.preview);
  const backScanIsServerHosted = isServerHostedScan(sidebarCard?.backPreview);

  useEffect(() => {
    if (!sidebarCardId || scanIsServerHosted) {
      setScanImageFull(null);
      setScanLoadedForPreview(undefined);
      return;
    }
    const cached = fullResCache.current.get(sidebarCardId);
    if (cached) {
      setScanImageFull(cached.url);
      setScanLoadedForPreview(cached.preview);
      return;
    }
    setScanImageFull(null);
    setScanLoadedForPreview(undefined);
    let cancelled = false;
    const previewAtLoad = sidebarCard?.preview;
    const timer = setTimeout(() => {
      getCardFullPreview(sidebarCardId)
        .then((url) => {
          if (cancelled || !url) return;
          cacheFullRes(sidebarCardId, url, previewAtLoad);
          const img = new Image();
          img.onload = () => {
            if (!cancelled) {
              setScanImageFull(url);
              setScanLoadedForPreview(previewAtLoad);
            }
          };
          img.src = url;
        })
        .catch(() => {});
    }, 50);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- preview is captured at load time for staleness detection
  }, [sidebarCardId, scanIsServerHosted, cacheFullRes]);

  // Load full-res back scan for current sidebar card
  useEffect(() => {
    if (!sidebarCardId || backScanIsServerHosted) {
      setBackScanImageFull(null);
      setBackLoadedForPreview(undefined);
      return;
    }
    const backKey = `${sidebarCardId}_back`;
    const cached = fullResCache.current.get(backKey);
    if (cached) {
      setBackScanImageFull(cached.url);
      setBackLoadedForPreview(cached.preview);
      return;
    }
    setBackScanImageFull(null);
    setBackLoadedForPreview(undefined);
    let cancelled = false;
    const backPreviewAtLoad = sidebarCard?.backPreview;
    const timer = setTimeout(() => {
      getCardFullPreview(backKey)
        .then((url) => {
          if (cancelled || !url) return;
          cacheFullRes(backKey, url, backPreviewAtLoad);
          const img = new Image();
          img.onload = () => {
            if (!cancelled) {
              setBackScanImageFull(url);
              setBackLoadedForPreview(backPreviewAtLoad);
            }
          };
          img.src = url;
        })
        .catch(() => {});
    }, 50);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- backPreview is captured at load time for staleness detection
  }, [sidebarCardId, backScanIsServerHosted, cacheFullRes]);

  // Synchronous staleness check during render — no effect timing issues.
  // If the card's preview changed since we loaded the full-res (swap/rotate/replace),
  // the full-res is stale — fall back to the live preview URL.
  const scanFresh = scanImageFull && scanLoadedForPreview === sidebarCard?.preview;
  const backFresh = backScanImageFull && backLoadedForPreview === sidebarCard?.backPreview;
  const scanImageUrl = (scanFresh ? scanImageFull : null) || sidebarCard?.preview || null;
  const backScanImageUrl = (backFresh ? backScanImageFull : null) || sidebarCard?.backPreview || null;

  // Route the match image through the proxy/disk cache so holding "next" serves
  // from local disk instead of re-hitting the CDN for every card. `small` is the
  // fast variant shown instantly; `matchImageUrl` is the full-res upgrade.
  const _matchCard = sidebarCard?.result?.top_match?.card;
  const matchImageUrl = _matchCard
    ? (cardImageSrc(_matchCard.image_url_large ?? _matchCard.image_url_small ?? undefined) ?? null)
    : null;
  const matchImageUrlSmall = _matchCard
    ? (cardImageSrc(_matchCard.image_url_small ?? _matchCard.image_url_large ?? undefined) ?? null)
    : null;

  // When the sidebar is first opened, pre-warm every visible card's full-size
  // match image into the disk cache, ordered from the current card forward (the
  // direction "next" travels) so rapid navigation always hits a warm cache.
  const warmedLargeRef = useRef(false);
  useEffect(() => {
    if (!sidebarCardId || warmedLargeRef.current || visibleCardIds.length === 0) return;
    warmedLargeRef.current = true;
    const idx = Math.max(0, visibleCardIds.indexOf(sidebarCardId));
    const cardMap = new Map(cards.map((c) => [c.id, c]));
    const smalls: Array<string | undefined> = [];
    const larges: Array<string | undefined> = [];
    for (let k = 0; k < visibleCardIds.length; k++) {
      const top = cardMap.get(visibleCardIds[(idx + k) % visibleCardIds.length])?.result?.top_match?.card;
      smalls.push(top?.image_url_small ?? top?.image_url_large);
      larges.push(top?.image_url_large);
    }
    // Smalls first so the fast display cache fills ~5x quicker, then hires fills
    // in the background for the on-pause upgrade.
    warmCardImages([...smalls, ...larges]);
  }, [sidebarCardId, visibleCardIds, cards]);

  // NOTE: no image here gets a load-probe effect. A probe spawned a fresh,
  // un-abortable network load on every navigation, so holding "next" backed up
  // the browser's connection pool and the current card's image starved (freeze).
  // That was fixed for the match image first; the scan probes had the same cost
  // and, worse, raced the panel's own <img> for a 1-2MB /uploads scan. Both
  // panels manage their own load and report it via onLoad instead.

  useEffect(() => {
    if (!sidebarCardId) return;
    const idx = visibleCardIds.indexOf(sidebarCardId);
    if (idx === -1) return;

    const timer = setTimeout(() => {
      const cardMap = new Map(cards.map((c) => [c.id, c]));
      const PRELOAD_RANGE = 3;
      const start = Math.max(0, idx - PRELOAD_RANGE);
      const end = Math.min(visibleCardIds.length - 1, idx + PRELOAD_RANGE);

      for (let i = start; i <= end; i++) {
        if (i === idx) continue;
        const card = cardMap.get(visibleCardIds[i]);
        if (!card) continue;

        if (card.preview) {
          const scanImg = new Image();
          scanImg.src = card.preview;
        }

        if (!isServerHostedScan(card.preview) && !fullResCache.current.has(card.id)) {
          getCardFullPreview(card.id)
            .then((url) => {
              if (url) {
                cacheFullRes(card.id, url, card.preview);
                const img = new Image();
                img.src = url;
              }
            })
            .catch(() => {});
        }

        const backKey = `${card.id}_back`;
        if (card.backPreview && !isServerHostedScan(card.backPreview) && !fullResCache.current.has(backKey)) {
          getCardFullPreview(backKey)
            .then((url) => {
              if (url) {
                cacheFullRes(backKey, url, card.backPreview);
                const img = new Image();
                img.src = url;
              }
            })
            .catch(() => {});
        }

        if (!card.result) continue;
        const url = cardImageSrc(
          card.result.top_match.card.image_url_large ?? card.result.top_match.card.image_url_small ?? undefined
        );
        if (url) {
          const img = new Image();
          img.src = url;
        }
      }
    }, 200);

    return () => clearTimeout(timer);
  }, [sidebarCardId, visibleCardIds, cards, cacheFullRes]);

  // Neighbor prefetch, split into a cheap tier and an expensive one. Both feed
  // the shared decoded-image cache, which is what the panels check to decide
  // whether they can paint something in the current frame.
  //
  // CHEAP TIER — the small match variants, immediately and several cards out.
  // The small is each panel's base layer and the full-speed fallback: if it
  // isn't decoded on arrival, the base <img> keeps showing the *previous*
  // card's picture while it fetches, which is what makes a held arrow key feel
  // like the photo is lagging behind the row. It's ~30KB and the first-open
  // warm above already pulled it into the backend disk cache, so decoding a
  // wide window costs almost nothing and is what keeps fast navigation honest.
  useEffect(() => {
    if (!sidebarCardId) return;
    const idx = visibleCardIds.indexOf(sidebarCardId);
    if (idx === -1) return;
    const cardMap = new Map(cards.map((c) => [c.id, c]));
    for (let d = -SMALL_PREFETCH_RANGE; d <= SMALL_PREFETCH_RANGE; d++) {
      if (d === 0 || idx + d < 0 || idx + d >= visibleCardIds.length) continue;
      const top = cardMap.get(visibleCardIds[idx + d])?.result?.top_match?.card;
      const url = cardImageSrc(top?.image_url_small ?? top?.image_url_large ?? undefined);
      if (url) retainDecoded(url);
    }
  }, [sidebarCardId, visibleCardIds, cards]);

  // EXPENSIVE TIER — the full-res match image and the 1-2MB /uploads scan, for
  // the immediate neighbors only, and only once navigation has settled.
  //
  // Decoding these is real main-thread work (a 734x1024 match bitmap, a
  // ~1000x1400 scan), so firing them per keypress is what makes holding the
  // arrow key stutter. The debounce is the "full speed falls back" rule: step
  // deliberately and the next card is sharp before you get there; hold the key
  // and nothing heavy is queued at all, leaving the cheap tier's small variant
  // on screen until you stop.
  useEffect(() => {
    if (!sidebarCardId) return;
    const idx = visibleCardIds.indexOf(sidebarCardId);
    if (idx === -1) return;
    const timer = setTimeout(() => {
      const cardMap = new Map(cards.map((c) => [c.id, c]));
      for (const d of [1, -1]) {
        const card = cardMap.get(visibleCardIds[idx + d] ?? "");
        if (!card) continue;
        const large = cardImageSrc(card.result?.top_match?.card?.image_url_large ?? undefined);
        if (large) retainDecoded(large);
        if (card.preview) retainDecoded(card.preview);
      }
    }, HEAVY_PREFETCH_SETTLE_MS);
    return () => clearTimeout(timer);
  }, [sidebarCardId, visibleCardIds, cards]);

  // Allow external callers (e.g. rotation) to push a new URL into the cache
  // so the sidebar immediately reflects the rotated image without waiting for
  // IndexedDB round-trip or effect re-run.
  // `previewValue` is what the card's preview holds now, so the staleness check
  // below keeps showing this url. A server-side rotation leaves the preview path
  // untouched, so without it the freshness check would fail and the panel would
  // fall back to the un-busted path (and its stale bytes).
  const updateCachedImage = useCallback(
    (key: string, url: string, previewValue?: string) => {
      const cache = fullResCache.current;
      const old = cache.get(key);
      if (old && old.url !== url) URL.revokeObjectURL(old.url);
      cache.set(key, { url, preview: previewValue });
      if (key === sidebarCardId) {
        setScanImageFull(url);
        setScanLoadedForPreview(previewValue);
      }
      if (key === `${sidebarCardId}_back`) {
        setBackScanImageFull(url);
        setBackLoadedForPreview(previewValue);
      }
    },
    [sidebarCardId]
  );

  /**
   * Move a card's two cached scans to the other side, after a flip.
   *
   * Deliberately not two `updateCachedImage` calls: that revokes the URL it is
   * replacing, which here is the very URL about to be installed under the other
   * key. Both blobs stay live; only which side they belong to changes.
   */
  const swapCachedImages = useCallback(
    (cardId: string, nextPreview?: string, nextBackPreview?: string) => {
      const cache = fullResCache.current;
      const backKey = `${cardId}_back`;
      const front = cache.get(cardId);
      const back = cache.get(backKey);

      if (back) cache.set(cardId, { url: back.url, preview: nextPreview });
      else cache.delete(cardId);
      if (front) cache.set(backKey, { url: front.url, preview: nextBackPreview });
      else cache.delete(backKey);

      if (cardId !== sidebarCardId) return;
      setScanImageFull(back?.url ?? null);
      setScanLoadedForPreview(back ? nextPreview : undefined);
      setBackScanImageFull(front?.url ?? null);
      setBackLoadedForPreview(front ? nextBackPreview : undefined);
    },
    [sidebarCardId]
  );

  return {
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
  };
}
