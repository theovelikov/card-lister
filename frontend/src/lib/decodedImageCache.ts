/**
 * A small LRU of images that have been fetched *and decoded*, so a component can
 * ask "can I paint this url right now, in this frame?" before choosing what to
 * render.
 *
 * Being in the browser's HTTP cache is not enough: a fresh `<img src>` still has
 * to decode before it paints, which is exactly the gap a progressive small→large
 * upgrade exists to hide. Retaining the `HTMLImageElement` keeps both the bytes
 * and the decoded bitmap alive and GC-safe, so a later `<img>` with the same src
 * paints synchronously.
 *
 * Lives at module scope on purpose — the prefetcher (a hook) and the consumer (a
 * component) are different render trees, and the cache has to outlive both.
 *
 * Entries are HTTP urls, never object urls, so eviction has nothing to revoke.
 */

// Sized for the sidebar's widest prefetch window (±5 small match variants) plus
// the handful of full-res images and scans around the current card, with room
// to step back the way you came without refetching.
const MAX_ENTRIES = 48;

/** Insertion-ordered, which is what makes `keys().next()` the LRU victim. */
const entries = new Map<string, { img: HTMLImageElement; decoded: boolean }>();

/**
 * True only once the decode has actually resolved. A pending decode must read as
 * false — a caller that trusted an in-flight entry would render the very blank
 * frame this cache exists to avoid.
 */
export function isDecoded(url: string): boolean {
  return entries.get(url)?.decoded ?? false;
}

/**
 * Fetch and decode `url` in the background, retaining it for later. A no-op if
 * the url is already retained (decoded or still decoding), so callers can fire
 * this on every navigation without deduping themselves.
 */
export function retainDecoded(url: string): void {
  if (entries.has(url)) return;

  const img = new Image();
  img.src = url;
  // Retain before awaiting so the dedup guard above holds while the decode is
  // in flight, and evict only after inserting so we never evict what we just added.
  const entry = { img, decoded: false };
  entries.set(url, entry);
  if (entries.size > MAX_ENTRIES) {
    const oldest = entries.keys().next().value;
    if (oldest !== undefined && oldest !== url) entries.delete(oldest);
  }

  img
    .decode()
    .then(() => {
      entry.decoded = true;
    })
    .catch(() => {
      // Aborted (src changed), or a decode/network error. The entry stays with
      // decoded=false so callers fall back to their progressive path.
    });
}

/**
 * Record an image the caller has already decoded itself — e.g. a panel that
 * finished its own full-res upgrade — so revisiting that card skips the
 * progressive path entirely.
 */
export function markDecoded(url: string, img: HTMLImageElement): void {
  const existing = entries.get(url);
  if (existing) {
    existing.decoded = true;
    return;
  }
  entries.set(url, { img, decoded: true });
  if (entries.size > MAX_ENTRIES) {
    const oldest = entries.keys().next().value;
    if (oldest !== undefined && oldest !== url) entries.delete(oldest);
  }
}

/** Test seam — the cache is module state that would otherwise leak across tests. */
export function clearDecodedImageCache(): void {
  entries.clear();
}
