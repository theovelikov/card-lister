import { useNavigationGuard } from "@/hooks/useNavigationGuard";
import { AlertTriangle } from "lucide-react";

export function NavigationBlockerDialog() {
  const { pendingNavigation, activeBlockerMessage, confirmNavigation, cancelNavigation } = useNavigationGuard();

  if (!pendingNavigation) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-xl border border-border bg-surface p-6 shadow-dropdown">
        <div className="mb-4 flex items-center gap-3">
          <AlertTriangle size={24} className="shrink-0 text-yellow-500" />
          <h3 className="text-content text-lg font-semibold">Work in progress</h3>
        </div>
        <p className="mb-6 text-sm text-content-muted">{activeBlockerMessage}</p>
        <div className="flex justify-end gap-3">
          <button
            onClick={cancelNavigation}
            className="text-content hover:bg-surface-hover rounded-lg border border-border px-4 py-2 text-sm font-medium transition-colors"
          >
            Stay on Page
          </button>
          <button
            onClick={confirmNavigation}
            className="rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-red-700"
          >
            Leave Anyway
          </button>
        </div>
      </div>
    </div>
  );
}
