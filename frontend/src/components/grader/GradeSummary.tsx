import { pct } from "@/lib/grader/format";
import type { AnalysisResult, GradeBucket } from "@/types/grader";
import { ChevronRight, ExternalLink, Info } from "lucide-react";

const BUCKETS: readonly { key: GradeBucket; label: string; bar: string }[] = [
  { key: "10", label: "PSA 10", bar: "bg-emerald-500" },
  { key: "9", label: "PSA 9", bar: "bg-sky-500" },
  { key: "8", label: "PSA 8", bar: "bg-amber-500" },
  { key: "<=7", label: "≤ 7", bar: "bg-rose-500" },
];

function p10Tone(p: number) {
  if (p >= 0.5) return "text-emerald-600 dark:text-emerald-400";
  if (p >= 0.2) return "text-amber-600 dark:text-amber-400";
  return "text-rose-600 dark:text-rose-400";
}

/**
 * Where an eBay analysis's photos came from: PSA's cert scans, or the listing's
 * own photos when the slab has a cert but PSA had no scans of it.
 */
function PhotoSourceNote({ analysis }: { analysis: AnalysisResult }) {
  const { photo_source: source, cert_number: cert } = analysis;
  if (source === "psa" && cert) {
    return (
      <p className="-mt-2 text-xs text-content-muted">
        Graded from PSA scans ·{" "}
        <a
          href={`https://www.psacard.com/cert/${cert}/psa`}
          target="_blank"
          rel="noopener noreferrer"
          className="hover:underline"
        >
          cert {cert}
        </a>
      </p>
    );
  }
  if (source === "ebay" && cert) {
    return <p className="-mt-2 text-xs text-content-muted">Graded from listing photos</p>;
  }
  return null;
}

/**
 * Headline of an analysis: the PSA 10 chance and what's holding it back, the
 * grade distribution as one stacked bar, and the centering cap. For a card
 * that's already slabbed the headline is the chance a regrade comes back 10.
 * The grader's caveats sit collapsed behind a "Notes (n)" disclosure.
 */
export function GradeSummary({ analysis }: { analysis: AnalysisResult }) {
  const { grade, slab } = analysis;
  const headline = grade.regrade_mode ? "Regrade to 10 chance" : "PSA 10 chance";
  const slabLabel = [slab.company, slab.grade].filter(Boolean).join(" ");

  return (
    <section className="card-panel space-y-3 p-3 md:p-4">
      {analysis.title && (
        <div className="flex items-start gap-2">
          <p className="min-w-0 flex-1 text-sm font-medium text-content-primary">{analysis.title}</p>
          {analysis.listing_url && (
            <a
              href={analysis.listing_url}
              target="_blank"
              rel="noopener noreferrer"
              className="flex flex-shrink-0 items-center gap-1 text-xs text-accent hover:underline"
            >
              Listing <ExternalLink size={12} />
            </a>
          )}
        </div>
      )}
      <PhotoSourceNote analysis={analysis} />

      <div className="flex flex-wrap items-end gap-x-6 gap-y-2">
        <div>
          <p className="text-xs font-medium uppercase tracking-wider text-content-muted">{headline}</p>
          <p className={`font-mono text-5xl font-bold tabular-nums ${p10Tone(grade.p10)}`}>{pct(grade.p10)}</p>
        </div>
        <div className="flex flex-wrap gap-1.5 pb-1.5">
          <span className="rounded-full bg-overlay/[0.06] px-2.5 py-1 text-xs font-semibold text-content-primary">
            Likely PSA {grade.likely_grade === "<=7" ? "≤ 7" : grade.likely_grade}
          </span>
          <CenteringBadge cap={grade.centering_cap} />
          {slab.slabbed && (
            <span className="rounded-full bg-accent/15 px-2.5 py-1 text-xs font-semibold text-accent">
              Slabbed{slabLabel && `: ${slabLabel}`}
            </span>
          )}
        </div>
      </div>

      <p className="text-sm text-content-secondary">
        <span className="text-content-muted">Limiting factor: </span>
        {grade.limiting_factor}
      </p>

      <div>
        <div className="flex h-3 w-full overflow-hidden rounded-full bg-overlay/[0.06]" aria-hidden>
          {BUCKETS.map(({ key, bar }) => (
            <div key={key} className={bar} style={{ width: `${grade.distribution[key] * 100}%` }} />
          ))}
        </div>
        <dl className="mt-2 grid grid-cols-4 gap-1 text-center">
          {BUCKETS.map(({ key, label, bar }) => (
            <div key={key}>
              <dt className="flex items-center justify-center gap-1 text-[11px] text-content-muted">
                <span className={`h-2 w-2 rounded-full ${bar}`} />
                {label}
              </dt>
              <dd className="font-mono text-sm font-semibold tabular-nums text-content-primary">
                {pct(grade.distribution[key])}
              </dd>
            </div>
          ))}
        </dl>
      </div>

      {grade.notes.length > 0 && <Notes notes={grade.notes} />}
    </section>
  );
}

/** The grader's caveats, collapsed by default so they don't bury the verdict. */
function Notes({ notes }: { notes: readonly string[] }) {
  return (
    <details className="group border-t border-overlay/[0.06] pt-2">
      <summary className="flex cursor-pointer list-none items-center gap-1 text-xs font-medium text-content-muted hover:text-content-primary [&::-webkit-details-marker]:hidden">
        <ChevronRight size={13} className="transition-transform group-open:rotate-90" />
        Notes ({notes.length})
      </summary>
      <ul className="mt-2 space-y-1">
        {notes.map((note) => (
          <li key={note} className="flex items-start gap-1.5 text-xs text-content-muted">
            <Info size={13} className="mt-px flex-shrink-0" />
            {note}
          </li>
        ))}
      </ul>
    </details>
  );
}

/**
 * Centering's verdict in half grades: 10 = fine, 9.5 = borderline for a 10
 * (within line error of 55/45, and PSA judges by eye), 9 or lower = a real cap.
 */
function CenteringBadge({ cap }: { cap: number }) {
  const borderline = !Number.isInteger(cap);
  let label = `Centering caps at ${cap}`;
  if (cap === 10) label = "Centering OK for 10";
  else if (borderline) label = `Centering borderline for ${cap + 0.5}`;
  const tone =
    cap === 10
      ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
      : "bg-amber-500/15 text-amber-700 dark:text-amber-300";
  return (
    <span
      title={borderline ? `Measured just past the limit, within line error — reads as ${cap}` : undefined}
      className={`rounded-full px-2.5 py-1 text-xs font-semibold ${tone}`}
    >
      {label}
    </span>
  );
}
