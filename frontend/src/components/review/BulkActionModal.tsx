import { Modal } from "@/components/ui/Modal";
import { X } from "lucide-react";

interface BulkActionModalProps {
  title: string;
  icon: React.ReactNode;
  onClose: () => void;
  onConfirm: () => void;
  confirmLabel?: string;
  confirmDisabled?: boolean;
  confirmVariant?: "accent" | "danger";
  children: React.ReactNode;
}

export function BulkActionModal({
  title,
  icon,
  onClose,
  onConfirm,
  confirmLabel = "Apply",
  confirmDisabled = false,
  confirmVariant = "accent",
  children,
}: BulkActionModalProps) {
  const confirmClass =
    confirmVariant === "danger"
      ? "rounded-lg bg-red-600 px-4 py-1.5 text-xs font-medium text-white transition-colors hover:bg-red-700 disabled:opacity-40"
      : "rounded-lg bg-accent px-4 py-1.5 text-xs font-medium text-white transition-colors hover:bg-accent-hover disabled:opacity-40";

  return (
    <Modal
      onClose={onClose}
      closeOnEscape
      panelClassName="mx-3 w-full max-w-sm rounded-xl border border-border bg-surface p-4 shadow-2xl md:p-5"
    >
      <>
        <div className="mb-4 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            {icon}
            <h3 className="text-sm font-semibold text-content-primary">{title}</h3>
          </div>
          <button
            onClick={onClose}
            className="rounded p-1 text-content-muted transition-colors hover:bg-elevated hover:text-content-secondary"
          >
            <X size={14} />
          </button>
        </div>
        <div className="mb-5 space-y-3">{children}</div>
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="btn-ghost px-4 py-1.5 text-xs">
            Cancel
          </button>
          <button onClick={onConfirm} disabled={confirmDisabled} className={confirmClass}>
            {confirmLabel}
          </button>
        </div>
      </>
    </Modal>
  );
}
