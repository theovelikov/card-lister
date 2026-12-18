import type { Action } from "@/hooks/useAppState";
import type { CardEntry } from "@/types";
import { parseLocationInput } from "@/types";
import { MapPin } from "lucide-react";
import { useCallback, useState } from "react";
import { BulkActionModal } from "./BulkActionModal";

interface BulkLocationModalProps {
  selectedCount: number;
  selectedCards: CardEntry[];
  dispatch: React.Dispatch<Action>;
  onClose: () => void;
}

export function BulkLocationModal({ selectedCount, selectedCards, dispatch, onClose }: BulkLocationModalProps) {
  const [location, setLocation] = useState("");

  const handleConfirm = useCallback(() => {
    const locParsed = parseLocationInput(location);
    if (!locParsed) return;
    let pos = locParsed.startNumber;
    for (const card of selectedCards) {
      dispatch({
        type: "ASSIGN_STORAGE",
        id: card.id,
        storage: { locationLabel: locParsed.label, position: pos++ },
      });
    }
    onClose();
  }, [location, selectedCards, dispatch, onClose]);

  return (
    <BulkActionModal
      title={`Assign Location — ${selectedCount} card${selectedCount !== 1 ? "s" : ""}`}
      icon={<MapPin size={16} className="text-accent" />}
      onClose={onClose}
      onConfirm={handleConfirm}
      confirmDisabled={!parseLocationInput(location)}
    >
      <p className="text-xs text-content-muted">Position auto-increments for each selected card.</p>
      <input
        type="text"
        value={location}
        onChange={(e) => setLocation(e.target.value)}
        placeholder="Box A - 1"
        className="h-8 w-full rounded-md border border-border bg-transparent px-3 text-sm text-content-primary outline-none placeholder:text-content-faint focus:border-accent"
        autoFocus
      />
    </BulkActionModal>
  );
}
