import type { Action } from "@/hooks/useAppState";
import { Trash2 } from "lucide-react";
import { useCallback } from "react";
import { BulkActionModal } from "./BulkActionModal";

interface BulkDeleteModalProps {
  selectedCount: number;
  dispatch: React.Dispatch<Action>;
  onClose: () => void;
}

export function BulkDeleteModal({ selectedCount, dispatch, onClose }: BulkDeleteModalProps) {
  const handleConfirm = useCallback(() => {
    dispatch({ type: "BULK_DELETE" });
    onClose();
  }, [dispatch, onClose]);

  return (
    <BulkActionModal
      title={`Delete ${selectedCount} card${selectedCount !== 1 ? "s" : ""}?`}
      icon={
        <div className="flex h-8 w-8 items-center justify-center rounded-full bg-red-500/10">
          <Trash2 size={16} className="text-red-500" />
        </div>
      }
      onClose={onClose}
      onConfirm={handleConfirm}
      confirmLabel="Delete"
      confirmVariant="danger"
    >
      <p className="text-xs text-content-muted">This action cannot be undone.</p>
    </BulkActionModal>
  );
}
