import NumberInput from "@/components/ui/NumberInput";
import type { Action } from "@/hooks/useAppState";
import { DollarSign, TrendingUp } from "lucide-react";
import { useCallback, useState } from "react";
import { BulkActionModal } from "./BulkActionModal";

interface BulkSetPriceModalProps {
  selectedCount: number;
  defaultFloorPrice: number;
  dispatch: React.Dispatch<Action>;
  onClose: () => void;
}

export function BulkSetPriceModal({ selectedCount, defaultFloorPrice, dispatch, onClose }: BulkSetPriceModalProps) {
  const [price, setPrice] = useState<number | "" | undefined>("");
  const [floorPrice, setFloorPrice] = useState<number | "" | undefined>(defaultFloorPrice);

  const hasPrice = typeof price === "number" && price > 0;
  const hasFloor = typeof floorPrice === "number" && floorPrice > 0;

  const handleConfirm = useCallback(() => {
    if (hasPrice) {
      dispatch({ type: "BULK_UPDATE_PRICE", price: price });
    }
    if (hasFloor) {
      dispatch({ type: "BULK_UPDATE_PRICE", price: floorPrice, floor: true });
    }
    onClose();
  }, [hasPrice, hasFloor, price, floorPrice, dispatch, onClose]);

  return (
    <BulkActionModal
      title={`Set Price — ${selectedCount} card${selectedCount !== 1 ? "s" : ""}`}
      icon={<DollarSign size={16} className="text-accent" />}
      onClose={onClose}
      onConfirm={handleConfirm}
      confirmDisabled={!hasPrice && !hasFloor}
    >
      <div className="space-y-3">
        <div>
          <p className="mb-1 text-xs text-content-muted">Override the price for all selected cards.</p>
          <NumberInput
            value={price}
            onChange={(val) => setPrice(val ?? "")}
            step={0.01}
            min={0.01}
            placeholder="0.00"
            prefix="$"
            className="w-full"
          />
        </div>
        <div>
          <p className="mb-1 text-xs text-content-muted">Only raise cards below this price.</p>
          <NumberInput
            value={floorPrice}
            onChange={(val) => setFloorPrice(val ?? "")}
            step={0.01}
            min={0.01}
            placeholder="0.00"
            prefix="$"
            className="w-full"
          />
        </div>
      </div>
    </BulkActionModal>
  );
}

interface BulkAdjustPriceModalProps {
  selectedCount: number;
  dispatch: React.Dispatch<Action>;
  onClose: () => void;
}

export function BulkAdjustPriceModal({ selectedCount, dispatch, onClose }: BulkAdjustPriceModalProps) {
  const [priceAdjust, setPriceAdjust] = useState<number | "" | undefined>("");

  const handleConfirm = useCallback(() => {
    if (!priceAdjust || priceAdjust === 0) return;
    dispatch({ type: "BULK_ADJUST_PRICE", amount: priceAdjust });
    onClose();
  }, [priceAdjust, dispatch, onClose]);

  return (
    <BulkActionModal
      title={`Adjust Prices — ${selectedCount} card${selectedCount !== 1 ? "s" : ""}`}
      icon={<TrendingUp size={16} className="text-accent" />}
      onClose={onClose}
      onConfirm={handleConfirm}
      confirmDisabled={!priceAdjust || priceAdjust === 0}
    >
      <p className="text-xs text-content-muted">
        Add or subtract from each card's current price. Use negative values to decrease.
      </p>
      <NumberInput
        value={priceAdjust}
        onChange={(val) => setPriceAdjust(val ?? "")}
        step={0.25}
        placeholder="0.00"
        prefix="$"
        className="w-full"
      />
    </BulkActionModal>
  );
}
