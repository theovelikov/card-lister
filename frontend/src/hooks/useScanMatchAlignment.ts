import { affineFromRows, type CardAffine } from "@/lib/identityStrip";
import { getScanMatchAlignment } from "@/lib/sessionStorage";
import { useEffect, useState } from "react";

// An alignment is a property of one scan file against one catalog image, so it
// outlives any card's time on screen. Six numbers each.
const alignmentCache = new Map<string, CardAffine | null>();
const inFlight = new Map<string, Promise<CardAffine | null>>();

/** Non-`/uploads` previews (inline data URIs, blobs) have no server-side file. */
const isServerScan = (preview: string) => preview.includes("/uploads/");
const keyFor = (preview: string, match: string) => `${preview}|${match}`;

function load(preview: string, match: string): Promise<CardAffine | null> {
  const key = keyFor(preview, match);
  const pending = inFlight.get(key);
  if (pending) return pending;

  const promise = getScanMatchAlignment(preview, match)
    // No fit is not an error: it means don't correct, which is where the strip
    // was before this existed.
    .then((rows) => (rows ? affineFromRows(rows) : null))
    .catch(() => null)
    .then((alignment) => {
      alignmentCache.set(key, alignment);
      inFlight.delete(key);
      return alignment;
    });

  inFlight.set(key, promise);
  return promise;
}

/** Fit the scans the user is about to reach, so stepping between cards doesn't
 * show the strip settling once it arrives. */
export function prefetchScanMatchAlignments(pairs: { preview?: string; match?: string }[]): void {
  for (const { preview, match } of pairs) {
    if (!preview || !match || !isServerScan(preview)) continue;
    if (!alignmentCache.has(keyFor(preview, match))) void load(preview, match);
  }
}

/**
 * How the matched card's image maps onto this scan, in card space — null until
 * it arrives, and null for good when the server declines the fit.
 *
 * Deliberately not something to wait on. The quad already puts the two strips
 * within ~1% of each other; this is the remainder, and its absence for a frame
 * is the behaviour the screen had before. Gating on it would mean a second
 * spinner on a screen built for stepping through cards quickly.
 */
export function useScanMatchAlignment(preview: string | undefined, match: string | undefined): CardAffine | null {
  const usable = preview && match && isServerScan(preview) ? keyFor(preview, match) : null;
  const [alignment, setAlignment] = useState<CardAffine | null>(usable ? (alignmentCache.get(usable) ?? null) : null);

  useEffect(() => {
    if (!preview || !match || !isServerScan(preview)) {
      setAlignment(null);
      return;
    }
    const cached = alignmentCache.get(keyFor(preview, match));
    if (cached !== undefined) {
      setAlignment(cached);
      return;
    }
    setAlignment(null);
    let cancelled = false;
    void load(preview, match).then((resolved) => {
      if (!cancelled) setAlignment(resolved);
    });
    return () => {
      cancelled = true;
    };
  }, [preview, match]);

  return alignment;
}
