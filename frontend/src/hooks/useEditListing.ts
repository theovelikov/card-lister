import type { ListingUpdates } from "@/components/inventory/EditListingModal";
import { endEbayListing, reviseEbayListing } from "@/lib/api";
import { useRef, useState } from "react";

export type { ListingUpdates };

export interface EditTarget {
  itemId: string;
  title: string;
  price?: number;
  quantity?: number;
  condition?: string;
  imageUrls?: string[];
}

interface UseEditListingOptions {
  showToast: (message: string, type: "success" | "error") => void;
  onSaved?: (itemId: string, updates: ListingUpdates) => void;
  onEnded?: (itemId: string) => void;
}

export function useEditListing({ showToast, onSaved, onEnded }: UseEditListingOptions) {
  const [editingItemId, setEditingItemId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editPrice, setEditPrice] = useState("");
  const [editQuantity, setEditQuantity] = useState("");
  const [editCondition, setEditCondition] = useState("");
  const [saving, setSaving] = useState(false);
  const [ending, setEnding] = useState(false);
  const originalRef = useRef<EditTarget | null>(null);

  const onSavedRef = useRef(onSaved);
  const onEndedRef = useRef(onEnded);
  const showToastRef = useRef(showToast);
  onSavedRef.current = onSaved;
  onEndedRef.current = onEnded;
  showToastRef.current = showToast;

  const startEditing = (target: EditTarget) => {
    setEditingItemId(target.itemId);
    setEditTitle(target.title);
    setEditPrice(target.price != null ? target.price.toFixed(2) : "");
    setEditQuantity(target.quantity != null ? String(target.quantity) : "");
    setEditCondition(target.condition || "");
    originalRef.current = target;
  };

  const cancelEditing = () => {
    setEditingItemId(null);
    originalRef.current = null;
  };

  const handleSave = async (imageUpdates?: { picture_urls: string[] }) => {
    if (!editingItemId || !originalRef.current) return;
    setSaving(true);
    try {
      const orig = originalRef.current;
      const updates: ListingUpdates = {};
      if (editTitle !== orig.title) updates.title = editTitle;
      const newPrice = parseFloat(editPrice);
      if (!isNaN(newPrice) && newPrice !== (orig.price ?? NaN)) updates.price = newPrice;
      const newQty = parseInt(editQuantity);
      if (!isNaN(newQty) && newQty !== (orig.quantity ?? NaN)) updates.quantity = newQty;
      if (editCondition && editCondition !== (orig.condition || "")) updates.condition = editCondition;
      if (imageUpdates?.picture_urls) updates.picture_urls = imageUpdates.picture_urls;

      if (Object.keys(updates).length === 0) {
        cancelEditing();
        return;
      }

      await reviseEbayListing(editingItemId, updates);
      onSavedRef.current?.(editingItemId, updates);
      showToastRef.current("Listing updated on eBay", "success");
      cancelEditing();
    } catch (e) {
      showToastRef.current(e instanceof Error ? e.message : "Failed to save", "error");
    } finally {
      setSaving(false);
    }
  };

  const handleEndListing = async () => {
    if (!editingItemId) return;
    setEnding(true);
    try {
      await endEbayListing(editingItemId);
      onEndedRef.current?.(editingItemId);
      showToastRef.current("Listing ended on eBay", "success");
      cancelEditing();
    } catch (e) {
      showToastRef.current(e instanceof Error ? e.message : "Failed to end listing", "error");
    } finally {
      setEnding(false);
    }
  };

  const modalProps = editingItemId
    ? {
        editingItemId,
        editTitle,
        setEditTitle,
        editPrice,
        setEditPrice,
        editQuantity,
        setEditQuantity,
        editCondition,
        setEditCondition,
        saving,
        onSave: handleSave,
        onCancel: cancelEditing,
        onEndListing: handleEndListing,
        ending,
        initialImageUrls: originalRef.current?.imageUrls ?? [],
      }
    : null;

  return { editingItemId, startEditing, cancelEditing, modalProps };
}
