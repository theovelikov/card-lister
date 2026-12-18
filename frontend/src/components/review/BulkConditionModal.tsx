import Select, { type SelectOption } from "@/components/ui/Select";
import type { Action } from "@/hooks/useAppState";
import { CONDITIONS } from "@/types";
import { Paintbrush } from "lucide-react";
import { useCallback, useState } from "react";
import { BulkActionModal } from "./BulkActionModal";

interface BulkConditionModalProps {
  selectedCount: number;
  conditionOptions: SelectOption[];
  dispatch: React.Dispatch<Action>;
  onClose: () => void;
}

export function BulkConditionModal({ selectedCount, conditionOptions, dispatch, onClose }: BulkConditionModalProps) {
  const [condition, setCondition] = useState<string | null>(null);

  const handleConfirm = useCallback(() => {
    if (!condition) return;
    const opt = CONDITIONS.find((c) => c.label === condition);
    if (opt) {
      dispatch({ type: "BULK_UPDATE_CONDITION", condition: opt.label, conditionId: opt.id });
    }
    onClose();
  }, [condition, dispatch, onClose]);

  return (
    <BulkActionModal
      title={`Set Condition — ${selectedCount} card${selectedCount !== 1 ? "s" : ""}`}
      icon={<Paintbrush size={16} className="text-accent" />}
      onClose={onClose}
      onConfirm={handleConfirm}
      confirmDisabled={!condition}
    >
      <Select
        options={conditionOptions}
        value={condition}
        onChange={(val) => setCondition(val)}
        placeholder="Select condition..."
        isSearchable={false}
      />
    </BulkActionModal>
  );
}
