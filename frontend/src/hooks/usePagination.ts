import { useCallback, useRef, useState } from "react";

export function usePagination(computePageSize: () => number) {
  const [currentPage, setCurrentPage] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const pageSizeRef = useRef(computePageSize());

  const goToPage = useCallback((page: number, fetchPage: (page: number) => void) => {
    fetchPage(page);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }, []);

  return { currentPage, setCurrentPage, hasMore, setHasMore, pageSizeRef, goToPage };
}
