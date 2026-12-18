import { CardDbProgress } from "@/components/app/CardDbProgress";
import { TesseractHelp } from "@/components/app/TesseractHelp";
import { Modal } from "@/components/ui/Modal";
import Toggle from "@/components/ui/Toggle";
import { useAppInfo } from "@/hooks/useAppInfo";
import { formatMegabytes, useCardDbInstall } from "@/hooks/useCardDbInstall";
import { BACKUP_URL, restoreBackup, setDevMode } from "@/lib/api/app";
import { apiErrorMessage } from "@/lib/grader/format";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  Loader2,
  RefreshCw,
  RotateCcw,
  Upload,
} from "lucide-react";
import { useRef, useState, type ChangeEvent, type ReactNode } from "react";

function Section({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <section className="rounded-lg border border-border bg-inset p-4">
      <h3 className="text-sm font-semibold text-content-primary">{title}</h3>
      {description && <p className="mt-0.5 text-xs text-content-muted">{description}</p>}
      <div className="mt-3">{children}</div>
    </section>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 py-1 text-sm">
      <span className="w-36 shrink-0 text-xs text-content-muted">{label}</span>
      <span className="min-w-0 flex-1 text-content-primary">{children}</span>
    </div>
  );
}

function DataFolder({ path }: { path: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(path);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="flex items-center gap-2">
      <code className="min-w-0 flex-1 break-all rounded bg-elevated px-2 py-1.5 font-mono text-xs text-content-primary">
        {path || "Unknown"}
      </code>
      <button onClick={() => void copy()} className="btn-secondary shrink-0 text-xs" disabled={!path}>
        {copied ? <Check size={13} /> : <Copy size={13} />}
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

function CardDatabase() {
  const { info, refresh } = useAppInfo();
  const { status, error, busy, start } = useCardDbInstall(() => void refresh());
  const db = info.card_db;
  const showProgress = status !== null && (busy || status.state === "error");

  return (
    <Section title="Card database" description="The list of every card Card Lister can recognize.">
      {db.installed ? (
        <>
          <Row label="Status">
            <span className="inline-flex items-center gap-1 text-green-500">
              <CheckCircle2 size={14} /> Installed
            </span>
          </Row>
          <Row label="Cards">{db.card_count.toLocaleString()}</Row>
          {db.version && <Row label="Database version">{db.version}</Row>}
          <Row label="Size on disk">{formatMegabytes(db.size_bytes)}</Row>
        </>
      ) : (
        <p className="text-sm text-amber-500">Not installed — scans can't be recognized until it is downloaded.</p>
      )}
      {showProgress && status && (
        <div className="mt-3">
          <CardDbProgress status={status} />
        </div>
      )}
      {error && <p className="mt-2 text-xs text-red-500">{error}</p>}
      <button onClick={() => void start()} disabled={busy} className="btn-secondary mt-3 text-xs">
        {busy ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />}
        {db.installed ? "Re-download card database" : "Download card database"}
      </button>
    </Section>
  );
}

function OcrStatus() {
  const { info, refresh } = useAppInfo();
  const [checking, setChecking] = useState(false);
  const { tesseract } = info;

  const recheck = async () => {
    setChecking(true);
    await refresh();
    setChecking(false);
  };

  return (
    <Section
      title="Text reading (OCR)"
      description="Tesseract reads set numbers to tell apart cards with the same art."
    >
      {tesseract.available ? (
        <>
          <Row label="Status">
            <span className="inline-flex items-center gap-1 text-green-500">
              <CheckCircle2 size={14} /> Ready
            </span>
          </Row>
          {tesseract.version && <Row label="Version">{tesseract.version}</Row>}
          {tesseract.path && (
            <Row label="Location">
              <span className="break-all font-mono text-xs">{tesseract.path}</span>
            </Row>
          )}
        </>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-amber-500">Not found. Install Tesseract, then press Re-check.</p>
          <TesseractHelp />
          <button onClick={() => void recheck()} disabled={checking} className="btn-secondary text-xs">
            {checking ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
            Re-check
          </button>
        </div>
      )}
    </Section>
  );
}

type RestoreState = { kind: "idle" } | { kind: "uploading" } | { kind: "done" } | { kind: "error"; message: string };

function BackupRestore() {
  const fileRef = useRef<HTMLInputElement>(null);
  const [pending, setPending] = useState<File | null>(null);
  const [restore, setRestore] = useState<RestoreState>({ kind: "idle" });

  const pickFile = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file) setPending(file);
  };

  const confirmRestore = async () => {
    if (!pending) return;
    const file = pending;
    setPending(null);
    setRestore({ kind: "uploading" });
    try {
      await restoreBackup(file);
      setRestore({ kind: "done" });
    } catch (err) {
      setRestore({ kind: "error", message: apiErrorMessage(err) });
    }
  };

  return (
    <Section
      title="Backup and restore"
      description="Save your inventory, scans and settings to one file. Your eBay sign-in and the card database aren't included: sign in to eBay again after a restore, and the card database can be downloaded again."
    >
      <div className="flex flex-wrap gap-2">
        <a href={BACKUP_URL} download className="btn-primary text-xs">
          <Download size={13} />
          Back up everything to a file
        </a>
        <button
          onClick={() => fileRef.current?.click()}
          disabled={restore.kind === "uploading"}
          className="btn-secondary text-xs"
        >
          {restore.kind === "uploading" ? <Loader2 size={13} className="animate-spin" /> : <Upload size={13} />}
          Restore from a backup file
        </button>
        <input
          ref={fileRef}
          type="file"
          accept=".cardlister,.zip"
          className="hidden"
          data-testid="restore-file"
          onChange={pickFile}
        />
      </div>

      {restore.kind === "done" && (
        <div className="mt-3 flex items-start gap-2.5 rounded-lg border border-green-500/25 bg-green-500/[0.06] p-3 text-sm">
          <RotateCcw size={16} className="mt-0.5 shrink-0 text-green-500" />
          <span className="text-content-primary">
            Backup restored. <strong>Restart Card Lister to finish</strong> — quit the app and open it again, then sign
            in to eBay again under Settings → eBay Account.
          </span>
        </div>
      )}
      {restore.kind === "error" && (
        <div className="mt-3 flex items-start gap-2.5 rounded-lg border border-red-500/25 bg-red-500/[0.06] p-3 text-sm">
          <AlertTriangle size={16} className="mt-0.5 shrink-0 text-red-500" />
          <span className="text-content-primary">Couldn't restore that file: {restore.message}</span>
        </div>
      )}

      {pending && (
        <Modal
          onClose={() => setPending(null)}
          closeOnEscape
          panelClassName="w-full max-w-md rounded-xl border border-overlay/[0.08] bg-surface p-5 shadow-elevated"
        >
          <div role="dialog" aria-label="Restore from backup">
            <div className="flex items-start gap-3">
              <AlertTriangle size={20} className="mt-0.5 shrink-0 text-amber-500" />
              <div>
                <h3 className="text-base font-semibold text-content-primary">Replace everything with this backup?</h3>
                <p className="mt-1.5 text-sm text-content-muted">
                  Your current inventory, scans and settings will be replaced by{" "}
                  <span className="break-all font-medium text-content-primary">{pending.name}</span>. Back up first if
                  you might want them later.
                </p>
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button onClick={() => setPending(null)} className="btn-secondary">
                Cancel
              </button>
              <button
                onClick={() => void confirmRestore()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-red-600 px-3.5 py-2 text-sm font-medium text-white transition-colors hover:bg-red-500"
              >
                Replace and restore
              </button>
            </div>
          </div>
        </Modal>
      )}
    </Section>
  );
}

function DeveloperMode() {
  const { devMode, refresh } = useAppInfo();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const change = async (enabled: boolean) => {
    setSaving(true);
    setError(null);
    try {
      await setDevMode(enabled);
      await refresh();
    } catch (err) {
      setError(apiErrorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="rounded-lg border border-border bg-inset p-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h3 className="text-sm font-semibold text-content-primary">Developer mode</h3>
          <p className="mt-0.5 text-xs text-content-muted">
            Shows extra tools built for one seller's own workflow (restock alerts, shipping-insurance claims, listing
            credits). Most people can leave this off.
          </p>
        </div>
        <Toggle checked={devMode} onChange={(v) => void change(v)} disabled={saving} />
      </div>
      {error && <p className="mt-2 text-xs text-red-500">{error}</p>}
    </section>
  );
}

export default function AppTab() {
  const { info, legacy } = useAppInfo();

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-lg font-semibold text-content-primary">App</h2>
        <p className="mt-1 text-sm text-content-muted">Version, where your data lives, backups and app options.</p>
      </div>

      {info.restore_error && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-lg border border-red-500/25 bg-red-500/[0.06] p-3 text-sm"
        >
          <AlertTriangle size={16} className="mt-0.5 shrink-0 text-red-500" />
          <span className="text-content-primary">{info.restore_error}</span>
        </div>
      )}

      {legacy && (
        <p className="rounded-lg border border-border bg-inset p-3 text-sm text-content-muted">
          The server running Card Lister is an older version, so these options aren't available yet.
        </p>
      )}

      <Section title="About">
        <Row label="Version">{info.version}</Row>
        {!legacy && (
          <div className="mt-2">
            <p className="mb-1 text-xs text-content-muted">Data folder</p>
            <DataFolder path={info.data_dir} />
          </div>
        )}
      </Section>

      {!legacy && (
        <>
          <CardDatabase />
          <OcrStatus />
          <BackupRestore />
          <DeveloperMode />
        </>
      )}
    </div>
  );
}
