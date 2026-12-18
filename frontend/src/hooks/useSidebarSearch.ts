import { searchCards } from "@/lib/api";
import type { Card } from "@/types";
import { useEffect, useRef, useState } from "react";

export function useSidebarSearch({
  sidebarCardId,
  language,
  game,
}: {
  sidebarCardId: string | null;
  language?: string;
  game?: string;
}) {
  const [sidebarSearch, setSidebarSearch] = useState("");
  const [sidebarSearchResults, setSidebarSearchResults] = useState<Card[]>([]);
  const [sidebarSearchLoading, setSidebarSearchLoading] = useState(false);
  const searchInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setSidebarSearch("");
    setSidebarSearchResults([]);
  }, [sidebarCardId]);

  useEffect(() => {
    if (sidebarSearch.trim().length < 3) {
      setSidebarSearchResults([]);
      setSidebarSearchLoading(false);
      return;
    }
    setSidebarSearchLoading(true);
    const controller = new AbortController();
    const timeout = setTimeout(() => {
      searchCards(sidebarSearch.trim(), 300, language, game, controller.signal)
        .then(setSidebarSearchResults)
        .catch((error: unknown) => {
          if (!(error instanceof DOMException && error.name === "AbortError")) {
            setSidebarSearchResults([]);
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) setSidebarSearchLoading(false);
        });
    }, 300);
    return () => {
      clearTimeout(timeout);
      controller.abort();
    };
  }, [sidebarSearch, language, game]);

  return {
    sidebarSearch,
    setSidebarSearch,
    sidebarSearchResults,
    setSidebarSearchResults,
    sidebarSearchLoading,
    searchInputRef,
  };
}
