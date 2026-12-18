import { ReactNode, useCallback, useEffect, useRef } from "react";
import { createPortal } from "react-dom";

interface ModalProps {
  onClose: () => void;
  children: ReactNode;
  /** Tailwind classes for the panel — each modal keeps its own sizing/styling. */
  panelClassName: string;
  backdropClassName?: string;
  closeOnEscape?: boolean;
}

/**
 * Shared modal shell: portal, backdrop with click-outside close, optional
 * Escape-to-close. Header/body/footer composition stays with the caller.
 */
export function Modal({
  onClose,
  children,
  panelClassName,
  backdropClassName = "bg-black/60 backdrop-blur-sm",
  closeOnEscape = false,
}: ModalProps) {
  const backdropRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!closeOnEscape) return;
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [closeOnEscape, onClose]);

  const handleBackdropClick = useCallback(
    (e: React.MouseEvent) => {
      if (e.target === backdropRef.current) onClose();
    },
    [onClose]
  );

  return createPortal(
    <div
      ref={backdropRef}
      className={`fixed inset-0 z-50 flex items-center justify-center p-3 md:p-4 ${backdropClassName}`}
      onClick={handleBackdropClick}
    >
      <div className={panelClassName}>{children}</div>
    </div>,
    document.body
  );
}
