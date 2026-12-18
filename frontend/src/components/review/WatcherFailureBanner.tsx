import { getWatcherStatus, retryWatcherErrors } from "@/lib/api";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";

export function WatcherFailureBanner({ sessionId }: { sessionId: string }) {
  const [errorCount, setErrorCount] = useState<number>(0);
  const [realSubfolder, setRealSubfolder] = useState<string>("");
  const [retrying, setRetrying] = useState(false);
  const [dismissed, setDismissed] = useState(false);

  const derivedSubfolder = sessionId.replace(/^watcher-(?:w\d+-)?/, "");

  useEffect(() => {
    if (!sessionId.startsWith("watcher-")) return;
    getWatcherStatus()
      .then((s) => {
        const entry = s.error_summary?.find((e) => e.subfolder.toLowerCase().replace(/ /g, "-") === derivedSubfolder);
        setErrorCount(entry?.error_count ?? 0);
        setRealSubfolder(entry?.subfolder ?? derivedSubfolder);
        setDismissed(false);
      })
      .catch(() => {});
  }, [sessionId, derivedSubfolder]);

  if (!sessionId.startsWith("watcher-") || errorCount === 0 || dismissed) return null;

  const handleRetry = async () => {
    setRetrying(true);
    try {
      await retryWatcherErrors(realSubfolder);
      setErrorCount(0);
    } catch {
      // error is transient, user can try again
    } finally {
      setRetrying(false);
    }
  };

  return (
    <div className="mb-4 flex items-center justify-between rounded-lg border border-amber-500/30 bg-amber-500/5 px-4 py-3">
      <div className="flex items-center gap-2.5">
        <AlertTriangle size={16} className="shrink-0 text-amber-400" />
        <span className="text-sm text-amber-300">
          <span className="font-medium">
            {errorCount} scan{errorCount !== 1 ? "s" : ""} failed
          </span>{" "}
          in this session
        </span>
      </div>
      <div className="flex items-center gap-2">
        <button
          onClick={handleRetry}
          disabled={retrying}
          className="inline-flex items-center gap-1.5 rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-300 transition-colors hover:bg-amber-500/20 disabled:opacity-50"
        >
          <RotateCcw size={12} className={retrying ? "animate-spin" : ""} />
          {retrying ? "Retrying…" : "Retry Failed"}
        </button>
        <button
          onClick={() => setDismissed(true)}
          className="rounded-md px-2 py-1.5 text-xs text-amber-400/60 transition-colors hover:text-amber-300"
        >
          Dismiss
        </button>
      </div>
    </div>
  );
}
