import { Modal } from "@/components/ui/Modal";
import { AlertTriangle } from "lucide-react";

interface Props {
  count: number;
  onConfirm: () => void;
  onCancel: () => void;
}

export function PriceAuditConfirmModal({ count, onConfirm, onCancel }: Props) {
  return (
    <Modal
      onClose={onCancel}
      panelClassName="w-full max-w-md rounded-xl border border-border bg-surface p-6 shadow-dropdown"
    >
      <div className="mb-4 flex items-center gap-3">
        <AlertTriangle size={24} className="shrink-0 text-yellow-500" />
        <h3 className="text-lg font-semibold text-content-primary">Confirm price update</h3>
      </div>
      <p className="mb-2 text-sm text-content-muted">
        This will update {count} listing price
        {count > 1 ? "s" : ""} on eBay to their target prices.
      </p>
      <p className="mb-6 text-xs text-content-faint">
        Each listing will be revised via the eBay API. This cannot be undone automatically.
      </p>
      <div className="flex justify-end gap-3">
        <button
          onClick={onCancel}
          className="rounded-lg border border-border px-4 py-2 text-sm font-medium text-content-primary transition-colors hover:bg-elevated"
        >
          Cancel
        </button>
        <button
          onClick={onConfirm}
          className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white shadow-md shadow-accent/25 transition-colors hover:bg-accent-hover"
        >
          Update Prices
        </button>
      </div>
    </Modal>
  );
}
