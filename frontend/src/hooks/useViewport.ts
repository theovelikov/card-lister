import { centerOn, clampView, fitView, zoomAt, type Point, type Stage, type View } from "@/lib/grader/viewport";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export type ViewUpdate = View | ((current: View) => View);

/**
 * Zoom/pan state for an image shown in a frame of the same aspect ratio.
 * Attach `frameRef` to the frame: its width is measured so `stage` can map
 * screen px to image px. Every update is clamped to the zoom range and the
 * image bounds.
 */
export function useViewport(imageWidth: number, imageHeight: number) {
  const frameRef = useRef<HTMLDivElement>(null);
  const [frameWidth, setFrameWidth] = useState(0);
  const stage = useMemo<Stage>(() => ({ imageWidth, imageHeight, frameWidth }), [imageWidth, imageHeight, frameWidth]);
  const [view, setRawView] = useState<View>(() => fitView(stage));

  useEffect(() => {
    const el = frameRef.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setFrameWidth(entry.contentRect.width));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const setView = useCallback(
    (next: ViewUpdate) => setRawView((current) => clampView(typeof next === "function" ? next(current) : next, stage)),
    [stage]
  );

  /** Multiply the zoom, keeping the image under `anchor` (frame px; default the centre) in place. */
  const zoomBy = useCallback(
    (factor: number, anchor?: Point) =>
      setView((current) =>
        anchor ? zoomAt(current, stage, current.zoom * factor, anchor) : { ...current, zoom: current.zoom * factor }
      ),
    [setView, stage]
  );

  const fit = useCallback(() => setView(fitView(stage)), [setView, stage]);

  /** Zoom to `zoom` with image point `target` centred. */
  const focus = useCallback((target: Point, zoom: number) => setView(centerOn(stage, zoom, target)), [setView, stage]);

  return { frameRef, stage, view, setView, zoomBy, fit, focus };
}

export type Viewport = ReturnType<typeof useViewport>;
