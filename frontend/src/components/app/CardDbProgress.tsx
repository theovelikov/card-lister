import { formatMegabytes } from "@/hooks/useCardDbInstall";
import type { CardDbState, CardDbStatus } from "@/types";

const STATE_LABELS: Record<CardDbState, string> = {
  idle: "Waiting to start",
  downloading: "Downloading",
  verifying: "Checking the download",
  installing: "Installing",
  done: "Installed",
  error: "Stopped",
};

function percentDone(status: CardDbStatus): number {
  if (status.state === "done") return 100;
  if (status.bytes_total <= 0) return 0;
  return Math.min(100, Math.round((status.bytes_done / status.bytes_total) * 100));
}

export function CardDbProgress({ status }: { status: CardDbStatus }) {
  const percent = percentDone(status);
  const sizeKnown = status.bytes_total > 0;
  return (
    <div className="space-y-2">
      <div className="flex items-baseline justify-between text-sm">
        <span className="font-medium text-content-primary">{STATE_LABELS[status.state]}</span>
        <span className="font-mono text-xs text-content-muted">
          {sizeKnown
            ? `${formatMegabytes(status.bytes_done)} of ${formatMegabytes(status.bytes_total)}`
            : formatMegabytes(status.bytes_done)}
        </span>
      </div>
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="h-2.5 overflow-hidden rounded-full bg-overlay/[0.08]"
      >
        <div
          className="h-full rounded-full bg-accent transition-[width] duration-500"
          style={{ width: `${percent}%` }}
        />
      </div>
    </div>
  );
}
