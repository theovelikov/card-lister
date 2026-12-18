import { useEffect, useRef, useState } from "react";

export function useSidebarNav({ visibleCardIds }: { visibleCardIds: string[] }) {
  const [sidebarCardId, setSidebarCardId] = useState<string | null>(null);
  const [sidebarFullscreen, setSidebarFullscreen] = useState(false);
  const [showBack, setShowBack] = useState(false);
  const sidebarRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (sidebarCardId && visibleCardIds.length > 0 && !visibleCardIds.includes(sidebarCardId)) {
      setSidebarCardId(null);
    }
  }, [sidebarCardId, visibleCardIds]);

  useEffect(() => {
    if (!sidebarCardId) return;
    const active = document.activeElement as HTMLElement | null;
    if (active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA" || active.isContentEditable)) {
      active.blur();
    }
  }, [sidebarCardId]);

  useEffect(() => {
    if (!sidebarCardId) return;
    const handleClickOutside = (e: MouseEvent) => {
      const target = e.target as HTMLElement;
      if (sidebarRef.current && !sidebarRef.current.contains(target)) {
        // Don't close sidebar when clicking react-select portal menus
        if (target.closest('[class*="-menu"]')) return;
        setSidebarCardId(null);
        setSidebarFullscreen(false);
      }
    };
    document.addEventListener("mouseup", handleClickOutside);
    return () => document.removeEventListener("mouseup", handleClickOutside);
  }, [sidebarCardId, sidebarFullscreen]);

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (sidebarFullscreen) {
          setSidebarFullscreen(false);
          return;
        }
        setSidebarCardId(null);
        return;
      }
      if (!sidebarCardId) return;

      const target = e.target as HTMLElement;
      const isInput = target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable;
      if (isInput) return;

      if (e.key === "f" || e.key === "F") {
        setSidebarFullscreen((v) => !v);
        return;
      }

      if (e.key === "b" || e.key === "B") {
        setShowBack((v) => !v);
        return;
      }

      if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
        e.preventDefault();
        const idx = visibleCardIds.indexOf(sidebarCardId);
        if (idx > 0) setSidebarCardId(visibleCardIds[idx - 1]);
      } else if (e.key === "ArrowRight" || e.key === "ArrowDown") {
        e.preventDefault();
        const idx = visibleCardIds.indexOf(sidebarCardId);
        if (idx < visibleCardIds.length - 1) setSidebarCardId(visibleCardIds[idx + 1]);
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [sidebarCardId, sidebarFullscreen, visibleCardIds]);

  return {
    sidebarCardId,
    setSidebarCardId,
    sidebarFullscreen,
    setSidebarFullscreen,
    showBack,
    setShowBack,
    sidebarRef,
  };
}
