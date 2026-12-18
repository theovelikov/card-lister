import { useAppInfo } from "@/hooks/useAppInfo";
import { useCardDbInstall } from "@/hooks/useCardDbInstall";
import { Database, Loader2 } from "lucide-react";

export function LimitedModeBanner({ onResume }: { onResume: () => void }) {
  const { refresh } = useAppInfo();
  const { busy } = useCardDbInstall(() => void refresh());
  const message = busy
    ? "Limited mode — the card database is still downloading. Scans will be recognized once it finishes."
    : "Limited mode — the card database isn't installed, so scans can't be recognized yet.";
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-amber-500/20 bg-amber-500/[0.08] px-4 py-2 text-sm">
      {busy ? (
        <Loader2 size={15} className="shrink-0 animate-spin text-amber-500" />
      ) : (
        <Database size={15} className="shrink-0 text-amber-500" />
      )}
      <span className="flex-1 text-content-primary">{message}</span>
      <button onClick={onResume} className="btn-secondary py-1 text-xs">
        Resume setup
      </button>
    </div>
  );
}
