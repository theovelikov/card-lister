import { getAnalysis } from "@/lib/api";
import { apiErrorMessage } from "@/lib/grader/format";
import type { AnalysisResult } from "@/types/grader";
import { useCallback, useEffect, useRef, useState } from "react";

/**
 * The grader page's current analysis.
 *
 * `analysisId` comes from the URL (`?analysis=`): when it points somewhere the
 * hook isn't already showing, the analysis is fetched — that's what makes
 * finder rows and shared links open a full result. `submit` runs a fresh
 * analysis (upload or eBay); `replace` takes a re-graded result from the
 * centering editor. Only the newest request may land, so a slow earlier
 * analysis never overwrites a later one.
 */
export function useGraderAnalysis(analysisId: string | null) {
  const [analysis, setAnalysis] = useState<AnalysisResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestSeq = useRef(0);

  const run = useCallback(async (request: () => Promise<AnalysisResult>) => {
    const seq = ++requestSeq.current;
    setBusy(true);
    setError(null);
    try {
      const result = await request();
      if (seq !== requestSeq.current) return null;
      setAnalysis(result);
      return result;
    } catch (err) {
      if (seq === requestSeq.current) setError(apiErrorMessage(err));
      return null;
    } finally {
      if (seq === requestSeq.current) setBusy(false);
    }
  }, []);

  // Read through a ref so only a URL change triggers a fetch: a fresh submit
  // lands before the page has pushed its id into the URL, and must not send
  // the hook back to fetch the analysis it just replaced.
  const loadedId = useRef<string | undefined>(undefined);
  loadedId.current = analysis?.id;
  useEffect(() => {
    if (!analysisId || analysisId === loadedId.current) return;
    run(() => getAnalysis(analysisId));
  }, [analysisId, run]);

  return { analysis, busy, error, submit: run, replace: setAnalysis };
}
