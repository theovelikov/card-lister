import { FULL_CARD_QUAD, quadFromPairs, type CardQuad } from "@/lib/identityStrip";
import { getScanCardQuad } from "@/lib/sessionStorage";
import { useEffect, useState } from "react";

// Quads are a property of the scan file, so they outlive any one card's time on
// screen and are worth keeping for the whole session. One small object per card.
const quadCache = new Map<string, CardQuad>();
const inFlight = new Map<string, Promise<CardQuad>>();

/** Non-`/uploads` previews (inline data URIs, blobs) have no server-side file. */
const isServerScan = (preview: string) => preview.includes("/uploads/");

function load(preview: string): Promise<CardQuad> {
  const cached = inFlight.get(preview);
  if (cached) return cached;

  const promise = getScanCardQuad(preview)
    .then((pairs): CardQuad => {
      // Detection failing is not an error — the whole image is the best guess
      // left, and it is what a tightly cropped scan looks like anyway.
      if (!pairs) return FULL_CARD_QUAD;
      return quadFromPairs(pairs);
    })
    .catch(() => FULL_CARD_QUAD)
    .then((quad) => {
      quadCache.set(preview, quad);
      inFlight.delete(preview);
      return quad;
    });

  inFlight.set(preview, promise);
  return promise;
}

/**
 * Prefetch the quads for scans the user is about to reach, so stepping between
 * cards doesn't show the strip re-aiming itself on arrival.
 */
export function prefetchScanCardQuads(previews: (string | undefined)[]): void {
  for (const preview of previews) {
    if (preview && isServerScan(preview) && !quadCache.has(preview)) void load(preview);
  }
}

/**
 * Where the card sits inside `preview`, and how far off square. Null while it
 * is still being measured — the caller should hold off rather than draw a
 * magnified crop at a position it is about to correct.
 *
 * Keyed on the stored preview path rather than whatever URL is on screen: the
 * full-res copy out of IndexedDB is the same photo at a different size, and
 * fractions carry across.
 */
export function useScanCardQuad(preview: string | undefined): CardQuad | null {
  const known = preview ? (isServerScan(preview) ? (quadCache.get(preview) ?? null) : FULL_CARD_QUAD) : FULL_CARD_QUAD;
  const [quad, setQuad] = useState<CardQuad | null>(known);

  useEffect(() => {
    if (!preview || !isServerScan(preview)) {
      setQuad(FULL_CARD_QUAD);
      return;
    }
    const cached = quadCache.get(preview);
    if (cached) {
      setQuad(cached);
      return;
    }
    setQuad(null);
    let cancelled = false;
    void load(preview).then((resolved) => {
      if (!cancelled) setQuad(resolved);
    });
    return () => {
      cancelled = true;
    };
  }, [preview]);

  return quad;
}
