import { getEbayKeys, saveEbayKeys } from "@/lib/api/app";
import { apiErrorMessage } from "@/lib/grader/format";
import type { EbayKeys } from "@/types";
import { Check, ExternalLink, KeyRound, Loader2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";

const HOW_TO_STEPS = [
  {
    text: "Sign in at developer.ebay.com with your eBay account and join the (free) developer program.",
    link: "https://developer.ebay.com/my/keys",
  },
  {
    text: "Under Application Keys, create a Production keyset. Copy its App ID (Client ID) and Cert ID (Client Secret).",
  },
  {
    text: 'Open User Tokens for that keyset, choose "Get a Token from eBay via Your Application" and add an eBay Redirect URL. eBay gives it a name — that is your RuName.',
  },
  {
    text: "Set the redirect's auth accepted URL to any https page (for example https://example.com/). After you approve access, you'll copy the code from that page's address bar into Card Lister.",
  },
];

function EbayKeysHowTo() {
  return (
    <ol className="space-y-2 text-xs leading-relaxed text-content-muted">
      {HOW_TO_STEPS.map((step, i) => (
        <li key={step.text} className="flex gap-2.5">
          <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-accent/15 text-[11px] font-semibold text-accent">
            {i + 1}
          </span>
          <span>
            {step.text}
            {step.link && (
              <a
                href={step.link}
                target="_blank"
                rel="noopener noreferrer"
                className="ml-1 inline-flex items-center gap-0.5 text-accent hover:underline"
              >
                Open <ExternalLink size={11} />
              </a>
            )}
          </span>
        </li>
      ))}
    </ol>
  );
}

export function EbayKeysForm({ onSaved }: { onSaved?: (keys: EbayKeys) => void }) {
  const [keys, setKeys] = useState<EbayKeys | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [ruName, setRuName] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getEbayKeys()
      .then((loaded) => {
        setKeys(loaded);
        setClientId(loaded.client_id);
        setRuName(loaded.ru_name);
      })
      .catch(() => setUnavailable(true));
  }, []);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSaved(false);
    setError(null);
    try {
      const next = await saveEbayKeys({
        client_id: clientId.trim(),
        client_secret: clientSecret.trim() || null,
        ru_name: ruName.trim(),
      });
      setKeys(next);
      setClientSecret("");
      setSaved(true);
      onSaved?.(next);
    } catch (err) {
      setError(apiErrorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  if (unavailable) {
    return <p className="text-xs text-content-muted">This version of Card Lister can't store eBay keys yet.</p>;
  }

  if (!keys) {
    return (
      <div className="flex items-center gap-2 py-4 text-xs text-content-muted">
        <Loader2 size={14} className="animate-spin" /> Loading your eBay keys…
      </div>
    );
  }

  if (keys.source === "env") {
    return (
      <div className="flex items-start gap-2.5 rounded-lg border border-border bg-inset p-3 text-xs text-content-secondary">
        <KeyRound size={15} className="mt-0.5 shrink-0 text-content-muted" />
        <span>
          Your eBay keys come from the <code className="rounded bg-elevated px-1 py-0.5">.env</code> file on this
          computer, so they can't be changed here. Edit that file and restart Card Lister to change them.
        </span>
      </div>
    );
  }

  const secretPlaceholder = keys.has_secret ? "Saved — leave blank to keep it" : "Your Cert ID";
  const missingSecret = !keys.has_secret && !clientSecret.trim();

  return (
    <div className="space-y-4">
      <EbayKeysHowTo />
      <form onSubmit={handleSubmit} className="space-y-3">
        <label className="block">
          <span className="mb-1 block text-xs font-medium text-content-secondary">Client ID (App ID)</span>
          <input
            className="input-field font-mono"
            value={clientId}
            onChange={(e) => setClientId(e.target.value)}
            placeholder="YourName-CardList-PRD-…"
            autoComplete="off"
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs font-medium text-content-secondary">Client Secret (Cert ID)</span>
          <input
            type="password"
            className="input-field font-mono"
            value={clientSecret}
            onChange={(e) => setClientSecret(e.target.value)}
            placeholder={secretPlaceholder}
            autoComplete="new-password"
            required={!keys.has_secret}
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs font-medium text-content-secondary">RuName (redirect name)</span>
          <input
            className="input-field font-mono"
            value={ruName}
            onChange={(e) => setRuName(e.target.value)}
            placeholder="Your_Name-YourName-CardLi-abcdef"
            autoComplete="off"
          />
        </label>
        <div className="flex items-center gap-3">
          <button
            type="submit"
            className="btn-primary"
            disabled={saving || !clientId.trim() || !ruName.trim() || missingSecret}
          >
            {saving ? <Loader2 size={14} className="animate-spin" /> : <KeyRound size={14} />}
            {saving ? "Saving…" : "Save keys"}
          </button>
          {saved && (
            <span className="inline-flex items-center gap-1 text-xs text-green-500">
              <Check size={13} /> Saved
            </span>
          )}
        </div>
        {error && <p className="text-xs text-red-500">{error}</p>}
      </form>
    </div>
  );
}
