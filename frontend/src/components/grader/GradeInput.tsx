import { PhoneScan, type PhoneScanPhotos } from "@/components/grader/PhoneScan";
import Toggle from "@/components/ui/Toggle";
import { useIsMobile } from "@/hooks/useIsMobile";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { useObjectUrl } from "@/hooks/useObjectUrl";
import type { AnalyzePhotosInput } from "@/lib/api";
import { convertHeicToJpeg } from "@/lib/imageUtils";
import { AlertTriangle, ImagePlus, Link2, Loader2, X } from "lucide-react";
import { useRef, useState, type DragEvent, type FormEvent } from "react";

const SLAB_COMPANIES = ["PSA", "BGS", "CGC"] as const;
type SlabCompany = (typeof SLAB_COMPANIES)[number];

/**
 * Where an analysis starts: an eBay listing URL, or front/back photos (raw or
 * already slabbed). Photos go up at full resolution — the wear checks need
 * every pixel — and HEIC is converted to JPEG on pick so it can be previewed.
 * Phones and touch devices get the guided camera flow (PhoneScan); desktop
 * gets the two drop boxes.
 */
export function GradeInput({
  busy,
  error,
  onAnalyzeUrl,
  onAnalyzePhotos,
}: {
  busy: boolean;
  error: string | null;
  onAnalyzeUrl: (url: string) => void;
  onAnalyzePhotos: (input: AnalyzePhotosInput) => void;
}) {
  const [url, setUrl] = useState("");
  const [front, setFront] = useState<File | null>(null);
  const [back, setBack] = useState<File | null>(null);
  const [slabbed, setSlabbed] = useState(false);
  const [company, setCompany] = useState<SlabCompany>("PSA");
  const [slabGrade, setSlabGrade] = useState("");
  const isMobile = useIsMobile();
  const coarsePointer = useMediaQuery("(pointer: coarse)");
  const phoneFlow = isMobile || coarsePointer;

  const submitUrl = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = url.trim();
    if (trimmed) onAnalyzeUrl(trimmed);
  };

  const slabInput = {
    slabCompany: slabbed ? company : null,
    slabGrade: slabbed ? slabGrade.trim() || null : null,
  };

  const submitPhotos = () => {
    if (!front) return;
    onAnalyzePhotos({ front, back, ...slabInput });
  };

  const submitScan = (photos: PhoneScanPhotos) => onAnalyzePhotos({ ...photos, ...slabInput, camera: true });

  const slabFields = (
    <SlabFields
      slabbed={slabbed}
      onSlabbed={setSlabbed}
      company={company}
      onCompany={setCompany}
      grade={slabGrade}
      onGrade={setSlabGrade}
      disabled={busy}
    />
  );

  return (
    <div className="card-panel space-y-4 p-3 md:p-5">
      <form onSubmit={submitUrl} className="flex gap-2">
        <label className="relative min-w-0 flex-1">
          <span className="sr-only">eBay listing URL</span>
          <Link2 size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
          <input
            type="url"
            inputMode="url"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="Paste an eBay listing URL"
            autoComplete="off"
            spellCheck={false}
            // 16px keeps iOS from zooming the viewport on focus.
            className="input-field h-11 py-0 pl-9 text-base"
          />
        </label>
        <button type="submit" disabled={busy || !url.trim()} className="btn-primary h-11 flex-shrink-0">
          Analyze
        </button>
      </form>

      <div className="flex items-center gap-3 text-[11px] font-semibold uppercase tracking-wider text-content-faint">
        <span className="h-px flex-1 bg-overlay/[0.08]" />
        {phoneFlow ? "or scan the card" : "or upload photos"}
        <span className="h-px flex-1 bg-overlay/[0.08]" />
      </div>

      {phoneFlow ? (
        <PhoneScan busy={busy} error={error} slabFields={slabFields} onAnalyze={submitScan} />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2 md:gap-3">
            <PhotoDrop label="Front" required file={front} onFile={setFront} disabled={busy} />
            <PhotoDrop label="Back" file={back} onFile={setBack} disabled={busy} />
          </div>

          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            {slabFields}
            <button onClick={submitPhotos} disabled={busy || !front} className="btn-primary ml-auto h-10">
              Analyze photos
            </button>
          </div>

          {busy && (
            <div className="flex items-center gap-2 text-sm text-content-muted">
              <Loader2 size={16} className="animate-spin text-accent" />
              Analyzing — rectifying the card and measuring borders...
            </div>
          )}
          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-sm text-red-600 dark:text-red-300">
              <AlertTriangle size={16} className="mt-0.5 flex-shrink-0" />
              <span className="min-w-0 break-words">{error}</span>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** "Already slabbed" toggle, plus the grading company and grade once it's on. */
function SlabFields({
  slabbed,
  onSlabbed,
  company,
  onCompany,
  grade,
  onGrade,
  disabled,
}: {
  slabbed: boolean;
  onSlabbed: (slabbed: boolean) => void;
  company: SlabCompany;
  onCompany: (company: SlabCompany) => void;
  grade: string;
  onGrade: (grade: string) => void;
  disabled: boolean;
}) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
      <label className="flex items-center gap-2 text-sm text-content-secondary">
        <Toggle checked={slabbed} onChange={onSlabbed} disabled={disabled} />
        Already slabbed
      </label>
      {slabbed && (
        <div className="flex items-center gap-2">
          <label className="sr-only" htmlFor="grader-slab-company">
            Grading company
          </label>
          <select
            id="grader-slab-company"
            value={company}
            onChange={(e) => onCompany(SLAB_COMPANIES.find((c) => c === e.target.value) ?? "PSA")}
            className="select-field h-10 w-24 py-0 text-base md:text-sm"
          >
            {SLAB_COMPANIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
          <label className="sr-only" htmlFor="grader-slab-grade">
            Grade
          </label>
          <input
            id="grader-slab-grade"
            value={grade}
            onChange={(e) => onGrade(e.target.value)}
            placeholder="Grade"
            inputMode="decimal"
            className="input-field h-10 w-20 py-0 text-base md:text-sm"
          />
        </div>
      )}
    </div>
  );
}

/** One side's photo target: tap to pick, or drop a file; shows a preview once chosen. */
function PhotoDrop({
  label,
  required = false,
  file,
  onFile,
  disabled,
}: {
  label: string;
  required?: boolean;
  file: File | null;
  onFile: (file: File | null) => void;
  disabled: boolean;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [converting, setConverting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const preview = useObjectUrl(file);

  const accept = async (picked: File | undefined) => {
    if (!picked) return;
    setError(null);
    setConverting(true);
    try {
      onFile(await convertHeicToJpeg(picked));
    } catch {
      setError("Couldn't convert that HEIC photo");
    } finally {
      setConverting(false);
    }
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    if (!disabled) accept(e.dataTransfer.files[0]);
  };

  return (
    <div className="min-w-0">
      <div
        role="button"
        tabIndex={0}
        aria-label={`${label} photo${required ? "" : " (optional)"}`}
        onClick={() => !disabled && inputRef.current?.click()}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            if (!disabled) inputRef.current?.click();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`relative flex aspect-[5/7] max-h-72 w-full cursor-pointer items-center justify-center overflow-hidden rounded-xl border border-dashed transition-colors ${
          dragging ? "border-accent/60 bg-accent/[0.05]" : "border-border hover:border-accent/30"
        } ${disabled ? "pointer-events-none opacity-50" : ""}`}
      >
        <input
          ref={inputRef}
          type="file"
          accept="image/*,.heic,.heif"
          className="hidden"
          onChange={(e) => {
            accept(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
        {preview ? (
          <img src={preview} alt={`${label} preview`} className="h-full w-full object-contain" />
        ) : (
          <div className="flex flex-col items-center gap-1.5 px-2 text-center">
            {converting ? (
              <Loader2 size={22} className="animate-spin text-accent" />
            ) : (
              <ImagePlus size={22} className="text-content-muted" />
            )}
            <span className="text-sm font-medium text-content-primary">{label}</span>
            <span className="text-[11px] text-content-faint">{required ? "Required" : "Optional"} · HEIC ok</span>
          </div>
        )}
        <span className="absolute left-1.5 top-1.5 rounded bg-black/55 px-1.5 py-0.5 text-[10px] font-semibold text-white">
          {label}
        </span>
      </div>
      {file && (
        <button
          onClick={() => onFile(null)}
          className="mt-1 flex w-full items-center justify-center gap-1 text-[11px] text-content-muted hover:text-content-primary"
        >
          <X size={12} /> Remove
        </button>
      )}
      {error && <p className="mt-1 text-[11px] text-red-500">{error}</p>}
    </div>
  );
}
