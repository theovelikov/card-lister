import type { LucideIcon } from "lucide-react";
import { X } from "lucide-react";
import { useEffect, type ReactNode } from "react";
import { createPortal } from "react-dom";

/**
 * Bottom sheet — the phone's answer to a toolbar.
 *
 * Toolbars that were affordable on desktop (eight labelled buttons in a row)
 * turn into a strip of unlabelled 21px icons at 390px. A sheet costs nothing
 * until it's opened, then gives every action a full-width 48px row with its
 * name spelled out, anchored at the bottom where the thumb already is.
 */
interface SheetProps {
  open: boolean;
  onClose: () => void;
  title?: ReactNode;
  children: ReactNode;
}

export function Sheet({ open, onClose, title, children }: SheetProps) {
  useEffect(() => {
    if (!open) return;
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [open, onClose]);

  if (!open) return null;

  return createPortal(
    <div className="fixed inset-0 z-[60] flex flex-col justify-end">
      <button aria-label="Close" onClick={onClose} className="absolute inset-0 bg-black/50 backdrop-blur-[2px]" />
      <div className="relative max-h-[85dvh] overflow-y-auto overscroll-contain rounded-t-2xl border-t border-overlay/[0.08] bg-surface pb-[calc(0.75rem+env(safe-area-inset-bottom))] shadow-elevated">
        <div className="sticky top-0 z-10 flex items-center gap-2 bg-surface px-4 pb-2 pt-3">
          <div className="absolute left-1/2 top-1.5 h-1 w-9 -translate-x-1/2 rounded-full bg-content-faint/40" />
          {title && (
            <h2 className="min-w-0 flex-1 truncate pt-1 text-base font-semibold text-content-primary">{title}</h2>
          )}
          <button
            onClick={onClose}
            aria-label="Close"
            className="-mr-2 flex h-10 w-10 flex-shrink-0 items-center justify-center rounded-lg text-content-muted active:bg-overlay/[0.08]"
          >
            <X size={19} />
          </button>
        </div>
        <div className="px-3 pb-2">{children}</div>
      </div>
    </div>,
    document.body
  );
}

interface SheetRowProps {
  icon?: LucideIcon;
  label: ReactNode;
  /** Secondary text on the right — scope, counts, current value. */
  hint?: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  /** Highlight the row as a currently-applied filter/toggle. */
  active?: boolean;
  spin?: boolean;
  destructive?: boolean;
}

export function SheetRow({ icon: Icon, label, hint, onClick, disabled, active, spin, destructive }: SheetRowProps) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={`flex min-h-[3rem] w-full items-center gap-3 rounded-lg px-2.5 text-left text-[15px] transition-colors active:bg-overlay/[0.06] disabled:opacity-35 ${
        active ? "bg-accent/10 text-accent" : destructive ? "text-red-500" : "text-content-primary"
      }`}
    >
      {Icon && <Icon size={18} className={`flex-shrink-0 ${spin ? "animate-spin" : ""}`} />}
      <span className="min-w-0 flex-1 truncate font-medium">{label}</span>
      {hint && <span className="flex-shrink-0 text-xs text-content-muted">{hint}</span>}
    </button>
  );
}
