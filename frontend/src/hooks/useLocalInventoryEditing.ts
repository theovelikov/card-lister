import type { ListingUpdates } from "@/components/inventory/EditListingModal";
import { useEditListing } from "@/hooks/useEditListing";
import type { InventoryListing } from "@/types";
import { useCallback } from "react";

interface UseLocalInventoryEditingOptions {
  showToast: (message: string, type: "success" | "error") => void;
  setListings: React.Dispatch<React.SetStateAction<InventoryListing[]>>;
}

export function useLocalInventoryEditing({ showToast, setListings }: UseLocalInventoryEditingOptions) {
  const onSaved = useCallback(
    (itemId: string, updates: ListingUpdates) => {
      setListings((prev) =>
        prev.map((l) =>
          l.ebay_item_id === itemId
            ? {
                ...l,
                ...(updates.title ? { title: updates.title } : {}),
                ...(updates.price != null ? { price: updates.price } : {}),
                ...(updates.condition ? { condition: updates.condition } : {}),
                ...(updates.quantity != null ? { available_count: updates.quantity } : {}),
                ...(updates.picture_urls
                  ? { image_urls: updates.picture_urls, image_url: updates.picture_urls[0] }
                  : {}),
              }
            : l
        )
      );
    },
    [setListings]
  );

  const onEnded = useCallback(
    (itemId: string) => {
      setListings((prev) => prev.filter((l) => l.ebay_item_id !== itemId));
    },
    [setListings]
  );

  const { startEditing: startEditingRaw, modalProps } = useEditListing({
    showToast,
    onSaved,
    onEnded,
  });

  const startEditing = useCallback(
    (listing: InventoryListing) => {
      if (!listing.ebay_item_id) return;
      const condMatch = (listing.title ?? "").match(/\((NM|LP|MP|HP|DMG)\)/i);
      const condition = condMatch ? condMatch[1].toUpperCase() : (listing.condition ?? "");
      const imageUrls = listing.image_urls ?? (listing.image_url ? [listing.image_url] : []);
      startEditingRaw({
        itemId: listing.ebay_item_id,
        title: listing.title ?? "",
        price: listing.price,
        quantity: listing.available_count,
        condition,
        imageUrls,
      });
    },
    [startEditingRaw]
  );

  return { startEditing, modalProps };
}
