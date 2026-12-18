import { EbayKeysForm } from "@/components/app/EbayKeysForm";
import { EbaySignIn, OwnKeysDisclosure } from "@/components/app/EbaySignIn";
import { useAppInfo } from "@/hooks/useAppInfo";
import { exchangeEbayCode } from "@/lib/api/ebay";
import { apiErrorMessage } from "@/lib/grader/format";
import { Check, FileSpreadsheet, Link2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

function formatDuration(seconds: number): string {
  if (seconds <= 0) return "expired";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d > 30) return `${Math.floor(d / 30)} months`;
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m`;
  return `${seconds}s`;
}

function CsvNote() {
  return (
    <p className="flex items-start gap-2 text-xs text-content-muted">
      <FileSpreadsheet size={14} className="mt-px shrink-0" />
      No eBay account connected? You can still export your cards as a CSV file and upload it in eBay Seller Hub
      yourself.
    </p>
  );
}

function PasteCodeFallback({ onConnected }: { onConnected: () => void }) {
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await exchangeEbayCode(code.trim());
      onConnected();
    } catch (err) {
      setError(apiErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} className="text-xs text-accent hover:underline">
        eBay sign-in didn't come back to Card Lister?
      </button>
    );
  }

  return (
    <div className="space-y-2">
      <p className="text-xs text-content-muted">
        Copy the whole address from your browser's address bar after approving on eBay and paste it here.
      </p>
      <textarea
        value={code}
        onChange={(e) => setCode(e.target.value)}
        placeholder="http://127.0.0.1:…/api/auth/ebay/broker-callback?code=…&state=…"
        aria-label="Sign-in address"
        rows={3}
        className="w-full rounded-lg border border-border bg-elevated px-3 py-2 font-mono text-xs text-content-primary placeholder:text-content-faint"
      />
      <button type="button" onClick={() => void submit()} disabled={busy || !code.trim()} className="btn-secondary">
        {busy ? "Connecting…" : "Connect"}
      </button>
      {error && <p className="text-xs text-red-500">{error}</p>}
    </div>
  );
}

function BrokerSignInSection({ onConnected }: { onConnected: () => void }) {
  return (
    <div className="rounded-lg border border-border bg-inset p-5">
      <p className="text-sm font-medium text-content-primary">Connect your eBay seller account</p>
      <p className="mt-1 text-xs text-content-muted">
        Sign in on eBay's own page and approve Card Lister. Your eBay password never passes through Card Lister.
      </p>
      <div className="mt-4">
        <EbaySignIn onConnected={onConnected} />
      </div>
      <div className="mt-3">
        <PasteCodeFallback onConnected={onConnected} />
      </div>
      <div className="mt-4">
        <CsvNote />
      </div>
    </div>
  );
}

function DeveloperKeysSection({ onSaved }: { onSaved: () => void }) {
  return (
    <div className="rounded-lg border border-border bg-inset p-5">
      <p className="text-sm font-medium text-content-primary">Your eBay developer keys</p>
      <p className="mt-1 text-xs text-content-muted">
        Publishing straight to eBay uses your own free eBay developer keys. Set them up once:
      </p>
      <div className="mt-4">
        <EbayKeysForm onSaved={onSaved} />
      </div>
      <div className="mt-4">
        <CsvNote />
      </div>
    </div>
  );
}

export default function EbayAccountTab() {
  const { legacy, info, loaded, refresh, devMode } = useAppInfo();
  const brokerMode = !legacy && info.ebay.mode === "broker";
  const appInfoConnected = info.ebay.connected;
  const [searchParams] = useSearchParams();
  const returnedError = searchParams.get("ebay_error");
  const returnedConnected = searchParams.get("ebay_connected") === "true";
  const [status, setStatus] = useState<{
    connected: boolean;
    username?: string;
    expires_at?: string;
    token_lifetime?: number;
    expires_in_seconds?: number;
    has_refresh_token?: boolean;
    refresh_token_expires_at?: string;
    refresh_token_expires_in_seconds?: number;
    needs_sign_in?: boolean;
    message?: string;
    sandbox: boolean;
  } | null>(null);
  const [loading, setLoading] = useState(true);
  const [switchingMode, setSwitchingMode] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [authCode, setAuthCode] = useState("");
  const [exchangingCode, setExchangingCode] = useState(false);
  const [manualAccessToken, setManualAccessToken] = useState("");
  const [savingTokens, setSavingTokens] = useState(false);
  const [showManualFallback, setShowManualFallback] = useState(false);

  const fetchStatus = useCallback(async () => {
    try {
      const { getEbayAuthStatus } = await import("@/lib/api");
      const s = await getEbayAuthStatus();
      setStatus(s);
      return s;
    } catch {
      setStatus({ connected: false, sandbox: true });
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchStatus();
  }, [fetchStatus]);

  const statusConnected = status?.connected;
  useEffect(() => {
    if (legacy || statusConnected === undefined || statusConnected === appInfoConnected) return;
    void refresh();
  }, [legacy, statusConnected, appInfoConnected, refresh]);

  const showSandboxSwitch = devMode || !!status?.sandbox;

  const handleKeysSaved = () => {
    void Promise.all([refresh(), fetchStatus()]);
  };

  const handleOpenConsent = async () => {
    setError(null);
    try {
      const { getEbayAuthUrl } = await import("@/lib/api");
      const { auth_url } = await getEbayAuthUrl();
      window.open(auth_url, "_blank");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to get authorization URL");
    }
  };

  const handleExchangeCode = async () => {
    if (!authCode.trim()) return;
    setExchangingCode(true);
    setError(null);
    try {
      const { exchangeEbayCode } = await import("@/lib/api");
      const updated = await exchangeEbayCode(authCode.trim());
      setStatus(updated);
      setAuthCode("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to exchange authorization code");
    } finally {
      setExchangingCode(false);
    }
  };

  const handleDisconnect = async () => {
    try {
      const { disconnectEbay } = await import("@/lib/api");
      await disconnectEbay();
      setStatus({ connected: false, sandbox: status?.sandbox ?? true });
    } catch {
      setError("Failed to disconnect");
    }
  };

  const handleModeToggle = async () => {
    if (!status || switchingMode) return;
    const newSandbox = !status.sandbox;
    setSwitchingMode(true);
    setError(null);
    try {
      const { setEbayMode } = await import("@/lib/api");
      const updated = await setEbayMode(newSandbox);
      setStatus(updated);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to switch environment");
    } finally {
      setSwitchingMode(false);
    }
  };

  const handleSaveTokens = async () => {
    if (!manualAccessToken.trim()) return;
    setSavingTokens(true);
    setError(null);
    try {
      const { setEbayTokens } = await import("@/lib/api");
      const updated = await setEbayTokens(manualAccessToken.trim());
      setStatus(updated);
      setManualAccessToken("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save tokens");
    } finally {
      setSavingTokens(false);
    }
  };

  if (loading || !loaded) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="h-6 w-6 animate-spin rounded-full border-2 border-content-faint border-t-accent" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold text-content-primary">eBay Account</h2>
        <p className="mt-1 text-sm text-content-muted">
          Connect your eBay seller account to publish listings directly and access enhanced pricing data.
        </p>
      </div>

      {returnedConnected && status?.connected && (
        <div className="rounded-lg border border-green-300 bg-green-50 px-4 py-3 text-sm text-green-700 dark:border-green-900/50 dark:bg-green-950/20 dark:text-green-400">
          eBay is connected. If you signed in from the Card Lister app, you can close this browser tab.
        </div>
      )}
      {returnedError && (
        <div className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-600 dark:border-red-900 dark:bg-red-950/50 dark:text-red-400">
          {returnedError}
        </div>
      )}

      {status?.needs_sign_in && (
        <div
          role="alert"
          className="rounded-lg border border-yellow-300 bg-yellow-50 px-4 py-3 text-sm text-yellow-700 dark:border-yellow-900/50 dark:bg-yellow-950/20 dark:text-yellow-400"
        >
          {status.message ?? "Your eBay sign-in has expired. Sign in to eBay again below."}
        </div>
      )}

      {!legacy && !brokerMode && <DeveloperKeysSection onSaved={handleKeysSaved} />}

      {!brokerMode && (
        <div className="rounded-lg border border-border bg-inset p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium text-content-primary">Environment</p>
              <p className="mt-0.5 text-xs text-content-muted">
                {status?.sandbox
                  ? "Sandbox — eBay's test site. Nothing is really listed or sold."
                  : "Production — your real eBay store."}
              </p>
            </div>
            {showSandboxSwitch && (
              <div className="flex items-center gap-3">
                <span
                  className={`text-xs font-medium ${status?.sandbox ? "text-content-faint" : "text-content-secondary"}`}
                >
                  Production
                </span>
                <button
                  role="switch"
                  aria-checked={status?.sandbox ?? true}
                  disabled={switchingMode}
                  onClick={handleModeToggle}
                  className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-all duration-200 disabled:opacity-50 ${
                    status?.sandbox ? "bg-yellow-500 dark:bg-yellow-600" : "bg-green-500 dark:bg-green-600"
                  }`}
                >
                  <span
                    className={`inline-block h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${
                      status?.sandbox ? "translate-x-[22px]" : "translate-x-[3px]"
                    }`}
                  />
                </button>
                <span
                  className={`text-xs font-medium ${status?.sandbox ? "text-yellow-600 dark:text-yellow-400" : "text-content-faint"}`}
                >
                  Sandbox
                </span>
              </div>
            )}
          </div>
        </div>
      )}

      {status?.connected && (
        <div className="rounded-lg border border-green-300 bg-green-50 p-6 dark:border-green-900/50 dark:bg-green-950/20">
          <div className="flex items-start justify-between">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-full bg-green-100 dark:bg-green-900/40">
                <Check size={20} className="text-green-600 dark:text-green-400" />
              </div>
              <div>
                <p className="text-sm font-semibold text-green-700 dark:text-green-400">
                  {status.username ? `Connected as ${status.username}` : "Connected to eBay"}
                  {status.sandbox && (
                    <span className="ml-2 rounded bg-yellow-100 px-1.5 py-0.5 text-xs font-normal text-yellow-700 dark:bg-yellow-900/50 dark:text-yellow-400">
                      Sandbox
                    </span>
                  )}
                </p>
                {status.expires_at && (
                  <p className="text-xs text-content-muted">
                    Access token expires: {new Date(status.expires_at).toLocaleString()}
                    {status.expires_in_seconds != null && (
                      <span className={status.expires_in_seconds <= 0 ? "ml-1 text-red-500" : "ml-1"}>
                        ({formatDuration(status.expires_in_seconds)} remaining)
                      </span>
                    )}
                  </p>
                )}
                {status.has_refresh_token ? (
                  <p className="text-xs text-green-600 dark:text-green-400">
                    Auto-renew enabled
                    {status.refresh_token_expires_in_seconds != null && (
                      <span className="ml-1 text-content-muted">
                        — OAuth valid for {formatDuration(status.refresh_token_expires_in_seconds)}
                      </span>
                    )}
                  </p>
                ) : (
                  <p className="text-xs text-yellow-600 dark:text-yellow-400">
                    No refresh token — token will not auto-renew
                  </p>
                )}
              </div>
            </div>
            <button
              onClick={handleDisconnect}
              className="rounded-lg border border-red-300 bg-red-50 px-3 py-1.5 text-xs font-medium text-red-600 transition-colors hover:bg-red-100 dark:border-red-900 dark:bg-red-950/50 dark:text-red-400 dark:hover:bg-red-900/50"
            >
              Disconnect
            </button>
          </div>
        </div>
      )}
      {!status?.connected && brokerMode && (
        <div className="space-y-4">
          <BrokerSignInSection onConnected={() => void fetchStatus()} />
          <OwnKeysDisclosure onSaved={handleKeysSaved} />
        </div>
      )}
      {!status?.connected && !brokerMode && (
        <div className="space-y-4">
          {/* OAuth Authorization Code Flow */}
          <div className="rounded-lg border border-border bg-inset p-5">
            <p className="text-sm font-medium text-content-primary">Connect via OAuth</p>
            <p className="mt-1 text-xs text-content-muted">
              Authorize this app on eBay, then paste the address eBay sends you to. This grants a refresh token valid
              for ~18 months.
            </p>

            <div className="mt-4 space-y-4">
              <div>
                <p className="mb-1.5 text-xs font-medium text-content-secondary">Step 1: Authorize on eBay</p>
                <button
                  onClick={handleOpenConsent}
                  className="inline-flex items-center gap-2 rounded-lg px-4 py-2 text-xs font-semibold text-white shadow-sm transition-all hover:opacity-90"
                  style={{ backgroundColor: "#0064D2" }}
                >
                  <Link2 size={14} />
                  Open eBay Authorization
                  <span className="rounded bg-white/20 px-1.5 py-0.5 text-[10px]">
                    {status?.sandbox ? "Sandbox" : "Production"}
                  </span>
                </button>
              </div>

              <div className="space-y-2">
                <p className="text-xs font-medium text-content-secondary">Step 2: Paste the address</p>
                <p className="text-[11px] text-content-faint">
                  After authorizing, you'll be redirected to a URL like:{" "}
                  <code className="rounded bg-elevated px-1 py-0.5">
                    https://...?state=...&code=v%5E1.1...&expires_in=299
                  </code>
                  . Copy the whole address from the address bar and paste it below.
                </p>
                <textarea
                  value={authCode}
                  onChange={(e) => setAuthCode(e.target.value)}
                  placeholder="https://...?state=...&code=v%5E1.1%23i%5E1%23..."
                  rows={3}
                  className="w-full rounded-lg border border-border bg-elevated px-3 py-2 font-mono text-xs text-content-primary placeholder:text-content-faint"
                />
                <button
                  onClick={handleExchangeCode}
                  disabled={exchangingCode || !authCode.trim()}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-xs font-semibold text-white shadow-sm transition-all hover:opacity-90 disabled:opacity-60"
                  style={{ backgroundColor: "#0064D2" }}
                >
                  {exchangingCode ? (
                    <>
                      <div className="h-3 w-3 animate-spin rounded-full border-2 border-white/30 border-t-white" />
                      Exchanging...
                    </>
                  ) : (
                    "Exchange Code"
                  )}
                </button>
              </div>
            </div>
          </div>

          {/* Manual Access Token Fallback */}
          <div className="rounded-lg border border-border bg-inset p-5">
            <button
              onClick={() => setShowManualFallback(!showManualFallback)}
              className="flex w-full items-center justify-between text-left"
            >
              <div>
                <p className="text-sm font-medium text-content-primary">Manual Access Token</p>
                <p className="mt-0.5 text-xs text-content-muted">
                  Paste a 2-hour token from the Developer Portal (no auto-renew).
                </p>
              </div>
              <span className="text-xs text-content-faint">{showManualFallback ? "Hide" : "Show"}</span>
            </button>

            {showManualFallback && (
              <div className="mt-4 space-y-3">
                <a
                  href={
                    status?.sandbox
                      ? "https://developer.ebay.com/my/auth/?env=sandbox&index=0"
                      : "https://developer.ebay.com/my/auth/?env=production&index=0"
                  }
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-elevated px-3 py-2 text-xs font-medium text-content-secondary transition-colors hover:bg-inset"
                >
                  <Link2 size={14} />
                  Open eBay Developer Portal
                  <span className="rounded bg-surface px-1.5 py-0.5 text-[10px] text-content-muted">
                    {status?.sandbox ? "Sandbox" : "Production"}
                  </span>
                </a>
                <div>
                  <label className="mb-1 block text-xs text-content-muted">Access Token</label>
                  <textarea
                    value={manualAccessToken}
                    onChange={(e) => setManualAccessToken(e.target.value)}
                    placeholder="v^1.1#i^1#p^3#..."
                    rows={3}
                    className="w-full rounded-lg border border-border bg-elevated px-3 py-2 font-mono text-xs text-content-primary placeholder:text-content-faint"
                  />
                </div>
                <button
                  onClick={handleSaveTokens}
                  disabled={savingTokens || !manualAccessToken.trim()}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-xs font-semibold text-white shadow-sm transition-all hover:opacity-90 disabled:opacity-60"
                  style={{ backgroundColor: "#0064D2" }}
                >
                  {savingTokens ? (
                    <>
                      <div className="h-3 w-3 animate-spin rounded-full border-2 border-white/30 border-t-white" />
                      Saving...
                    </>
                  ) : (
                    "Save Token"
                  )}
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-600 dark:border-red-900 dark:bg-red-950/50 dark:text-red-400">
          {error}
        </div>
      )}
    </div>
  );
}
