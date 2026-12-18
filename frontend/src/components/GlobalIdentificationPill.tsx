import { useActiveIngests } from "@/hooks/useActiveIngests";
import { Loader2 } from "lucide-react";
import { useLocation, useNavigate } from "react-router-dom";

/**
 * Floating, cross-page indicator for a drop the server is still identifying.
 *
 * Identification outlives this tab, so the state comes from polling rather than
 * from anything in memory — the pill shows up on a fresh reload, or on a phone,
 * for a drop started somewhere else. Clicking opens the session.
 */
export function GlobalIdentificationPill() {
  const activeIngests = useActiveIngests();
  const navigate = useNavigate();
  const location = useLocation();

  const ingest = activeIngests[0];
  if (!ingest) return null;
  // The review page for that session shows its own inline progress panel.
  if (location.pathname === `/review/${encodeURIComponent(ingest.id)}`) return null;

  const done = ingest.identified + ingest.errored;
  const extra = activeIngests.length - 1;

  return (
    <button
      type="button"
      onClick={() => navigate(`/review/${encodeURIComponent(ingest.id)}`)}
      title={`Open ${ingest.name || "session"}`}
      className="absolute bottom-4 right-4 z-50 flex items-center gap-2 rounded-full bg-surface px-4 py-2 text-sm text-content-secondary shadow-lg ring-1 ring-overlay/10 transition-colors hover:text-content-primary"
    >
      <Loader2 size={14} className="animate-spin text-accent" />
      <span>
        Identifying {done}/{ingest.total}
        {extra > 0 && ` (+${extra} more)`}
      </span>
    </button>
  );
}
