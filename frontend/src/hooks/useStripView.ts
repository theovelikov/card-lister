import { DEFAULT_STRIP_FOCAL, DEFAULT_STRIP_ZOOM, clampZoom, type Focal } from "@/lib/identityStrip";
import { useCallback, useEffect, useState } from "react";

const STORAGE_KEY = "matchStrip.v1"; // gitleaks:allow

interface StripView {
  focal: Focal;
  zoom: number;
}

/**
 * Where the identity strips are aimed, and how hard they magnify.
 *
 * Persisted because it is a property of the batch, not of a card: scans from
 * one run frame the card the same way and a box is one game's cards, so an
 * adjustment made on the first card should hold for the other 176.
 */
function loadView(): StripView {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return { focal: DEFAULT_STRIP_FOCAL, zoom: DEFAULT_STRIP_ZOOM };
    const parsed = JSON.parse(raw) as Partial<StripView>;
    const { x, y } = parsed.focal ?? DEFAULT_STRIP_FOCAL;
    if (typeof x !== "number" || typeof y !== "number") throw new Error("bad focal");
    return { focal: { x, y }, zoom: clampZoom(parsed.zoom ?? DEFAULT_STRIP_ZOOM) };
  } catch {
    return { focal: DEFAULT_STRIP_FOCAL, zoom: DEFAULT_STRIP_ZOOM };
  }
}

export function useStripView() {
  const [view, setView] = useState<StripView>(loadView);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(view));
    } catch {
      // Private-browsing quota — the strip works, it just forgets.
    }
  }, [view]);

  const setStripFocal = useCallback((focal: Focal) => setView((v) => ({ ...v, focal })), []);
  const setStripZoom = useCallback((zoom: number) => setView((v) => ({ ...v, zoom: clampZoom(zoom) })), []);
  const resetStrip = useCallback(() => setView({ focal: DEFAULT_STRIP_FOCAL, zoom: DEFAULT_STRIP_ZOOM }), []);

  return { stripFocal: view.focal, stripZoom: view.zoom, setStripFocal, setStripZoom, resetStrip };
}
