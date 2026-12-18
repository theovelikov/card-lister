import { Modal } from "@/components/ui/Modal";
import { AlertTriangle } from "lucide-react";

interface PublishConfirmDialogProps {
  unscheduled: number;
  total: number;
  onConfirm: () => void;
  onCancel: () => void;
}

export function PublishConfirmDialog({ unscheduled, total, onConfirm, onCancel }: PublishConfirmDialogProps) {
  return (
    <Modal
      onClose={onCancel}
      panelClassName="w-full max-w-md rounded-xl border border-border bg-surface p-6 shadow-dropdown"
    >
      <div className="mb-4 flex items-center gap-3">
        <AlertTriangle size={24} className="shrink-0 text-yellow-500" />
        <h3 className="text-content text-lg font-semibold">Publish without schedule?</h3>
      </div>
      <p className="mb-6 text-sm text-content-muted">
        {unscheduled} of {total} listing{total !== 1 ? "s" : ""} ha{unscheduled !== 1 ? "ve" : "s"} no scheduled listing
        time and will be listed immediately.
      </p>
      <div className="flex justify-end gap-3">
        <button
          onClick={onCancel}
          className="text-content hover:bg-surface-hover rounded-lg border border-border px-4 py-2 text-sm font-medium transition-colors"
        >
          Cancel
        </button>
        <button
          onClick={onConfirm}
          className="rounded-lg bg-yellow-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-yellow-700"
        >
          Publish Anyway
        </button>
      </div>
    </Modal>
  );
}
