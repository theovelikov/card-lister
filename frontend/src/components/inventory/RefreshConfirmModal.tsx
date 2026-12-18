import { ZoomThumb } from "@/components/review/ZoomThumb";
import { Modal } from "@/components/ui/Modal";
import { AlertTriangle } from "lucide-react";

export interface RefreshConfirmItem {
  item_id: string;
  name: string;
  set?: string;
  image_url?: string;
}

interface RefreshConfirmModalProps {
  items: RefreshConfirmItem[];
  onConfirm: () => void;
  onCancel: () => void;
}

export function RefreshConfirmModal({ items, onConfirm, onCancel }: RefreshConfirmModalProps) {
  const count = items.length;
  const plural = count !== 1 ? "s" : "";

  return (
    <Modal
      onClose={onCancel}
      closeOnEscape
      panelClassName="flex max-h-[80vh] w-full max-w-md flex-col rounded-xl border border-border bg-surface shadow-dropdown"
    >
      <div className="flex items-start gap-3 border-b border-border p-6">
        <AlertTriangle size={22} className="mt-0.5 shrink-0 text-yellow-500" aria-hidden />
        <div>
          <h3 className="text-lg font-semibold text-content-primary">Confirm refresh</h3>
          <p className="mt-0.5 text-sm text-content-muted">
            This ends and relists {count} listing{plural}, preserving all details.
          </p>
        </div>
      </div>

      <div className="flex-1 space-y-1 overflow-auto px-4 py-3">
        {items.map((it) => (
          <div key={it.item_id} className="flex items-center gap-3 rounded-lg px-2 py-1.5 hover:bg-elevated/40">
            <ZoomThumb src={it.image_url} alt={it.name} sizeClass="h-10 w-10" />
            <div className="min-w-0">
              <p className="truncate text-xs text-content-secondary">{it.name}</p>
              {it.set && <p className="truncate text-[10px] text-content-faint">{it.set}</p>}
            </div>
          </div>
        ))}
      </div>

      <div className="flex justify-end gap-3 border-t border-border p-6">
        <button
          onClick={onCancel}
          className="rounded-lg border border-border px-4 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
        >
          Cancel
        </button>
        <button
          onClick={onConfirm}
          className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white shadow-md shadow-accent/25 transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
        >
          Refresh {count} listing{plural}
        </button>
      </div>
    </Modal>
  );
}
