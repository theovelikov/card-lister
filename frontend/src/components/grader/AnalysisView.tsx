import { CenteringEditor } from "@/components/grader/CenteringEditor";
import { GradeSummary } from "@/components/grader/GradeSummary";
import { SubgradeTable } from "@/components/grader/SubgradeTable";
import { WearZooms } from "@/components/grader/WearZooms";
import type { AnalysisResult } from "@/types/grader";
import { useLayoutEffect, useRef, useState } from "react";

/**
 * How the analysis arranges itself, picked from its own width (not the
 * viewport) so the same view works full page and in the finder's side panel.
 */
type Layout = "narrow" | "medium" | "wide" | "wider";

/** Below this everything is one column. */
const MEDIUM_MIN_PX = 560;
/** From here the verdict moves to a sticky column beside the cards. */
const WIDE_MIN_PX = 1000;
/** ...and gets a little more room. */
const WIDER_MIN_PX = 1400;

function layoutFor(width: number): Layout {
  if (width >= WIDER_MIN_PX) return "wider";
  if (width >= WIDE_MIN_PX) return "wide";
  if (width >= MEDIUM_MIN_PX) return "medium";
  return "narrow";
}

const VERDICT_COLUMN =
  "col-start-2 row-start-1 sticky top-4 max-h-[calc(100dvh-2rem)] space-y-4 overflow-y-auto overscroll-contain scrollbar-none";

const CLASSES: Record<Layout, { root: string; verdict: string; cards: string }> = {
  narrow: { root: "space-y-3", verdict: "space-y-3", cards: "space-y-3" },
  medium: { root: "space-y-4", verdict: "grid grid-cols-2 items-start gap-4", cards: "space-y-4" },
  wide: {
    root: "grid grid-cols-[minmax(0,1fr)_22rem] items-start gap-4",
    verdict: VERDICT_COLUMN,
    cards: "col-start-1 row-start-1 min-w-0 space-y-4",
  },
  wider: {
    root: "grid grid-cols-[minmax(0,1fr)_26rem] items-start gap-5",
    verdict: VERDICT_COLUMN,
    cards: "col-start-1 row-start-1 min-w-0 space-y-4",
  },
};

/** Width of an element, measured before first paint and kept current. */
function useElementWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setWidth(el.getBoundingClientRect().width);
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return { ref, width };
}

/**
 * Everything about one analysis: the verdict (summary + subgrades), the
 * front/back centering editors side by side, and the wear zooms right under
 * them (each side under its own editor). Narrow: one column, verdict first.
 * Medium: verdict as two cards over the editors. Wide: the verdict rides a
 * sticky column to the right of the cards.
 */
export function AnalysisView({
  analysis,
  onUpdated,
}: {
  analysis: AnalysisResult;
  onUpdated: (result: AnalysisResult) => void;
}) {
  const { ref, width } = useElementWidth<HTMLDivElement>();
  const layout = layoutFor(width);
  const classes = CLASSES[layout];
  const sides = [analysis.front, analysis.back].filter((s) => s !== null);
  const pairSides = layout !== "narrow" && sides.length > 1;

  return (
    <div ref={ref} className={classes.root}>
      <aside className={classes.verdict}>
        <GradeSummary analysis={analysis} />
        <SubgradeTable subgrades={analysis.grade.subgrades} sides={sides} />
      </aside>
      <div className={classes.cards}>
        <div className={pairSides ? "grid grid-cols-2 items-start gap-4" : "space-y-3"}>
          {sides.map((side) => (
            <CenteringEditor
              key={`${analysis.id}-${side.side}`}
              analysisId={analysis.id}
              side={side}
              onUpdated={onUpdated}
            />
          ))}
        </div>
        {sides.length > 0 && <WearZooms sides={sides} sideBySide={pairSides} />}
      </div>
    </div>
  );
}
