import { printHtml } from "@/lib/browserPrint";
import { Check, Printer, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

const VIEWER_HEIGHT = "700px";

interface PullSheetPanelProps {
  html: string | null;
  onClose: () => void;
  title?: string;
  subtitle?: string;
}

export function PullSheetPanel({
  html,
  onClose,
  title = "Pull Sheet — Pending Orders",
  subtitle,
}: PullSheetPanelProps) {
  const [printing, setPrinting] = useState(false);
  const [printed, setPrinted] = useState(false);
  const [printError, setPrintError] = useState<string | null>(null);

  useEffect(() => {
    setPrinted(false);
    setPrintError(null);
  }, [html]);

  const handlePrint = useCallback(async () => {
    if (!html || printing) return;
    setPrinting(true);
    setPrintError(null);
    try {
      await printHtml(html);
      setPrinted(true);
    } catch (e) {
      setPrintError(e instanceof Error ? e.message : String(e));
    } finally {
      setPrinting(false);
    }
  }, [html, printing]);

  useEffect(() => {
    if (!printed) return;
    const timer = setTimeout(onClose, 1200);
    return () => clearTimeout(timer);
  }, [printed, onClose]);

  let buttonText = "Print";
  if (printing) buttonText = "Printing…";
  if (printed) buttonText = "Printed";

  return (
    <div className="mb-4 overflow-hidden rounded-xl border border-border bg-surface">
      <div className="flex items-center justify-between border-b border-border bg-elevated/30 px-4 py-2">
        <span className="text-xs font-medium text-content-secondary">
          {title}
          {subtitle && <span className="ml-2 text-content-muted">{subtitle}</span>}
        </span>
        <div className="flex items-center gap-2">
          {printError && (
            <span className="max-w-[16rem] truncate text-[11px] text-red-500" title={printError}>
              {printError}
            </span>
          )}
          <button
            onClick={handlePrint}
            disabled={!html || printing || printed}
            className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors disabled:cursor-not-allowed ${
              printed
                ? "bg-green-500/15 text-green-600 disabled:opacity-100 dark:text-green-400"
                : "bg-accent/15 text-accent hover:bg-accent/25 disabled:opacity-40"
            }`}
          >
            {printed ? <Check size={12} /> : <Printer size={12} />}
            {buttonText}
          </button>
          <button
            onClick={onClose}
            aria-label="Close"
            className="rounded-md p-1 text-content-muted transition-colors hover:bg-elevated hover:text-content-primary"
          >
            <X size={14} />
          </button>
        </div>
      </div>

      {html && (
        <iframe srcDoc={html} className="w-full border-0 bg-white" style={{ height: VIEWER_HEIGHT }} title={title} />
      )}
    </div>
  );
}
