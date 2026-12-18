import { CardDbProgress } from "@/components/app/CardDbProgress";
import { useAppInfo } from "@/hooks/useAppInfo";
import { useCardDbInstall } from "@/hooks/useCardDbInstall";
import { Database, Download, Loader2 } from "lucide-react";

export function CardDbRequired() {
  const { refresh } = useAppInfo();
  const { status, error, busy, start } = useCardDbInstall(() => void refresh());

  return (
    <div className="mt-3 rounded-lg border border-amber-500/30 bg-amber-500/[0.06] px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <Database size={16} className="shrink-0 text-amber-500" />
        <div className="min-w-[12rem] flex-1">
          <p className="text-sm font-medium text-content-primary">Install the card database first</p>
          <p className="text-xs text-content-muted">
            Card Lister compares each scan against every printed card, so it needs this download before it can recognize
            anything.
          </p>
        </div>
        <button type="button" onClick={() => void start()} disabled={busy} className="btn-primary shrink-0 text-sm">
          {busy ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />}
          {busy ? "Installing..." : "Install card database"}
        </button>
      </div>
      {status && busy && (
        <div className="mt-3">
          <CardDbProgress status={status} />
        </div>
      )}
      {error && <p className="mt-2 text-xs text-red-500">{error}</p>}
    </div>
  );
}
