import { EbayKeysForm } from "@/components/app/EbayKeysForm";
import { useAppInfo } from "@/hooks/useAppInfo";
import { getAppInfo } from "@/lib/api/app";
import { getEbayAuthStatus, getEbayAuthUrl } from "@/lib/api/ebay";
import { apiErrorMessage } from "@/lib/grader/format";
import type { EbayAuthStatus } from "@/types";
import { CheckCircle2, ChevronDown, ExternalLink, Loader2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

const POLL_INTERVAL_MS = 2000;
const POLL_LIMIT_MS = 10 * 60 * 1000;

function ebayConnectedLabel(status: Pick<EbayAuthStatus, "username">): string {
  if (status.username) return `Connected as ${status.username}`;
  return "Connected to eBay";
}

export function EbaySignIn({ onConnected }: { onConnected?: (status: EbayAuthStatus) => void }) {
  const { setInfo } = useAppInfo();
  const [authUrl, setAuthUrl] = useState<string | null>(null);
  const [waitingSince, setWaitingSince] = useState<number | null>(null);
  const [connected, setConnected] = useState<EbayAuthStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const onConnectedRef = useRef(onConnected);

  useEffect(() => {
    onConnectedRef.current = onConnected;
  }, [onConnected]);

  const loadUrl = useCallback(async () => {
    try {
      const { auth_url } = await getEbayAuthUrl();
      setAuthUrl(auth_url);
    } catch (err) {
      setError(apiErrorMessage(err));
    }
  }, []);

  useEffect(() => {
    void loadUrl();
  }, [loadUrl]);

  useEffect(() => {
    if (waitingSince === null) return;
    const tick = async () => {
      if (Date.now() - waitingSince > POLL_LIMIT_MS) {
        setWaitingSince(null);
        setError("Card Lister didn't hear back from eBay. Click the button to try again.");
        return;
      }
      try {
        const info = await getAppInfo();
        setInfo(info);
        if (!info.ebay.connected) return;
        setWaitingSince(null);
        const status = await getEbayAuthStatus();
        setConnected(status);
        onConnectedRef.current?.(status);
      } catch {
        return;
      }
    };
    const timer = setInterval(() => void tick(), POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [waitingSince, setInfo]);

  if (connected) {
    return (
      <p className="flex items-center gap-2 text-sm font-medium text-green-600 dark:text-green-400">
        <CheckCircle2 size={16} />
        {ebayConnectedLabel(connected)}
      </p>
    );
  }

  const handleClick = () => {
    setError(null);
    setWaitingSince(Date.now());
    void loadUrl();
  };

  return (
    <div className="space-y-3">
      {authUrl ? (
        <a
          href={authUrl}
          target="_blank"
          rel="noopener noreferrer"
          onClick={handleClick}
          className="inline-flex items-center gap-2 rounded-lg px-5 py-3 text-sm font-semibold text-white shadow-sm transition-all hover:opacity-90"
          style={{ backgroundColor: "#0064D2" }}
        >
          Sign in with eBay
          <ExternalLink size={15} />
        </a>
      ) : (
        <span className="inline-flex items-center gap-2 text-xs text-content-muted">
          <Loader2 size={14} className="animate-spin" /> Preparing eBay sign-in…
        </span>
      )}
      {waitingSince !== null && (
        <p className="flex items-center gap-2 text-xs text-content-muted">
          <Loader2 size={13} className="animate-spin" />
          Finish signing in to eBay in your browser. This page updates by itself.
        </p>
      )}
      {error && <p className="text-xs text-red-500">{error}</p>}
    </div>
  );
}

export function OwnKeysDisclosure({ onSaved }: { onSaved?: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded-lg border border-border bg-inset">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center justify-between px-4 py-3 text-left text-xs font-medium text-content-secondary"
      >
        Advanced: use your own eBay developer keys
        <ChevronDown size={14} className={`transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div className="border-t border-border px-4 py-4">
          <EbayKeysForm onSaved={onSaved} />
        </div>
      )}
    </div>
  );
}
