import { useAppDispatch } from "@/hooks/useAppState";
import { useNavigationGuard } from "@/hooks/useNavigationGuard";
import { Upload as UploadIcon } from "lucide-react";
import { useEffect, useRef } from "react";
import { useLocation } from "react-router-dom";

export function GlobalDropOverlay() {
  const overlayRef = useRef<HTMLDivElement>(null);
  const dragCounterRef = useRef(0);
  const isDraggingRef = useRef(false);
  const isFileDragRef = useRef(false);
  const staleTimerRef = useRef<number | null>(null);
  const { requestNavigation } = useNavigationGuard();
  const location = useLocation();
  const { setPendingDropFiles } = useAppDispatch();

  useEffect(() => {
    // Show/hide by mutating the always-mounted node directly instead of going
    // through setState — a React render commit between dragenter and paint is
    // exactly the latency the user sees when the drag ghost is over the window
    // but the overlay hasn't appeared yet.
    const setVisible = (visible: boolean) => {
      isDraggingRef.current = visible;
      const el = overlayRef.current;
      if (!el) return;
      el.style.visibility = visible ? "visible" : "hidden";
      el.setAttribute("aria-hidden", String(!visible));
    };

    const handleDragEnter = (e: DragEvent) => {
      e.preventDefault();
      if (location.pathname !== "/") return;
      if (!isFileDragRef.current) {
        const dt = e.dataTransfer;
        isFileDragRef.current = !!dt?.types?.includes("Files") || !!(dt?.items && dt.items.length > 0);
      }
      touchStaleTimer();
      dragCounterRef.current++;
      if (isFileDragRef.current && !isDraggingRef.current) {
        setVisible(true);
      }
    };
    const handleDragOver = (e: DragEvent) => {
      e.preventDefault();
      if (location.pathname !== "/") return;
      touchStaleTimer();
      if (!isDraggingRef.current && dragCounterRef.current > 0) {
        const dt = e.dataTransfer;
        if (dt?.types?.includes("Files") || (dt?.items && dt.items.length > 0)) {
          isFileDragRef.current = true;
          setVisible(true);
        }
      }
    };
    const handleDragLeave = (e: DragEvent) => {
      e.preventDefault();
      dragCounterRef.current--;
      if (dragCounterRef.current <= 0) {
        dragCounterRef.current = 0;
        isFileDragRef.current = false;
        if (isDraggingRef.current) setVisible(false);
      }
    };
    const resetDragState = () => {
      dragCounterRef.current = 0;
      isFileDragRef.current = false;
      setVisible(false);
      if (staleTimerRef.current !== null) {
        window.clearTimeout(staleTimerRef.current);
        staleTimerRef.current = null;
      }
    };
    // dragover fires continuously (~every few hundred ms) while a drag is in
    // progress. A cancelled OS drag (Esc, drop on another app, dragging a huge
    // selection out of the window) can skip dragleave/dragend entirely and
    // desync the enter/leave counter — so treat dragover going quiet as the
    // drag having ended.
    const touchStaleTimer = () => {
      if (staleTimerRef.current !== null) window.clearTimeout(staleTimerRef.current);
      staleTimerRef.current = window.setTimeout(resetDragState, 1000);
    };
    const handleDrop = (e: DragEvent) => {
      resetDragState();
      // A page with its own file drop zone (Print Label) owns what lands on it;
      // stealing the image and bouncing to the scan upload is not what the drop
      // meant there.
      if (e.target instanceof Element && e.target.closest("[data-owns-file-drop]")) return;
      const files = Array.from(e.dataTransfer?.files ?? []).filter(
        (f) => f.type.startsWith("image/") || /\.(heic|heif)$/i.test(f.name)
      );
      if (files.length === 0) return;
      e.preventDefault();
      setPendingDropFiles(files);
      if (location.pathname !== "/") {
        requestNavigation("/");
      }
    };

    window.addEventListener("dragenter", handleDragEnter);
    window.addEventListener("dragover", handleDragOver);
    window.addEventListener("dragleave", handleDragLeave);
    window.addEventListener("drop", handleDrop);
    // A drag cancelled with Esc (or dropped on another app) fires no dragleave,
    // which would leave the overlay stuck open.
    window.addEventListener("dragend", resetDragState);
    return () => {
      window.removeEventListener("dragenter", handleDragEnter);
      window.removeEventListener("dragover", handleDragOver);
      window.removeEventListener("dragleave", handleDragLeave);
      window.removeEventListener("drop", handleDrop);
      window.removeEventListener("dragend", resetDragState);
      if (staleTimerRef.current !== null) {
        window.clearTimeout(staleTimerRef.current);
        staleTimerRef.current = null;
      }
    };
  }, [requestNavigation, location.pathname, setPendingDropFiles]);

  // Always mounted, hidden with visibility (no transition, no backdrop-blur):
  // showing it is a same-frame style flip with no layout, paint of new DOM, or
  // React commit on the critical path. Mounting it lazily on first dragenter
  // made the overlay visibly late over a page full of card images.
  return (
    <div
      ref={overlayRef}
      aria-hidden="true"
      style={{ visibility: "hidden" }}
      className="pointer-events-none fixed inset-0 z-[100] flex items-center justify-center bg-black/70"
    >
      <div className="flex flex-col items-center gap-4">
        <div className="flex h-20 w-20 items-center justify-center rounded-2xl bg-gradient-to-br from-accent/25 to-accent-secondary/25">
          <UploadIcon size={36} className="text-accent" />
        </div>
        <div className="text-center">
          <p className="text-xl font-semibold text-white">Drop files here</p>
          <p className="mt-1 text-sm text-white/60">Release to add images to your upload</p>
        </div>
      </div>
    </div>
  );
}
