import { pct } from "@/lib/grader/format";
import type { Criterion, Side, SideAnalysis, Subgrade } from "@/types/grader";
import { AlertTriangle } from "lucide-react";

/** Below this the wear checks can't see a PSA-10-breaking whitening speck. */
const LOW_RES_PX_PER_MM = 12;

const CRITERIA: readonly Criterion[] = ["centering", "corners", "edges", "surface"];
const SIDES: readonly Side[] = ["front", "back"];

type ConfidenceLevel = "High" | "Medium" | "Low";

function confidenceLevel(c: number): ConfidenceLevel {
  if (c >= 0.7) return "High";
  if (c >= 0.4) return "Medium";
  return "Low";
}

const CONFIDENCE_BADGE: Record<ConfidenceLevel, string> = {
  High: "badge-green",
  Medium: "badge-yellow",
  Low: "badge-red",
};

const capitalize = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/**
 * Per-criterion pass chances as a criterion × side table (front and back side
 * by side), each with how far to trust it, plus the photo facts that bound
 * that trust (resolution, slab glare).
 */
export function SubgradeTable({
  subgrades,
  sides,
}: {
  subgrades: readonly Subgrade[];
  sides: readonly SideAnalysis[];
}) {
  const columns = SIDES.filter((side) => subgrades.some((row) => row.side === side));
  const criteria = CRITERIA.filter((criterion) => subgrades.some((row) => row.criterion === criterion));
  const cell = (criterion: Criterion, side: Side) =>
    subgrades.find((row) => row.criterion === criterion && row.side === side);
  const lowRes = sides.some((s) => s.px_per_mm < LOW_RES_PX_PER_MM);

  return (
    <section className="card-panel p-3 md:p-4">
      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        <h2 className="mr-auto text-sm font-semibold text-content-primary">Subgrades</h2>
        {sides.map((s) => (
          <SideChips key={s.side} side={s} />
        ))}
      </div>
      {lowRes && (
        <p className="mb-2 flex items-center gap-1.5 text-xs text-amber-700 dark:text-amber-300">
          <AlertTriangle size={13} className="flex-shrink-0" />
          Low resolution — wear results are uncertain
        </p>
      )}

      <table className="w-full table-fixed text-sm">
        <thead>
          <tr className="text-left text-[10px] uppercase tracking-wider text-content-faint">
            <th className="w-[5.5rem] pb-1 font-semibold" />
            {columns.map((side) => (
              <th key={side} className="pb-1 pl-2 font-semibold">
                {capitalize(side)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-overlay/[0.06]">
          {criteria.map((criterion) => (
            <tr key={criterion} className="align-top">
              <th scope="row" className="py-2 text-left text-sm font-medium text-content-primary">
                {capitalize(criterion)}
              </th>
              {columns.map((side) => (
                <td key={side} className="py-2 pl-2">
                  <SubgradeCell row={cell(criterion, side)} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function SubgradeCell({ row }: { row: Subgrade | undefined }) {
  if (!row) return <span className="text-content-faint">—</span>;
  const level = confidenceLevel(row.confidence);
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
        <span className="font-mono text-sm font-semibold tabular-nums text-content-primary">
          {row.pass_prob === null ? "—" : pct(row.pass_prob)}
        </span>
        <span className={`${CONFIDENCE_BADGE[level]} px-1.5 py-0 text-[10px]`} title={`${level} confidence`}>
          {level}
        </span>
      </div>
      {row.detail && <p className="mt-0.5 break-words text-[11px] leading-snug text-content-muted">{row.detail}</p>}
    </>
  );
}

function SideChips({ side }: { side: SideAnalysis }) {
  const lowRes = side.px_per_mm < LOW_RES_PX_PER_MM;
  return (
    <>
      <span
        className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
          lowRes ? "bg-amber-500/15 text-amber-700 dark:text-amber-300" : "bg-overlay/[0.06] text-content-secondary"
        }`}
      >
        {lowRes && <AlertTriangle size={11} />}
        {capitalize(side.side)} {side.px_per_mm.toFixed(1)} px/mm
      </span>
      {side.slabbed && (
        <span className="rounded-full bg-accent/15 px-2 py-0.5 text-[11px] font-semibold text-accent">
          {capitalize(side.side)} slabbed
        </span>
      )}
    </>
  );
}
