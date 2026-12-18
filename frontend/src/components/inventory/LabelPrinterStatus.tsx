import {
  BLUETOOTH_SETTINGS_URL,
  EMPTY_CHOOSER_MESSAGE,
  connectLabelPrinter,
  reconnectRememberedPrinter,
  useLabelPrinter,
} from "@/lib/labelPrinter";
import { Bluetooth, Loader2, WifiOff } from "lucide-react";
import { useEffect } from "react";

export function LabelPrinterBadge() {
  const printer = useLabelPrinter();

  useEffect(() => {
    void reconnectRememberedPrinter();
  }, []);

  if (printer.kind === "unsupported") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/25 bg-amber-500/10 px-2.5 py-1.5 text-xs font-medium text-amber-600 dark:text-amber-400">
        <WifiOff size={13} />
        Labels print from Chrome on a computer
      </span>
    );
  }

  if (printer.kind === "ready") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium text-content-muted">
        <span className="h-2 w-2 rounded-full bg-green-500" />
        Label printer ready
      </span>
    );
  }

  if (printer.kind === "printing") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium text-accent">
        <Loader2 size={13} className="animate-spin" />
        Printing {printer.printed} of {printer.total}
      </span>
    );
  }

  const connecting = printer.kind === "connecting";
  const shownError = printer.kind === "disconnected" ? printer.error : null;

  const connect = () => connectLabelPrinter().catch(() => undefined);

  return (
    <span className="inline-flex items-center gap-2">
      {shownError && (
        <span className="max-w-[24rem] text-right text-xs text-amber-600 dark:text-amber-400">{shownError}</span>
      )}
      {shownError === EMPTY_CHOOSER_MESSAGE && (
        <a
          href={BLUETOOTH_SETTINGS_URL}
          className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 px-2.5 py-1.5 text-xs font-medium text-amber-600 transition-colors hover:bg-amber-500/10 dark:text-amber-400"
        >
          Open Bluetooth settings
        </a>
      )}
      <button
        onClick={connect}
        disabled={connecting}
        className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-overlay/[0.06] disabled:opacity-60"
      >
        {connecting ? <Loader2 size={13} className="animate-spin" /> : <Bluetooth size={13} />}
        {connecting ? "Connecting…" : "Connect label printer"}
      </button>
    </span>
  );
}

export function LabelPrintProgress() {
  const printer = useLabelPrinter();
  if (printer.kind !== "printing") return null;
  const percent = printer.total ? Math.round((printer.printed / printer.total) * 100) : 0;
  return (
    <div className="mb-3 flex items-center gap-2 rounded-lg border border-accent/20 bg-accent/5 px-3 py-2 text-xs text-accent">
      <Loader2 size={13} className="animate-spin" />
      <span>
        Printing {printer.printed} of {printer.total} label{printer.total === 1 ? "" : "s"}…
      </span>
      <span className="ml-auto h-1.5 w-24 overflow-hidden rounded-full bg-accent/15">
        <span className="block h-full rounded-full bg-accent transition-all" style={{ width: `${percent}%` }} />
      </span>
    </div>
  );
}
