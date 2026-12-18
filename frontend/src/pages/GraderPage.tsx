import { AnalysisView } from "@/components/grader/AnalysisView";
import { GradeInput } from "@/components/grader/GradeInput";
import { RegradeFinder } from "@/components/grader/RegradeFinder";
import { LazyTab } from "@/components/LazyTab";
import { PageTabs, type PageTabItem } from "@/components/PageTabs";
import { useGraderAnalysis } from "@/hooks/useGraderAnalysis";
import { analyzeEbay, analyzePhotos, type AnalyzePhotosInput } from "@/lib/api";
import type { AnalysisResult } from "@/types/grader";
import { Loader2, Microscope, Plus, TrendingUp, X } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

type GraderTab = "grade" | "finder";

const TABS: PageTabItem<GraderTab>[] = [
  { key: "grade", label: "Grade", icon: Microscope },
  { key: "finder", label: "Regrade finder", icon: TrendingUp },
];

/**
 * Virtual Grader: pre-grade a card from an eBay listing or photos, and hunt
 * eBay for PSA 9s likely to come back 10. The tab and the open analysis live
 * in the URL (`?tab=finder`, `?analysis=<id>`) so finder rows and shared links
 * land on a full result. The header carries the title, the tabs and "Grade
 * another" on one row; the body uses the full width (capped at 1920px).
 */
export default function GraderPage() {
  const [params, setParams] = useSearchParams();
  const tab: GraderTab = params.get("tab") === "finder" ? "finder" : "grade";
  const analysisId = params.get("analysis");
  const grader = useGraderAnalysis(analysisId);
  const [inputOpen, setInputOpen] = useState(false);

  const setTab = (key: GraderTab) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (key === "finder") next.set("tab", key);
        else next.delete("tab");
        return next;
      },
      { replace: true }
    );

  const submit = async (request: () => Promise<AnalysisResult>) => {
    const result = await grader.submit(request);
    if (!result) return;
    setInputOpen(false);
    setParams({ analysis: result.id });
  };

  const { analysis } = grader;
  const showInput = !analysis || inputOpen;
  const canGradeAnother = tab === "grade" && analysis !== null;

  return (
    <div className="mx-auto w-full max-w-[1920px] px-3 py-2 md:px-6 md:py-5">
      <header className="mb-3 flex items-center gap-3 md:mb-5 md:gap-5">
        <h1 className="hidden text-2xl font-bold tracking-tight text-content-primary md:block">Virtual Grader</h1>
        <div className="min-w-0 flex-1 md:flex-none">
          <PageTabs tabs={TABS} active={tab} onChange={setTab} />
        </div>
        {canGradeAnother && (
          <button onClick={() => setInputOpen((open) => !open)} className="btn-secondary flex-shrink-0 md:ml-auto">
            {inputOpen ? <X size={14} /> : <Plus size={14} />}
            {inputOpen ? "Cancel" : "Grade another"}
          </button>
        )}
      </header>

      <LazyTab active={tab === "grade"}>
        <div className="space-y-4">
          {showInput && (
            <div className="mx-auto max-w-4xl">
              <GradeInput
                busy={grader.busy}
                error={grader.error}
                onAnalyzeUrl={(url) => submit(() => analyzeEbay(url))}
                onAnalyzePhotos={(input: AnalyzePhotosInput) => submit(() => analyzePhotos(input))}
              />
            </div>
          )}

          {!analysis && grader.busy && analysisId && (
            <div className="flex justify-center py-10">
              <Loader2 size={22} className="animate-spin text-content-muted" />
            </div>
          )}

          {analysis && <AnalysisView analysis={analysis} onUpdated={grader.replace} />}
        </div>
      </LazyTab>

      <LazyTab active={tab === "finder"}>
        <RegradeFinder />
      </LazyTab>
    </div>
  );
}
