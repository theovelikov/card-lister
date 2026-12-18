import { AnalysisView } from "@/components/grader/AnalysisView";
import Toggle from "@/components/ui/Toggle";
import { useGraderAnalysis } from "@/hooks/useGraderAnalysis";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { useRegradeScan } from "@/hooks/useRegradeScan";
import { listRegradeCandidates, updateRegradeCandidate } from "@/lib/api";
import { formatRatio } from "@/lib/grader/centering";
import { apiErrorMessage, locationLabel, pct, usd } from "@/lib/grader/format";
import type { Candidate, CandidatePatch, Centering, RegradeScanStatus } from "@/types/grader";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Ban,
  CheckCircle2,
  ExternalLink,
  Loader2,
  Maximize2,
  Microscope,
  Play,
  RotateCcw,
  ShoppingCart,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";

/** A way to order the list: the value it sorts on (null always last) and the direction a first pick uses. */
interface SortColumn {
  readonly label: string;
  readonly value: (c: Candidate) => number | null;
  readonly desc: boolean;
}

const analyzedAt = (c: Candidate) => {
  const ms = Date.parse(c.analyzed_at);
  return Number.isNaN(ms) ? null : ms;
};

/** Every sort the finder offers; the table headers and the toolbar select both read this. */
const SORT_COLUMNS = {
  ev: { label: "Expected value", value: (c) => c.ev, desc: true },
  p10: { label: "PSA 10 chance", value: (c) => c.p10, desc: true },
  cost: { label: "Cost", value: (c) => c.total_cost, desc: false },
  // Lower worst% = better centered.
  centering: { label: "Front centering", value: (c) => c.front_centering?.worst ?? null, desc: false },
  wear: { label: "Worst wear", value: (c) => c.worst_wear?.pass_prob ?? null, desc: true },
  comps: { label: "PSA 10 comps", value: (c) => c.comps?.v10 ?? null, desc: true },
  newest: { label: "Newest", value: analyzedAt, desc: true },
} satisfies Record<string, SortColumn>;

type SortKey = keyof typeof SORT_COLUMNS;

interface SortState {
  readonly key: SortKey;
  readonly desc: boolean;
}

const isSortKey = (key: string): key is SortKey => key in SORT_COLUMNS;
const SORT_KEYS = Object.keys(SORT_COLUMNS).filter(isSortKey);
const DEFAULT_SORT: SortState = { key: "ev", desc: true };

/** Ascending or descending, but a null sorts last either way. */
const compareValues = (a: number | null, b: number | null, desc: boolean) => {
  if (a === b) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  return desc ? b - a : a - b;
};

/**
 * `list` in `sort` order. Dead candidates (greyed out, no EV) always trail the
 * live ones; ties fall back to EV (highest first), then item id for stability.
 */
function sortCandidates(list: readonly Candidate[], { key, desc }: SortState) {
  const { value } = SORT_COLUMNS[key];
  return [...list].sort(
    (a, b) =>
      Number(isDead(a)) - Number(isDead(b)) ||
      compareValues(value(a), value(b), desc) ||
      compareValues(a.ev, b.ev, true) ||
      a.item_id.localeCompare(b.item_id)
  );
}

interface ScanForm {
  query: string;
  minPrice: string;
  maxPrice: string;
  maxListings: string;
  regradeCost: string;
  rescan: boolean;
}

const DEFAULT_FORM: ScanForm = {
  query: "pokemon psa 9",
  minPrice: "20",
  maxPrice: "500",
  maxListings: "200",
  regradeCost: "40",
  rescan: false,
};

/** Blank or junk becomes undefined so the backend default applies. */
const num = (s: string) => {
  const n = parseFloat(s);
  return Number.isFinite(n) ? n : undefined;
};

/**
 * Every candidate, refetched whenever the scan reports progress. The list is
 * sorted and filtered here (dismissed rows, the current scan), so neither a
 * sort change nor a dismiss/restore needs a round trip. It never goes back to
 * null once loaded, so progress reloads don't flash the spinner.
 */
function useCandidates() {
  const [candidates, setCandidates] = useState<Candidate[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const seq = useRef(0);

  const reload = useCallback(() => {
    const mine = ++seq.current;
    listRegradeCandidates({ includeDismissed: true })
      .then(({ candidates }) => {
        if (mine !== seq.current) return;
        setCandidates(candidates);
        setError(null);
      })
      .catch((err: unknown) => {
        if (mine === seq.current) setError(apiErrorMessage(err));
      });
  }, []);

  useEffect(reload, [reload]);

  const patch = useCallback(async (itemId: string, body: CandidatePatch) => {
    try {
      const updated = await updateRegradeCandidate(itemId, body);
      setCandidates((list) => list?.map((c) => (c.item_id === itemId ? updated : c)) ?? null);
    } catch (err) {
      setError(apiErrorMessage(err));
    }
  }, []);

  return { candidates, error, reload, patch };
}

/** Where the latest scan is: never run, searching eBay, grading listings, or done. */
type ScanPhase = "none" | "searching" | "grading" | "finished";

const scanPhase = (status: RegradeScanStatus | null): ScanPhase => {
  if (!status?.job_id) return "none";
  if (!status.running) return "finished";
  return status.total === 0 ? "searching" : "grading";
};

/** From here a clicked row opens its analysis beside the list instead of navigating. */
const SPLIT_QUERY = "(min-width: 1280px)";

/**
 * "Regrade finder": scans eBay for PSA 9 slabs, grades each listing's photos,
 * and ranks them by the expected value of cracking/resubmitting for a 10.
 *
 * The list shows the latest scan's results (every listing its search matched,
 * filling in as they're graded) unless "Show all past results" is on. Triage is
 * master-detail on wide screens: clicking a row opens that candidate's analysis
 * in a right-hand panel (the list collapses to compact cards beside it). Below
 * 1280px a row navigates to the full analysis.
 */
export function RegradeFinder() {
  const [form, setForm] = useState<ScanForm>(DEFAULT_FORM);
  const [sort, setSort] = useState<SortState>(DEFAULT_SORT);
  const [includeDismissed, setIncludeDismissed] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const splitCapable = useMediaQuery(SPLIT_QUERY);
  const navigate = useNavigate();
  const { candidates, error: listError, reload, patch } = useCandidates();
  const scan = useRegradeScan(reload);

  const set = <K extends keyof ScanForm>(key: K, value: ScanForm[K]) => setForm((f) => ({ ...f, [key]: value }));

  const start = () =>
    scan.start({
      query: form.query.trim() || undefined,
      min_price: num(form.minPrice),
      max_price: num(form.maxPrice),
      max_listings: num(form.maxListings),
      regrade_cost: num(form.regradeCost),
      rescan: form.rescan,
    });

  const open = (c: Candidate) => {
    if (!c.analysis_id) return;
    if (splitCapable) setOpenId(c.analysis_id);
    else navigate(analysisPath(c.analysis_id));
  };

  const pickSort = (key: SortKey) => setSort({ key, desc: SORT_COLUMNS[key].desc });
  const clickHeader = (key: SortKey) =>
    setSort((s) => (s.key === key ? { key, desc: !s.desc } : { key, desc: SORT_COLUMNS[key].desc }));

  const phase = scanPhase(scan.status);
  const jobId = scan.status?.job_id ?? null;
  // Never scanned: there is no "current scan" to scope to, so show everything.
  const scoped = jobId !== null && !showAll;
  const inScope = candidates?.filter((c) => !scoped || c.scan_id === jobId) ?? null;
  const shown = inScope?.filter((c) => includeDismissed || c.status !== "dismissed") ?? null;
  const visible = shown && sortCandidates(shown, sort);
  const detailId = splitCapable ? openId : null;

  const list = (
    <CandidateList
      candidates={visible ?? []}
      compact={detailId !== null}
      openId={detailId}
      onOpen={open}
      onPatch={patch}
      sort={sort}
      onSort={clickHeader}
    />
  );

  return (
    <div className="space-y-3">
      <ScanBar form={form} onChange={set} scan={scan} phase={phase} onStart={start} />

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <SortPicker sort={sort} onPick={pickSort} onFlip={() => setSort((s) => ({ ...s, desc: !s.desc }))} />
          <label className="flex items-center gap-2 text-xs text-content-muted">
            <Toggle checked={includeDismissed} onChange={setIncludeDismissed} />
            Include dismissed
          </label>
          {jobId !== null && (
            <label className="flex items-center gap-2 text-xs text-content-muted">
              <Toggle checked={showAll} onChange={setShowAll} />
              Show all past results
            </label>
          )}
        </div>
        <ListSummary status={scan.status} phase={phase} scoped={scoped} count={visible?.length ?? null} />
      </div>
      {listError && <p className="text-sm text-red-500">{listError}</p>}

      {visible === null && !listError && (
        <div className="flex justify-center py-10">
          <Loader2 size={20} className="animate-spin text-content-muted" />
        </div>
      )}
      {visible?.length === 0 && (
        <EmptyList phase={phase} scoped={scoped} hiddenDismissed={(inScope?.length ?? 0) > 0} />
      )}
      {visible && visible.length > 0 && detailId === null && list}
      {visible && visible.length > 0 && detailId !== null && (
        <div className="grid grid-cols-[26rem_minmax(0,1fr)] items-start gap-4">
          <div className="sticky top-4 max-h-[calc(100dvh-2rem)] overflow-y-auto overscroll-contain pr-1">{list}</div>
          <CandidateDetail analysisId={detailId} onClose={() => setOpenId(null)} />
        </div>
      )}
    </div>
  );
}

const analysisPath = (analysisId: string) => `/grader?analysis=${encodeURIComponent(analysisId)}`;

/**
 * The toolbar's sort: every SORT_COLUMNS entry plus a direction flip. Mirrors
 * the table headers, and is the only sort on phones and in the side list.
 */
function SortPicker({ sort, onPick, onFlip }: { sort: SortState; onPick: (key: SortKey) => void; onFlip: () => void }) {
  const DirIcon = sort.desc ? ArrowDown : ArrowUp;
  const dirLabel = sort.desc ? "Sort descending" : "Sort ascending";
  return (
    <div className="flex items-center gap-1.5 text-xs text-content-muted">
      <label className="flex items-center gap-2">
        Sort
        <select
          value={sort.key}
          onChange={(e) => isSortKey(e.target.value) && onPick(e.target.value)}
          className="select-field h-9 w-auto py-0 text-base md:text-sm"
        >
          {SORT_KEYS.map((key) => (
            <option key={key} value={key}>
              {SORT_COLUMNS[key].label}
            </option>
          ))}
        </select>
      </label>
      <button
        onClick={onFlip}
        aria-label={dirLabel}
        title={dirLabel}
        className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-overlay/[0.08] text-content-muted transition-colors hover:bg-overlay/[0.06] hover:text-content-primary"
      >
        <DirIcon size={15} />
      </button>
    </div>
  );
}

/** Right side of the toolbar: which results these are, how many, and the scan's progress. */
function ListSummary({
  status,
  phase,
  scoped,
  count,
}: {
  status: RegradeScanStatus | null;
  phase: ScanPhase;
  scoped: boolean;
  count: number | null;
}) {
  if (count === null) return null;
  const countText = count === 1 ? "1 candidate" : `${count} candidates`;
  return (
    <p className="min-w-0 text-xs text-content-faint sm:ml-auto sm:text-right">
      {scoped && status?.query && <span className="text-content-muted">Results for “{status.query}” · </span>}
      {countText}
      {status && phase !== "none" && <ScanStatusText status={status} phase={phase} />}
    </p>
  );
}

/** What an empty list means: a scan still in flight, a search that matched nothing, or no scans yet. */
function EmptyList({
  phase,
  scoped,
  hiddenDismissed,
}: {
  phase: ScanPhase;
  scoped: boolean;
  hiddenDismissed: boolean;
}) {
  if (scoped && (phase === "searching" || phase === "grading")) {
    return (
      <p className="flex items-center justify-center gap-2 py-10 text-sm text-content-muted">
        <Loader2 size={16} className="animate-spin" />
        {phase === "searching" ? "Searching eBay…" : "Grading listings…"}
      </p>
    );
  }
  let message = "No candidates yet — start a scan to grade PSA 9 listings.";
  if (hiddenDismissed) message = "Every listing here is dismissed — turn on Include dismissed to see them.";
  else if (scoped) message = "No listings matched this search.";
  return <p className="py-10 text-center text-sm text-content-muted">{message}</p>;
}

type ScanState = ReturnType<typeof useRegradeScan>;

/**
 * The scan form as one compact bar: the search takes the slack, the numbers
 * are narrow, and progress is a thin line along the bottom edge. Wraps to
 * search / numbers / toggle + start on phones.
 */
function ScanBar({
  form,
  onChange,
  scan,
  phase,
  onStart,
}: {
  form: ScanForm;
  onChange: <K extends keyof ScanForm>(key: K, value: ScanForm[K]) => void;
  scan: ScanState;
  phase: ScanPhase;
  onStart: () => void;
}) {
  const busy = scan.running || scan.starting;
  let label = "Start scan";
  if (scan.starting || phase === "searching") label = "Searching…";
  else if (phase === "grading" && scan.status) label = `Grading ${scan.status.done}/${scan.status.total}`;

  return (
    <section className="card-panel relative overflow-hidden p-3">
      <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
        <label className="min-w-0 flex-[1_1_18rem]">
          <span className="mb-1 block text-[11px] font-medium text-content-muted">eBay search</span>
          <input
            value={form.query}
            onChange={(e) => onChange("query", e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && !busy && onStart()}
            className="input-field h-9 py-0 text-base md:text-sm"
          />
        </label>
        <div className="grid w-full grid-cols-4 gap-2 sm:flex sm:w-auto">
          <NumField
            label="Min $"
            title="Min price ($)"
            value={form.minPrice}
            onChange={(v) => onChange("minPrice", v)}
          />
          <NumField
            label="Max $"
            title="Max price ($)"
            value={form.maxPrice}
            onChange={(v) => onChange("maxPrice", v)}
          />
          <NumField
            label="Listings"
            title="Max listings to analyze"
            value={form.maxListings}
            onChange={(v) => onChange("maxListings", v)}
          />
          <NumField
            label="Regrade $"
            title="Regrade cost ($)"
            value={form.regradeCost}
            onChange={(v) => onChange("regradeCost", v)}
          />
        </div>
        <label className="flex h-9 items-center gap-2 whitespace-nowrap text-sm text-content-secondary">
          <Toggle checked={form.rescan} onChange={(v) => onChange("rescan", v)} />
          Re-analyze seen
        </label>
        <button onClick={onStart} disabled={busy} className="btn-primary ml-auto h-9 min-w-[8.5rem] tabular-nums">
          {busy ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
          {label}
        </button>
      </div>
      {scan.error && <p className="mt-2 text-sm text-red-500">{scan.error}</p>}
      {scan.status && <ScanProgressLine status={scan.status} phase={phase} />}
    </section>
  );
}

function NumField({
  label,
  title,
  value,
  onChange,
}: {
  label: string;
  title: string;
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <label className="block min-w-0 sm:w-24" title={title}>
      <span className="mb-1 block truncate text-[11px] font-medium text-content-muted">{label}</span>
      <input
        type="number"
        inputMode="decimal"
        min={0}
        value={value}
        aria-label={title}
        onChange={(e) => onChange(e.target.value)}
        className="input-field h-9 px-2 py-0 text-base md:text-sm"
      />
    </label>
  );
}

/**
 * Thin progress line along the bottom edge of the scan bar: a pulsing full bar
 * while searching (no total yet), the graded fraction while grading, and the
 * final fraction in green once done. Hidden when a finished scan graded nothing.
 */
function ScanProgressLine({ status, phase }: { status: RegradeScanStatus; phase: ScanPhase }) {
  if (phase === "none" || (phase === "finished" && status.total === 0)) return null;
  const track = "absolute inset-x-0 bottom-0 h-1 bg-overlay/[0.06]";
  if (phase === "searching") {
    return (
      <div role="progressbar" aria-label="Searching eBay" className={track}>
        <div className="h-full w-full animate-pulse bg-accent/50" />
      </div>
    );
  }
  const tone = phase === "grading" ? "bg-accent" : "bg-emerald-500/70";
  return (
    <div
      role="progressbar"
      aria-label="Scan progress"
      aria-valuemin={0}
      aria-valuemax={status.total}
      aria-valuenow={status.done}
      className={track}
    >
      <div
        className={`h-full transition-all duration-500 ${tone}`}
        style={{ width: `${(status.done / status.total) * 100}%` }}
      />
    </div>
  );
}

const shortDate = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" });

/** The scan's part of the toolbar summary, e.g. " · Grading 4 of 15 · 1 failed". */
function ScanStatusText({ status, phase }: { status: RegradeScanStatus; phase: ScanPhase }) {
  let progress = "Searching eBay…";
  if (phase === "grading") progress = `Grading ${status.done} of ${status.total}`;
  else if (phase === "finished" && status.total === 0) progress = "Last scan · no new listings";
  else if (phase === "finished") progress = `Last scan · ${status.done} graded`;
  const finished = phase === "finished" && status.finished_at ? ` · ${shortDate(status.finished_at)}` : "";
  return (
    <>
      <span> · {progress}</span>
      {status.failed > 0 && <span className="text-amber-600 dark:text-amber-400"> · {status.failed} failed</span>}
      {finished}
      {status.error && <span className="text-red-500"> · {status.error}</span>}
    </>
  );
}

/**
 * The finder's side panel: one candidate's analysis (the same view the Grade
 * tab shows), with a link to open it full page. The header stays put while
 * the body scrolls.
 */
function CandidateDetail({ analysisId, onClose }: { analysisId: string; onClose: () => void }) {
  const grader = useGraderAnalysis(analysisId);
  const analysis = grader.analysis?.id === analysisId ? grader.analysis : null;
  const loading = !analysis && !grader.error;

  return (
    <section className="sticky top-4 flex max-h-[calc(100dvh-2rem)] min-w-0 flex-col overflow-hidden rounded-xl border border-overlay/[0.07] bg-overlay/[0.02]">
      <div className="flex items-center gap-2 border-b border-overlay/[0.06] px-3 py-2">
        <h2 className="mr-auto truncate text-sm font-semibold text-content-primary">{analysis?.title ?? "Analysis"}</h2>
        <Link to={analysisPath(analysisId)} className="btn-ghost flex-shrink-0 px-2 py-1 text-xs">
          <Maximize2 size={13} /> Full page
        </Link>
        <button
          onClick={onClose}
          aria-label="Close analysis"
          title="Close"
          className="rounded-md p-1.5 text-content-muted hover:bg-overlay/[0.06] hover:text-content-primary"
        >
          <X size={16} />
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-3">
        {loading && (
          <div className="flex justify-center py-16">
            <Loader2 size={22} className="animate-spin text-content-muted" />
          </div>
        )}
        {grader.error && <p className="text-sm text-red-500">{grader.error}</p>}
        {analysis && <AnalysisView analysis={analysis} onUpdated={grader.replace} />}
      </div>
    </section>
  );
}

type PatchFn = (itemId: string, body: CandidatePatch) => Promise<void>;

interface ListProps {
  candidates: readonly Candidate[];
  openId: string | null;
  onOpen: (c: Candidate) => void;
  onPatch: PatchFn;
  /** Only the table uses these (its headers sort); the card layouts rely on the toolbar. */
  sort: SortState;
  onSort: (key: SortKey) => void;
}

/**
 * Table on md+, stacked cards on phones — same cells, two layouts. `compact`
 * (the list beside an open analysis) uses dense two-line rows instead.
 */
function CandidateList({ compact, ...props }: ListProps & { compact: boolean }) {
  if (compact) return <DenseCandidateRows {...props} />;
  return (
    <>
      <div className="hidden md:block">
        <CandidateTable {...props} />
      </div>
      <div className="md:hidden">
        <CandidateCards {...props} />
      </div>
    </>
  );
}

/** Enter/Space on the row itself (not a button inside it) opens the candidate. */
const rowKeyHandler = (onOpen: () => void) => (e: KeyboardEvent<HTMLElement>) => {
  if (e.target !== e.currentTarget) return;
  if (e.key !== "Enter" && e.key !== " ") return;
  e.preventDefault();
  onOpen();
};

const rowTone = (c: Candidate, openId: string | null) => {
  const tones = [isDead(c) ? "opacity-50" : ""];
  if (c.analysis_id) tones.push("cursor-pointer");
  if (c.analysis_id !== null && c.analysis_id === openId) tones.push("bg-accent/10");
  else tones.push("hover:bg-overlay/[0.03]");
  return tones.join(" ");
};

const TH = "w-px whitespace-nowrap px-3 py-2 font-semibold";

/**
 * A sortable column header: a first click sorts by the column in its default
 * direction, clicking the active column flips it. The arrow sits in the cell's
 * padding (after the label, or before it when `right`-aligned) so it never
 * widens the column.
 */
function SortableTh({
  column,
  sort,
  onSort,
  right = false,
  children,
}: {
  column: SortKey;
  sort: SortState;
  onSort: (key: SortKey) => void;
  right?: boolean;
  children: ReactNode;
}) {
  const active = sort.key === column;
  const direction = sort.desc ? "descending" : "ascending";
  const Arrow = sort.desc ? ArrowDown : ArrowUp;
  const arrowSpot = `absolute top-1/2 -translate-y-1/2 ${right ? "right-full mr-0.5" : "left-full ml-0.5"}`;
  return (
    <th aria-sort={active ? direction : undefined} className={`${TH} ${right ? "text-right" : ""}`}>
      <button
        onClick={() => onSort(column)}
        className={`group relative uppercase tracking-wider transition-colors hover:text-content-primary ${
          active ? "text-content-primary" : ""
        }`}
      >
        {children}
        {active ? (
          <Arrow size={12} className={`${arrowSpot} text-accent`} />
        ) : (
          <ArrowUpDown size={12} className={`${arrowSpot} opacity-0 transition-opacity group-hover:opacity-50`} />
        )}
      </button>
    </th>
  );
}

/** The full-width table. Every column but the listing shrinks to its content; numeric headers sort. */
function CandidateTable({ candidates, openId, onOpen, onPatch, sort, onSort }: ListProps) {
  const sortable = { sort, onSort };
  return (
    <div className="overflow-x-auto rounded-xl border border-overlay/[0.07]">
      <table className="w-full text-sm">
        <thead className="bg-overlay/[0.03] text-left text-[11px] uppercase tracking-wider text-content-muted">
          <tr>
            <th className="min-w-[18rem] px-3 py-2 font-semibold">Listing</th>
            <SortableTh column="cost" {...sortable}>
              Cost
            </SortableTh>
            <SortableTh column="centering" {...sortable}>
              Centering
            </SortableTh>
            <SortableTh column="wear" {...sortable}>
              Worst wear
            </SortableTh>
            <SortableTh column="p10" right {...sortable}>
              P(10)
            </SortableTh>
            <SortableTh column="comps" {...sortable}>
              Comps
            </SortableTh>
            <SortableTh column="ev" right {...sortable}>
              EV
            </SortableTh>
            <th className={TH}>
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-overlay/[0.06]">
          {candidates.map((c) => (
            <tr
              key={c.item_id}
              onClick={() => onOpen(c)}
              onKeyDown={rowKeyHandler(() => onOpen(c))}
              tabIndex={c.analysis_id ? 0 : -1}
              className={`transition-colors ${rowTone(c, openId)}`}
            >
              <td className="px-3 py-2">
                <ListingCell candidate={c} />
              </td>
              <td className="whitespace-nowrap px-3 py-2">
                <CostCell candidate={c} />
              </td>
              <td className="whitespace-nowrap px-3 py-2">
                <CenteringCell candidate={c} />
              </td>
              <td className="whitespace-nowrap px-3 py-2 text-xs">
                <WorstWearCell candidate={c} />
              </td>
              <td className="px-3 py-2 text-right font-mono tabular-nums">{c.p10 === null ? "—" : pct(c.p10)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-xs">
                <CompsCell candidate={c} stacked />
              </td>
              <td className="px-3 py-2 text-right">
                <EvCell candidate={c} />
              </td>
              <td className="px-2 py-2">
                <Actions candidate={c} onOpen={() => onOpen(c)} onPatch={onPatch} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Phone rows, and the compact list beside an open analysis. */
function CandidateCards({ candidates, openId, onOpen, onPatch }: ListProps) {
  return (
    <ul className="space-y-2">
      {candidates.map((c) => (
        <li
          key={c.item_id}
          onClick={() => onOpen(c)}
          onKeyDown={rowKeyHandler(() => onOpen(c))}
          tabIndex={c.analysis_id ? 0 : -1}
          className={`space-y-2 rounded-xl border border-overlay/[0.07] p-2.5 transition-colors ${rowTone(c, openId)}`}
        >
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <ListingCell candidate={c} />
            </div>
            <EvCell candidate={c} />
          </div>
          <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-xs">
            <Field label="Cost">
              <CostCell candidate={c} />
            </Field>
            <Field label="P(10)">
              <span className="font-mono tabular-nums">{c.p10 === null ? "—" : pct(c.p10)}</span>
            </Field>
            <Field label="Centering">
              <CenteringCell candidate={c} />
            </Field>
            <Field label="Worst wear">
              <WorstWearCell candidate={c} />
            </Field>
          </div>
          <div className="flex flex-wrap items-end justify-between gap-2">
            <Field label="Comps">
              <CompsCell candidate={c} />
            </Field>
            <Actions candidate={c} onOpen={() => onOpen(c)} onPatch={onPatch} />
          </div>
        </li>
      ))}
    </ul>
  );
}

/**
 * The list beside an open analysis: title and EV, then cost, P(10) and comps
 * on one line with the actions. Centering and wear live in the panel.
 */
function DenseCandidateRows({ candidates, openId, onOpen, onPatch }: ListProps) {
  return (
    <ul className="divide-y divide-overlay/[0.06] overflow-hidden rounded-xl border border-overlay/[0.07]">
      {candidates.map((c) => (
        <li
          key={c.item_id}
          onClick={() => onOpen(c)}
          onKeyDown={rowKeyHandler(() => onOpen(c))}
          tabIndex={c.analysis_id ? 0 : -1}
          aria-current={c.analysis_id !== null && c.analysis_id === openId}
          className={`space-y-1 px-2.5 py-2 transition-colors ${rowTone(c, openId)}`}
        >
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <ListingCell candidate={c} dense />
            </div>
            <EvCell candidate={c} />
          </div>
          <div className="flex items-center gap-2">
            <p className="min-w-0 flex-1 truncate font-mono text-[11px] tabular-nums text-content-secondary">
              <CostCell candidate={c} />
              <span className="text-content-faint"> · P10 </span>
              {c.p10 === null ? "—" : pct(c.p10)}
              <span className="text-content-faint"> · </span>
              <CompsCell candidate={c} brief />
            </p>
            <Actions candidate={c} onOpen={() => onOpen(c)} onPatch={onPatch} />
          </div>
        </li>
      ))}
    </ul>
  );
}

const isDead = (c: Candidate) => c.dead_reason !== null;

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <p className="text-[10px] uppercase tracking-wider text-content-faint">{label}</p>
      {children}
    </div>
  );
}

/** Thumbnail, 2-line title and slab label; `dense` shrinks the thumbnail for the side list. */
function ListingCell({ candidate: c, dense = false }: { candidate: Candidate; dense?: boolean }) {
  const thumb = dense ? "h-11 w-8" : "h-14 w-10";
  return (
    <div className="flex min-w-0 items-start gap-2.5">
      {c.image_url ? (
        <img src={c.image_url} alt="" loading="lazy" className={`${thumb} flex-shrink-0 rounded object-cover`} />
      ) : (
        <div className={`${thumb} flex-shrink-0 rounded bg-overlay/[0.05]`} />
      )}
      <div className="min-w-0">
        <p title={c.title} className="line-clamp-2 text-sm font-medium leading-snug text-content-primary">
          {c.title}
        </p>
        <p className="mt-0.5 text-[11px] text-content-muted">
          {[c.company, c.grade].filter(Boolean).join(" ")}
          {c.status !== "new" && <span className="ml-1.5 font-semibold capitalize text-accent">{c.status}</span>}
        </p>
      </div>
    </div>
  );
}

function CostCell({ candidate: c }: { candidate: Candidate }) {
  return (
    <span className="font-mono text-xs tabular-nums text-content-primary">
      {usd(c.price)}
      {c.shipping > 0 && <span className="text-content-muted"> + {usd(c.shipping)}</span>}
    </span>
  );
}

const centeringText = (c: Centering | null) => (c ? `L/R ${formatRatio(c.lr)} · T/B ${formatRatio(c.tb)}` : "—");

function CenteringCell({ candidate: c }: { candidate: Candidate }) {
  return (
    <div className="font-mono text-[11px] tabular-nums leading-snug text-content-secondary">
      <p>
        <span className="text-content-faint">F </span>
        {centeringText(c.front_centering)}
      </p>
      <p>
        <span className="text-content-faint">B </span>
        {centeringText(c.back_centering)}
      </p>
    </div>
  );
}

function WorstWearCell({ candidate: c }: { candidate: Candidate }) {
  if (!c.worst_wear) return <span className="text-content-faint">—</span>;
  const { side, location, pass_prob } = c.worst_wear;
  return (
    <span className="text-content-secondary">
      <span className="capitalize">{side}</span> {locationLabel(location)}{" "}
      <span className="font-mono tabular-nums">{pct(pass_prob)}</span>
    </span>
  );
}

/**
 * Sold comps for a 10 and a 9, each linking to its eBay search. `stacked` puts
 * them on two lines; `brief` drops the comp counts.
 */
function CompsCell({
  candidate: c,
  stacked = false,
  brief = false,
}: {
  candidate: Candidate;
  stacked?: boolean;
  brief?: boolean;
}) {
  if (!c.comps) return <span className="text-content-faint">—</span>;
  const { v10, v9, v10_count, v9_count, v10_search_url, v9_search_url } = c.comps;
  const comps = [
    { grade: 10, value: v10, count: v10_count, url: v10_search_url },
    { grade: 9, value: v9, count: v9_count, url: v9_search_url },
  ];
  return (
    <span
      onClick={(e) => e.stopPropagation()}
      className={`font-mono text-[11px] tabular-nums leading-snug text-content-secondary ${stacked ? "flex flex-col" : ""}`}
    >
      {comps.map(({ grade, value, count, url }, i) => (
        <span key={grade}>
          {i > 0 && !stacked && <span className="text-content-faint"> · </span>}
          <a href={url} target="_blank" rel="noopener noreferrer" className="hover:text-accent hover:underline">
            <span className="text-content-faint">{grade} </span>
            {value === null ? "—" : usd(value)}
            {!brief && <span className="text-content-faint"> ({count})</span>}
          </a>
        </span>
      ))}
    </span>
  );
}

function EvCell({ candidate: c }: { candidate: Candidate }) {
  if (c.ev === null || c.dead_reason) {
    return (
      <span className="block text-right text-xs text-content-muted">
        <span className="font-mono">—</span>
        {c.dead_reason && <span className="block max-w-40 text-[10px]">{c.dead_reason}</span>}
      </span>
    );
  }
  const positive = c.ev > 0;
  const tone = positive ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400";
  return (
    <span className={`whitespace-nowrap font-mono text-sm font-semibold tabular-nums ${tone}`}>
      {positive ? "+" : "−"}
      {usd(Math.abs(c.ev))}
    </span>
  );
}

const ICON_BUTTON =
  "inline-flex items-center justify-center rounded-md p-2 text-content-muted transition-colors hover:bg-overlay/[0.06] hover:text-content-primary disabled:pointer-events-none disabled:opacity-30 md:p-1.5";

/** One row of icon buttons: open the analysis, the eBay listing, dismiss/restore, bought (+ its actual grade). */
function Actions({ candidate: c, onOpen, onPatch }: { candidate: Candidate; onOpen: () => void; onPatch: PatchFn }) {
  const [busy, setBusy] = useState(false);
  const run = async (body: CandidatePatch) => {
    setBusy(true);
    await onPatch(c.item_id, body);
    setBusy(false);
  };
  const dismissed = c.status === "dismissed";
  const bought = c.status === "bought";
  const dismissLabel = dismissed ? "Restore" : "Dismiss";
  const boughtLabel = bought ? "Bought (click to undo)" : "Mark bought";

  return (
    <div onClick={(e) => e.stopPropagation()} className="flex flex-nowrap items-center justify-end gap-0.5">
      {bought && <ActualGradeInput candidate={c} onSave={(grade) => run({ actual_grade: grade })} />}
      <button
        onClick={onOpen}
        disabled={!c.analysis_id}
        aria-label="Open analysis"
        title="Open analysis"
        className={ICON_BUTTON}
      >
        <Microscope size={15} />
      </button>
      <a
        href={c.listing_url}
        target="_blank"
        rel="noopener noreferrer"
        aria-label="Open eBay listing"
        title="Open eBay listing"
        className={ICON_BUTTON}
      >
        <ExternalLink size={15} />
      </a>
      <button
        onClick={() => run({ status: dismissed ? "new" : "dismissed" })}
        disabled={busy}
        aria-label={dismissLabel}
        title={dismissLabel}
        className={ICON_BUTTON}
      >
        {dismissed ? <RotateCcw size={15} /> : <Ban size={15} />}
      </button>
      <button
        onClick={() => run({ status: bought ? "new" : "bought" })}
        disabled={busy}
        aria-pressed={bought}
        aria-label={boughtLabel}
        title={boughtLabel}
        className={`${ICON_BUTTON} ${bought ? "text-emerald-600 dark:text-emerald-400" : ""}`}
      >
        {bought ? <CheckCircle2 size={15} /> : <ShoppingCart size={15} />}
      </button>
    </div>
  );
}

/** What the slab actually came back as — saved on blur or Enter when it changed. */
function ActualGradeInput({ candidate, onSave }: { candidate: Candidate; onSave: (grade: string | null) => void }) {
  const [value, setValue] = useState(candidate.actual_grade ?? "");
  const commit = () => {
    const next = value.trim() || null;
    if (next !== candidate.actual_grade) onSave(next);
  };
  return (
    <label className="flex items-center gap-1 text-[11px] text-content-muted">
      Actual
      <input
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
        inputMode="decimal"
        aria-label="Actual grade"
        className="input-field h-8 w-14 px-2 py-0 text-base md:text-xs"
      />
    </label>
  );
}
