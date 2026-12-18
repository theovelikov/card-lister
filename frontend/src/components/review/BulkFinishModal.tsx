import Select, { type SelectOption } from "@/components/ui/Select";
import type { Action } from "@/hooks/useAppState";
import { Sparkles } from "lucide-react";
import { useCallback, useState } from "react";
import { BulkActionModal } from "./BulkActionModal";

interface BulkFinishModalProps {
  selectedCount: number;
  finishOptions: SelectOption[];
  dispatch: React.Dispatch<Action>;
  onClose: () => void;
}

export function BulkFinishModal({ selectedCount, finishOptions, dispatch, onClose }: BulkFinishModalProps) {
  const [finish, setFinish] = useState<string | null>(null);

  const handleConfirm = useCallback(() => {
    if (!finish) return;
    dispatch({ type: "BULK_UPDATE_FINISH", finish });
    onClose();
  }, [finish, dispatch, onClose]);

  return (
    <BulkActionModal
      title={`Set Finish — ${selectedCount} card${selectedCount !== 1 ? "s" : ""}`}
      icon={<Sparkles size={16} className="text-accent" />}
      onClose={onClose}
      onConfirm={handleConfirm}
      confirmDisabled={!finish}
    >
      <Select
        options={finishOptions}
        value={finish}
        onChange={(val) => setFinish(val)}
        placeholder="Select finish..."
        isSearchable={false}
      />
    </BulkActionModal>
  );
}
