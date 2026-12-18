import { loadSetting, saveSetting } from "@/lib/localStorage";
import { useEffect, useRef, useState } from "react";

export function useSplitPane() {
  const [splitPercent, setSplitPercent] = useState(() => loadSetting("split-percent", 40));
  const [isDraggingSplit, setIsDraggingSplit] = useState(false);
  const splitContainerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!isDraggingSplit) return;
    const onMove = (e: MouseEvent) => {
      e.preventDefault();
      const rect = splitContainerRef.current?.getBoundingClientRect();
      if (!rect) return;
      const pct = ((e.clientX - rect.left) / rect.width) * 100;
      setSplitPercent(Math.min(70, Math.max(20, pct)));
    };
    const onUp = () => {
      setIsDraggingSplit(false);
      saveSetting("split-percent", splitPercent);
    };
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
    return () => {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
    };
  }, [isDraggingSplit, splitPercent]);

  return { splitPercent, isDraggingSplit, splitContainerRef, setIsDraggingSplit };
}
