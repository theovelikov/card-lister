import type { CardkingdomValidation } from "@/lib/api";
import { exportCardkingdomCsv } from "@/lib/api";
import type { EbayListingItem } from "@/types";

/**
 * The preflight's picked rows, renamed the way Card Kingdom's importer expects.
 *
 * Their importer matches on name + edition, so a card goes out under the
 * catalog's spelling rather than ours whenever the preflight resolved one.
 * Quantities drop to what they're still buying.
 */
export function cardkingdomExportItems(
  validation: CardkingdomValidation,
  listings: EbayListingItem[],
  itemIndexes?: Set<number>
): EbayListingItem[] {
  return validation.results
    .filter((result) => result.accepted_quantity > 0 && (!itemIndexes || itemIndexes.has(result.item_index)))
    .map((result) => {
      const listing = listings[result.item_index];
      return {
        ...listing,
        quantity: result.accepted_quantity,
        card: {
          ...listing.card,
          name_en: result.cardkingdom_name || listing.card.name_en,
          set_name: result.cardkingdom_edition || listing.card.set_name,
        },
      };
    });
}

/**
 * Drop the cards already promised to a Card Kingdom order.
 *
 * A queued card is spoken for: publishing it to eBay or writing it into a
 * TCGplayer CSV would advertise a card that is about to be shipped away, so it
 * leaves the session's export set until it comes off the queue.
 */
export function withoutQueued(listings: EbayListingItem[], queuedEntryIds: Set<string>): EbayListingItem[] {
  if (queuedEntryIds.size === 0) return listings;
  return listings.filter((listing) => !listing.entryIds.some((id) => queuedEntryIds.has(id)));
}

/** Fetch the buylist CSV for these items and hand it to the browser. */
export async function downloadCardkingdomCsv(items: EbayListingItem[], language: string): Promise<void> {
  const blob = await exportCardkingdomCsv(items, language);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `cardkingdom_mtg_buylist_${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
