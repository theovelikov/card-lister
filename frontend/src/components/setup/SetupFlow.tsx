import { CardDbProgress } from "@/components/app/CardDbProgress";
import { EbayKeysForm } from "@/components/app/EbayKeysForm";
import { EbaySignIn, OwnKeysDisclosure } from "@/components/app/EbaySignIn";
import { TesseractHelp } from "@/components/app/TesseractHelp";
import { SidebarLogo } from "@/components/SidebarLogo";
import { useAppInfo } from "@/hooks/useAppInfo";
import { useCardDbInstall } from "@/hooks/useCardDbInstall";
import { getAppInfo } from "@/lib/api/app";
import type { AppInfo } from "@/types";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  Database,
  Download,
  FolderOpen,
  Loader2,
  RefreshCw,
  ScanText,
  ShieldCheck,
  Store,
  X,
} from "lucide-react";
import { useState, type ReactNode } from "react";

type StepKey = "welcome" | "cards" | "ocr" | "ebay";

const STEPS: { key: StepKey; label: string }[] = [
  { key: "welcome", label: "Welcome" },
  { key: "cards", label: "Card database" },
  { key: "ocr", label: "Text reading" },
  { key: "ebay", label: "eBay" },
];

interface SetupFlowProps {
  onDismiss: () => void;
  onFinish: () => void;
}

export function SetupFlow({ onDismiss, onFinish }: SetupFlowProps) {
  const { info } = useAppInfo();
  const [step, setStep] = useState<StepKey>("welcome");
  const index = STEPS.findIndex((s) => s.key === step);
  const goTo = (offset: number) => setStep(STEPS[index + offset].key);

  return (
    <div className="fixed inset-0 z-50 overflow-y-auto bg-page">
      <div className="mx-auto flex min-h-full max-w-2xl flex-col px-4 py-6 md:py-10">
        <header className="mb-6 flex items-center gap-3">
          <SidebarLogo />
          <div className="flex-1">
            <p className="text-sm font-semibold text-content-primary">Card Lister setup</p>
            <p className="text-xs text-content-muted">
              Step {index + 1} of {STEPS.length} · {STEPS[index].label}
            </p>
          </div>
          <button onClick={onDismiss} className="btn-ghost text-xs">
            <X size={14} />
            Skip setup for now
          </button>
        </header>

        <div className="mb-6 flex gap-1.5" aria-hidden>
          {STEPS.map((s, i) => (
            <div
              key={s.key}
              className={`h-1.5 flex-1 rounded-full ${i <= index ? "bg-accent" : "bg-overlay/[0.08]"}`}
            />
          ))}
        </div>

        <div className="card-panel flex-1 md:flex-none md:p-8">
          {step === "welcome" && <WelcomeStep dataDir={info.data_dir} onNext={() => goTo(1)} />}
          {step === "cards" && (
            <CardDbStep installed={info.card_db.installed} onBack={() => goTo(-1)} onNext={() => goTo(1)} />
          )}
          {step === "ocr" && <OcrStep initial={info.tesseract} onBack={() => goTo(-1)} onNext={() => goTo(1)} />}
          {step === "ebay" && <EbayStep onBack={() => goTo(-1)} onFinish={onFinish} />}
        </div>
      </div>
    </div>
  );
}

function StepHeading({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) {
  return (
    <div className="mb-5">
      <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl bg-accent/15 text-accent">{icon}</div>
      <h1 className="text-xl font-bold text-content-primary">{title}</h1>
      <div className="mt-1.5 text-sm leading-relaxed text-content-muted">{children}</div>
    </div>
  );
}

function StepFooter({ onBack, children }: { onBack?: () => void; children: ReactNode }) {
  return (
    <div className="mt-6 flex flex-wrap items-center justify-between gap-3 border-t border-overlay/[0.06] pt-5">
      {onBack ? (
        <button onClick={onBack} className="btn-ghost">
          <ArrowLeft size={14} />
          Back
        </button>
      ) : (
        <span />
      )}
      <div className="flex flex-wrap items-center gap-2">{children}</div>
    </div>
  );
}

function WelcomeStep({ dataDir, onNext }: { dataDir: string; onNext: () => void }) {
  return (
    <>
      <StepHeading icon={<Store size={22} />} title="Welcome to Card Lister">
        Card Lister recognizes your scanned Pokémon and Magic: The Gathering cards, looks up what they're worth, and
        helps you list them on eBay or export a TCGplayer spreadsheet. Setup takes a couple of minutes.
      </StepHeading>
      <div className="space-y-3">
        <div className="flex items-start gap-3 rounded-lg border border-green-500/20 bg-green-500/[0.06] p-3.5">
          <ShieldCheck size={18} className="mt-0.5 shrink-0 text-green-500" />
          <div>
            <p className="text-sm font-medium text-content-primary">Everything stays on your computer</p>
            <p className="mt-0.5 text-xs text-content-muted">
              Your scans, inventory and keys are saved locally. Nothing is uploaded unless you publish to a marketplace.
            </p>
          </div>
        </div>
        {dataDir && (
          <div className="flex items-start gap-3 rounded-lg border border-border bg-inset p-3.5">
            <FolderOpen size={18} className="mt-0.5 shrink-0 text-content-muted" />
            <div className="min-w-0">
              <p className="text-sm font-medium text-content-primary">Where your data is stored</p>
              <p className="mt-1 break-all font-mono text-xs text-content-secondary">{dataDir}</p>
            </div>
          </div>
        )}
      </div>
      <StepFooter>
        <button onClick={onNext} className="btn-primary">
          Get started
          <ArrowRight size={14} />
        </button>
      </StepFooter>
    </>
  );
}

function CardDbStep({ installed, onBack, onNext }: { installed: boolean; onBack: () => void; onNext: () => void }) {
  const { status, error, busy, start } = useCardDbInstall();
  const done = installed || status?.state === "done";
  const started = status !== null && status.state !== "idle";

  return (
    <>
      <StepHeading icon={<Database size={22} />} title="Download the card database">
        To recognize a scan, Card Lister compares it against every printed card. That list is downloaded once and kept
        on your computer.
      </StepHeading>

      {done && (
        <div className="flex items-center gap-2.5 rounded-lg border border-green-500/20 bg-green-500/[0.06] p-3.5 text-sm text-content-primary">
          <CheckCircle2 size={18} className="text-green-500" />
          Card database installed.
        </div>
      )}

      {!done && started && status && <CardDbProgress status={status} />}

      {!done && error && (
        <div className="mt-3 flex items-start gap-2.5 rounded-lg border border-red-500/25 bg-red-500/[0.06] p-3.5">
          <AlertTriangle size={16} className="mt-0.5 shrink-0 text-red-500" />
          <div className="min-w-0 text-sm">
            <p className="font-medium text-content-primary">The download didn't finish</p>
            <p className="mt-0.5 break-words text-xs text-content-muted">{error}</p>
          </div>
        </div>
      )}

      <StepFooter onBack={onBack}>
        {!done && !busy && (
          <button onClick={() => void start()} className="btn-primary">
            {error ? <RefreshCw size={14} /> : <Download size={14} />}
            {error ? "Try again" : "Download card database"}
          </button>
        )}
        {busy && (
          <button disabled className="btn-primary">
            <Loader2 size={14} className="animate-spin" />
            Working…
          </button>
        )}
        {done && (
          <button onClick={onNext} className="btn-primary">
            Next
            <ArrowRight size={14} />
          </button>
        )}
      </StepFooter>
    </>
  );
}

function OcrStep({
  initial,
  onBack,
  onNext,
}: {
  initial: AppInfo["tesseract"];
  onBack: () => void;
  onNext: () => void;
}) {
  const [tesseract, setTesseract] = useState(initial);
  const [checking, setChecking] = useState(false);

  const recheck = async () => {
    setChecking(true);
    try {
      const latest = await getAppInfo();
      setTesseract(latest.tesseract);
    } catch {
      setTesseract(initial);
    } finally {
      setChecking(false);
    }
  };

  return (
    <>
      <StepHeading icon={<ScanText size={22} />} title="Text reading (OCR)">
        Card Lister reads the set number printed on each card with a free tool called Tesseract. It tells apart cards
        that share the same artwork.
      </StepHeading>

      {tesseract.available ? (
        <div className="flex items-center gap-2.5 rounded-lg border border-green-500/20 bg-green-500/[0.06] p-3.5 text-sm text-content-primary">
          <CheckCircle2 size={18} className="text-green-500" />
          <span>Tesseract is ready{tesseract.version ? ` (version ${tesseract.version})` : ""}.</span>
        </div>
      ) : (
        <div className="space-y-3">
          <div className="flex items-start gap-2.5 rounded-lg border border-amber-500/25 bg-amber-500/[0.06] p-3.5 text-sm">
            <AlertTriangle size={16} className="mt-0.5 shrink-0 text-amber-500" />
            <span className="text-content-primary">
              Tesseract isn't installed yet. Cards will still be matched by their picture, but similar reprints may be
              mixed up. Install it, then press Re-check.
            </span>
          </div>
          <TesseractHelp />
        </div>
      )}

      <StepFooter onBack={onBack}>
        {!tesseract.available && (
          <button onClick={() => void recheck()} disabled={checking} className="btn-secondary">
            {checking ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
            Re-check
          </button>
        )}
        <button onClick={onNext} className="btn-primary">
          {tesseract.available ? "Next" : "Continue without it"}
          <ArrowRight size={14} />
        </button>
      </StepFooter>
    </>
  );
}

function EbayStep({ onBack, onFinish }: { onBack: () => void; onFinish: () => void }) {
  const { info, refresh } = useAppInfo();
  const [saved, setSaved] = useState(false);
  const broker = info.ebay.mode === "broker";
  return (
    <>
      {broker ? (
        <>
          <StepHeading icon={<Store size={22} />} title="Connect eBay (optional)">
            Sign in with your eBay seller account to publish listings straight to eBay. You don't need it to get
            started: you can always export a CSV and upload it yourself.
          </StepHeading>
          <div className="space-y-5">
            <EbaySignIn onConnected={() => setSaved(true)} />
            <OwnKeysDisclosure
              onSaved={() => {
                setSaved(true);
                void refresh();
              }}
            />
          </div>
        </>
      ) : (
        <>
          <StepHeading icon={<Store size={22} />} title="Connect eBay (optional)">
            To publish listings straight to eBay, Card Lister needs your own eBay developer keys. You don't need them to
            get started: you can always export a CSV and upload it yourself.
          </StepHeading>
          <EbayKeysForm onSaved={() => setSaved(true)} />
        </>
      )}
      <StepFooter onBack={onBack}>
        {saved ? (
          <button onClick={onFinish} className="btn-primary">
            <Check size={14} />
            Finish
          </button>
        ) : (
          <button onClick={onFinish} className="btn-secondary">
            Skip — I'll export CSV
          </button>
        )}
      </StepFooter>
    </>
  );
}
