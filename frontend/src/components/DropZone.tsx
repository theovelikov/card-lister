import type { UploadMode } from "@/types";
import { AlertTriangle, ImagePlus, Upload } from "lucide-react";
import { useCallback, useRef, useState, type DragEvent } from "react";

const MAX_FILES = 500;
const SCAN_IMAGE_NAME = /\.(jpe?g|png|webp|tiff?|bmp|heic|heif)$/i;

interface DropZoneProps {
  onFiles: (files: File[]) => void;
  disabled?: boolean;
  mode?: UploadMode;
}

export default function DropZone({ onFiles, disabled, mode = "front-only" }: DropZoneProps) {
  const [isDragging, setIsDragging] = useState(false);
  const [oddWarning, setOddWarning] = useState(false);
  const [limitWarning, setLimitWarning] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  // dragenter/dragleave fire for every child element crossed, so a plain
  // boolean flickers mid-drag; track enter/leave depth instead.
  const dragDepthRef = useRef(0);

  const handleDrag = useCallback((e: DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
  }, []);

  const handleDragIn = useCallback((e: DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dragDepthRef.current++;
    if (e.dataTransfer.types?.includes("Files") || e.dataTransfer.items?.length > 0) {
      setIsDragging(true);
    }
  }, []);

  const handleDragOut = useCallback((e: DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) {
      setIsDragging(false);
    }
  }, []);

  const processFiles = useCallback(
    (files: File[]) => {
      let imageFiles = files.filter((f) => SCAN_IMAGE_NAME.test(f.name));
      if (imageFiles.length === 0) return;

      if (imageFiles.length > MAX_FILES) {
        imageFiles = imageFiles.slice(0, MAX_FILES);
        setLimitWarning(true);
      } else {
        setLimitWarning(false);
      }

      if (mode === "front-back" && imageFiles.length % 2 !== 0) {
        setOddWarning(true);
      } else {
        setOddWarning(false);
      }

      onFiles(imageFiles);
    },
    [onFiles, mode]
  );

  const handleDrop = useCallback(
    (e: DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      dragDepthRef.current = 0;
      setIsDragging(false);
      if (disabled) return;

      const files = Array.from(e.dataTransfer.files);
      processFiles(files);
    },
    [processFiles, disabled]
  );

  const handleClick = () => {
    if (!disabled) inputRef.current?.click();
  };

  const handleFileInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    if (files.length > 0) processFiles(files);
    e.target.value = "";
  };

  const isFrontBack = mode === "front-back";

  return (
    <div>
      <div
        className={`relative cursor-pointer rounded-xl border border-dashed p-10 text-center transition-all duration-200 ${
          isDragging
            ? "shadow-accent/8 scale-[1.005] border-accent/50 bg-accent/[0.03] shadow-lg"
            : "border-border hover:border-accent/25 hover:bg-elevated/20"
        } ${disabled ? "pointer-events-none opacity-50" : ""}`}
        onDragEnter={handleDragIn}
        onDragLeave={handleDragOut}
        onDragOver={handleDrag}
        onDrop={handleDrop}
        onClick={handleClick}
      >
        <input
          ref={inputRef}
          type="file"
          accept=".jpg,.jpeg,.png,.webp,.tif,.tiff,.bmp,.heic,.heif"
          multiple
          className="hidden"
          onChange={handleFileInput}
        />

        <div className="flex flex-col items-center gap-4">
          <div
            className={`flex h-14 w-14 items-center justify-center rounded-xl border transition-colors ${
              isDragging ? "border-accent/30 bg-accent/10" : "border-border bg-elevated/80"
            }`}
          >
            {isDragging ? (
              <ImagePlus size={24} className="text-accent" />
            ) : (
              <Upload size={24} className="text-content-muted" />
            )}
          </div>

          <div>
            <p className="text-base font-medium text-content-primary">
              {isDragging ? "Drop your card scans here" : "Drag & drop card scans here"}
            </p>
            <p className="mt-1 text-sm text-content-muted">
              or click to browse. Supports JPEG, PNG, TIFF, BMP, and HEIC.
            </p>
          </div>

          {isFrontBack ? (
            <div className="rounded-lg border border-border/60 bg-elevated/40 px-4 py-2">
              <p className="text-xs text-content-tertiary">
                Select files in <span className="font-semibold text-accent">alternating order</span>: Front 1, Back 1,
                Front 2, Back 2, ...
              </p>
              <p className="mt-1 text-xs text-content-faint">
                Files are paired sequentially — every two images form one card (max {MAX_FILES} files)
              </p>
            </div>
          ) : (
            <p className="text-xs text-content-muted">Upload up to {MAX_FILES} scanned card images at once</p>
          )}
        </div>
      </div>

      {limitWarning && (
        <div className="mt-3 flex items-center gap-2 rounded-lg border border-yellow-300 bg-yellow-50 px-4 py-2.5 text-sm text-yellow-700 dark:border-yellow-800 dark:bg-yellow-950/30 dark:text-yellow-400">
          <AlertTriangle size={16} className="flex-shrink-0" />
          <span>Only the first {MAX_FILES} files were kept. Remove some cards before uploading more.</span>
        </div>
      )}

      {oddWarning && isFrontBack && (
        <div className="mt-3 flex items-center gap-2 rounded-lg border border-yellow-300 bg-yellow-50 px-4 py-2.5 text-sm text-yellow-700 dark:border-yellow-800 dark:bg-yellow-950/30 dark:text-yellow-400">
          <AlertTriangle size={16} className="flex-shrink-0" />
          <span>Odd number of files uploaded. The last file was dropped since it doesn't have a matching pair.</span>
        </div>
      )}
    </div>
  );
}
