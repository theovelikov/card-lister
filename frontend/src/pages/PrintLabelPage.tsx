import { LabelPrinterBadge, LabelPrintProgress } from "@/components/inventory/LabelPrinterStatus";
import { Toast } from "@/components/inventory/Toast";
import { useToast } from "@/hooks/useToast";
import { getLabelJobs } from "@/lib/api/inventory-local";
import { fileToBase64 } from "@/lib/fileBase64";
import { ensureLabelPrinter, printLabelJobs } from "@/lib/labelPrinter";
import { FileText, Image as ImageIcon, Loader2, Printer, Upload, X } from "lucide-react";
import { useCallback, useRef, useState } from "react";

// A 4x6 label rasterizes to ~124 KB of TSPL over Bluetooth. Anything much
// larger than a handful of pages is a document sent here by mistake, and
// catching it up front beats discovering it a minute into a batch.
const MAX_FILE_BYTES = 25 * 1024 * 1024;

/** PDFs print page by page; a PNG/JPEG prints as one label. */
const ACCEPTED = ["application/pdf", "image/png", "image/jpeg"];
const ACCEPTED_EXTENSIONS = [".pdf", ".png", ".jpg", ".jpeg"];

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export default function PrintLabelPage() {
  const { toast, showToast } = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [printing, setPrinting] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const acceptFile = useCallback(
    (candidate: File | undefined) => {
      if (!candidate) return;
      const name = candidate.name.toLowerCase();
      const accepted =
        ACCEPTED.includes(candidate.type) || ACCEPTED_EXTENSIONS.some((extension) => name.endsWith(extension));
      if (!accepted) {
        showToast("Only PDF, PNG or JPG files can be printed to the label printer.", "error");
        return;
      }
      if (candidate.size > MAX_FILE_BYTES) {
        showToast(`That file is ${formatSize(candidate.size)} — too large to print.`, "error");
        return;
      }
      setFile(candidate);
    },
    [showToast]
  );

  const handlePrint = useCallback(async () => {
    if (!file || printing) return;
    setPrinting(true);
    try {
      await ensureLabelPrinter();
      const jobs = await getLabelJobs(await fileToBase64(file));
      const outcome = await printLabelJobs(jobs);
      if (outcome.warning) showToast(outcome.warning, "error");
      else showToast(`Printed ${outcome.printed} label${outcome.printed === 1 ? "" : "s"}.`, "success");
      setFile(null);
      if (inputRef.current) inputRef.current.value = "";
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Printing failed.", "error");
    } finally {
      setPrinting(false);
    }
  }, [file, printing, showToast]);

  return (
    // The whole panel takes the drop: aiming for the dashed box is fussy, and a
    // near-miss would otherwise reach the global handler, which reads any
    // dropped image as scans and bounces to the upload page.
    <div
      data-owns-file-drop
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        acceptFile(e.dataTransfer.files?.[0]);
      }}
      className="mx-auto max-w-3xl px-3 py-4 md:px-6 md:py-8"
    >
      <div className="mb-6 flex flex-wrap items-center gap-4">
        <div className="flex items-center gap-2.5">
          <Printer size={22} className="text-accent" />
          <h1 className="text-2xl font-bold text-content-primary">Print Label</h1>
        </div>
        <p className="text-sm text-content-tertiary">
          Send any PDF or image straight to the label printer — no order attached.
        </p>
        <div className="ml-auto">
          <LabelPrinterBadge />
        </div>
      </div>

      <div
        onClick={() => inputRef.current?.click()}
        className={`flex cursor-pointer flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed px-6 py-12 transition-colors ${
          dragging
            ? "border-accent bg-accent/5"
            : "border-overlay/[0.12] hover:border-overlay/25 hover:bg-overlay/[0.02]"
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          accept={[...ACCEPTED, ...ACCEPTED_EXTENSIONS].join(",")}
          className="hidden"
          onChange={(e) => acceptFile(e.target.files?.[0] ?? undefined)}
        />
        <Upload size={28} className="text-content-tertiary" />
        <div className="text-center">
          <div className="text-sm font-medium text-content-primary">
            Drop a PDF or image here, or click to choose one
          </div>
          <div className="mt-1 text-xs text-content-tertiary">PDF, PNG or JPG</div>
        </div>
      </div>

      {file && (
        <div className="mt-4 flex items-center gap-3 rounded-lg bg-overlay/[0.04] px-3 py-2.5">
          {file.type.startsWith("image/") ? (
            <ImageIcon size={16} className="flex-shrink-0 text-content-tertiary" />
          ) : (
            <FileText size={16} className="flex-shrink-0 text-content-tertiary" />
          )}
          <span className="truncate text-sm text-content-primary">{file.name}</span>
          <span className="flex-shrink-0 text-xs text-content-tertiary">{formatSize(file.size)}</span>
          <button
            onClick={() => {
              setFile(null);
              if (inputRef.current) inputRef.current.value = "";
            }}
            disabled={printing}
            title="Remove"
            className="ml-auto flex-shrink-0 rounded p-1 text-content-tertiary transition-colors hover:bg-overlay/[0.08] hover:text-content-primary disabled:opacity-40"
          >
            <X size={14} />
          </button>
        </div>
      )}

      <div className="mt-4">
        <LabelPrintProgress />
      </div>

      <button
        onClick={handlePrint}
        disabled={!file || printing}
        className="mt-4 flex w-full items-center justify-center gap-2 rounded-lg bg-accent px-4 py-2.5 text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:opacity-40"
      >
        {printing ? <Loader2 size={15} className="animate-spin" /> : <Printer size={15} />}
        {printing ? "Printing…" : "Print"}
      </button>

      <Toast toast={toast} />
    </div>
  );
}
