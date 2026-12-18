// Card images in the DB point straight at remote CDNs, which makes session
// grids slow to load. Route those (and only those) through the backend
// /card-images proxy, which downloads once and serves from disk with immutable
// cache headers. Everything else — user scans (/uploads, blob:, data:) and eBay
// listing images — passes through untouched.
//
// Keep PROXY_HOSTS in sync with the backend allowlist in
// backend/app/routers/card_images.py.
//
// Every CDN the card DB actually points at belongs here. A host left off is not
// a small loss: it skips the disk cache AND `warmCardImages` drops it on the
// floor, so those cards fetch cold from a remote CDN on every single view. That
// is what made Pokemon boxes sit on a spinner while MTG felt instant — MTG is
// 100% Scryfall, while Pokemon images are spread over seven hosts of which only
// two were listed. Re-check against the DB when a new image source is added:
//   select distinct host from cards  (see scripts / the card_images router)
const PROXY_HOSTS = new Set([
  // Pokemon
  "images.pokemontcg.io",
  "limitlesstcg.nyc3.cdn.digitaloceanspaces.com",
  "assets.tcgdex.net",
  "static.tcgcollector.com",
  "images.scrydex.com",
  "media.pokipair.com",
  "tcg.mik.moe",
  "tcgplayer-cdn.tcgplayer.com",
  // MTG
  "cards.scryfall.io",
]);

function proxiableHost(url: string): boolean {
  try {
    return PROXY_HOSTS.has(new URL(url, window.location.origin).host);
  } catch {
    return false;
  }
}

export function cardImageSrc(url?: string | null): string | undefined {
  if (!url) return url ?? undefined;
  if (proxiableHost(url)) return `/card-images?url=${encodeURIComponent(url)}`;
  return url;
}

// Pre-download a batch of card images into the backend disk cache so they're
// ready before their row scrolls into view. Fire-and-forget; the backend dedups,
// skips already-cached URLs, and downloads concurrently in the background.
export function warmCardImages(urls: Array<string | null | undefined>): void {
  const list = Array.from(new Set(urls.filter((u): u is string => !!u && proxiableHost(u))));
  if (!list.length) return;
  fetch("/card-images/warm", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ urls: list }),
    keepalive: true,
  }).catch(() => {
    /* best-effort warm; on-demand proxy still works */
  });
}
