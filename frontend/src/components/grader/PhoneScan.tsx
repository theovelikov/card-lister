import { useObjectUrl } from "@/hooks/useObjectUrl";
import { pct } from "@/lib/grader/format";
import { convertHeicToJpeg } from "@/lib/imageUtils";
import type { Side } from "@/types/grader";
import { AlertTriangle, Camera, Check, ImagePlus, Images, Loader2, RotateCcw } from "lucide-react";
import { useRef, useState, type ReactNode } from "react";

type Step = Side | "grade";
type Source = "camera" | "library";

export interface PhoneScanPhotos {
  front: File;
  back: File | null;
  onUploadProgress: (fraction: number) => void;
}

const TIPS = [
  "Flat on a dark, plain, matte surface",
  "Out of the sleeve",
  "Straight down; card fills most of the frame, all 4 corners in view",
  "No glare: keep lamps off to the side",
];

const SIDES: readonly Side[] = ["front", "back"];
const SIDE_LABEL: Record<Side, string> = { front: "Front", back: "Back" };

function currentStep(front: File | null, back: File | null, skipBack: boolean): Step {
  if (!front) return "front";
  if (!back && !skipBack) return "back";
  return "grade";
}

/** Photo-quality rejections from the server start with the side to reshoot ("Back photo: ..."). */
function rejectedSide(error: string): Side | null {
  if (error.startsWith("Front photo:")) return "front";
  if (error.startsWith("Back photo:")) return "back";
  return null;
}

/**
 * The phone's grade flow, rendered by GradeInput on phones and touch devices:
 * shoot the front, then the back (or skip it), then grade. Shots come from the
 * native camera (`capture="environment"`) as full-resolution stills — the wear
 * checks need every pixel, and unlike a getUserMedia viewfinder it works
 * without HTTPS. A photo the server rejects (card not found, blurry, glare)
 * comes back as `error` and gets a one-tap retake of that side.
 */
export function PhoneScan({
  busy,
  error,
  slabFields,
  onAnalyze,
}: {
  busy: boolean;
  error: string | null;
  /** The slab toggle + company/grade controls, owned by GradeInput. */
  slabFields: ReactNode;
  onAnalyze: (photos: PhoneScanPhotos) => void;
}) {
  const [photos, setPhotos] = useState<Record<Side, File | null>>({ front: null, back: null });
  const [skipBack, setSkipBack] = useState(false);
  const [converting, setConverting] = useState<Side | null>(null);
  const [pickError, setPickError] = useState<string | null>(null);
  const [upload, setUpload] = useState<number | null>(null);
  // A server error is about the photos that were sent: once one is replaced,
  // that error is hidden (a different, later error still shows).
  const [dismissedError, setDismissedError] = useState<string | null>(null);
  const cameraRef = useRef<HTMLInputElement>(null);
  const libraryRef = useRef<HTMLInputElement>(null);
  const pendingSide = useRef<Side>("front");

  const step = currentStep(photos.front, photos.back, skipBack);
  const shownError = error === dismissedError ? null : error;
  const retakeSide = shownError ? rejectedSide(shownError) : null;

  const open = (side: Side, source: Source) => {
    pendingSide.current = side;
    const input = source === "camera" ? cameraRef.current : libraryRef.current;
    input?.click();
  };

  const onPicked = async (file: File | undefined) => {
    if (!file) return;
    const side = pendingSide.current;
    setPickError(null);
    setDismissedError(error);
    setConverting(side);
    try {
      const jpeg = await convertHeicToJpeg(file);
      setPhotos((prev) => ({ ...prev, [side]: jpeg }));
      if (side === "back") setSkipBack(false);
    } catch {
      setPickError("Couldn't convert that HEIC photo");
    } finally {
      setConverting(null);
    }
  };

  const submit = () => {
    if (!photos.front) return;
    setDismissedError(null);
    setUpload(0);
    onAnalyze({ front: photos.front, back: photos.back, onUploadProgress: setUpload });
  };

  const fileInput = (source: Source) => (
    <input
      ref={source === "camera" ? cameraRef : libraryRef}
      type="file"
      accept="image/*,.heic,.heif"
      capture={source === "camera" ? "environment" : undefined}
      className="hidden"
      onChange={(e) => {
        onPicked(e.target.files?.[0]);
        e.target.value = "";
      }}
    />
  );

  return (
    <div className="space-y-3">
      {fileInput("camera")}
      {fileInput("library")}
      <StepBar step={step} />

      <div className="grid grid-cols-2 gap-2">
        {SIDES.map((side) => (
          <ShotTile
            key={side}
            side={side}
            file={photos[side]}
            active={step === side}
            skipped={side === "back" && skipBack}
            converting={converting === side}
            disabled={busy}
            onRetake={() => open(side, "camera")}
          />
        ))}
      </div>

      {step !== "grade" && (
        <div className="space-y-2">
          <button
            onClick={() => open(step, "camera")}
            disabled={busy || converting !== null}
            className="btn-primary h-12 w-full text-base"
          >
            <Camera size={18} /> Scan {step}
          </button>
          <div className="flex items-center justify-between text-xs">
            <button
              onClick={() => open(step, "library")}
              disabled={busy}
              className="flex items-center gap-1 py-1 text-content-muted hover:text-content-primary"
            >
              <Images size={13} /> Choose from library
            </button>
            {step === "back" && (
              <button
                onClick={() => setSkipBack(true)}
                disabled={busy}
                className="py-1 text-content-muted hover:text-content-primary"
              >
                Skip back
              </button>
            )}
          </div>
          <ul className="space-y-0.5 text-xs text-content-muted">
            {TIPS.map((tip) => (
              <li key={tip} className="flex gap-1.5">
                <span className="text-content-faint">·</span>
                {tip}
              </li>
            ))}
          </ul>
        </div>
      )}

      {slabFields}

      {step === "grade" && (
        <button onClick={submit} disabled={busy || converting !== null} className="btn-primary h-12 w-full text-base">
          Grade card
        </button>
      )}

      {busy && <AnalyzeProgress upload={upload} />}
      {pickError && <p className="text-xs text-red-500">{pickError}</p>}
      {shownError && (
        <div className="space-y-2 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-sm text-red-600 dark:text-red-300">
          <div className="flex items-start gap-2">
            <AlertTriangle size={16} className="mt-0.5 flex-shrink-0" />
            <span className="min-w-0 break-words">{shownError}</span>
          </div>
          {retakeSide && (
            <button onClick={() => open(retakeSide, "camera")} disabled={busy} className="btn-secondary h-10 w-full">
              <RotateCcw size={14} /> Retake {retakeSide}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** Front · Back · Grade, with the current step highlighted and finished ones ticked. */
function StepBar({ step }: { step: Step }) {
  const steps: { key: Step; label: string }[] = [
    { key: "front", label: "Front" },
    { key: "back", label: "Back" },
    { key: "grade", label: "Grade" },
  ];
  const currentIndex = steps.findIndex((s) => s.key === step);
  return (
    <ol className="flex items-center gap-2 text-xs font-medium">
      {steps.map((s, i) => {
        const done = i < currentIndex;
        const current = i === currentIndex;
        let tone = "text-content-faint";
        if (current) tone = "text-accent";
        else if (done) tone = "text-content-secondary";
        return (
          <li key={s.key} className={`flex items-center gap-1.5 ${tone}`}>
            {i > 0 && <span className="h-px w-4 bg-overlay/[0.12]" />}
            <span
              className={`flex h-5 w-5 items-center justify-center rounded-full border text-[10px] ${
                current ? "border-accent" : "border-border"
              }`}
            >
              {done ? <Check size={11} /> : i + 1}
            </span>
            {s.label}
          </li>
        );
      })}
    </ol>
  );
}

/** One side's slot: the captured shot with Retake, a placeholder, or "Skipped". */
function ShotTile({
  side,
  file,
  active,
  skipped,
  converting,
  disabled,
  onRetake,
}: {
  side: Side;
  file: File | null;
  active: boolean;
  skipped: boolean;
  converting: boolean;
  disabled: boolean;
  onRetake: () => void;
}) {
  const preview = useObjectUrl(file);
  const label = SIDE_LABEL[side];
  let body: ReactNode = <ImagePlus size={20} className="text-content-faint" />;
  if (converting) body = <Loader2 size={20} className="animate-spin text-accent" />;
  else if (preview) body = <img src={preview} alt={`${label} shot`} className="h-full w-full object-contain" />;
  else if (skipped) body = <span className="text-xs text-content-faint">Skipped</span>;

  return (
    <div className="min-w-0">
      <div
        className={`relative flex aspect-[5/7] w-full items-center justify-center overflow-hidden rounded-xl border ${
          active ? "border-accent/60 bg-accent/[0.04]" : "border-dashed border-border"
        }`}
      >
        {body}
        <span className="absolute left-1.5 top-1.5 rounded bg-black/55 px-1.5 py-0.5 text-[10px] font-semibold text-white">
          {label}
        </span>
      </div>
      {(file || skipped) && (
        <button
          onClick={onRetake}
          disabled={disabled || converting}
          className="mt-1 flex h-8 w-full items-center justify-center gap-1 text-xs text-content-muted hover:text-content-primary"
        >
          {file ? <RotateCcw size={12} /> : <Camera size={12} />}
          {file ? "Retake" : "Shoot back"}
        </button>
      )}
    </div>
  );
}

/** Upload bar while the photos go up, then a spinner while the server grades. */
function AnalyzeProgress({ upload }: { upload: number | null }) {
  if (upload !== null && upload < 1) {
    return (
      <div className="space-y-1">
        <div className="flex justify-between text-xs text-content-muted">
          <span>Uploading photos...</span>
          <span className="tabular-nums">{pct(upload)}</span>
        </div>
        <div className="h-1.5 overflow-hidden rounded-full bg-overlay/[0.08]">
          <div className="h-full rounded-full bg-accent transition-[width]" style={{ width: pct(upload) }} />
        </div>
      </div>
    );
  }
  return (
    <div className="flex items-center gap-2 text-sm text-content-muted">
      <Loader2 size={16} className="animate-spin text-accent" />
      Analyzing: finding the card, checking focus, measuring borders...
    </div>
  );
}
