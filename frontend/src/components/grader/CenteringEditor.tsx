import { CardCanvas } from "@/components/grader/CardCanvas";
import { useHoldRepeat } from "@/hooks/useHoldRepeat";
import { useViewport } from "@/hooks/useViewport";
import { updateLines } from "@/lib/api";
import {
  CENTERING_LIMITS,
  centeringFromLines,
  centeringPassProb,
  centeringVerdict,
  formatRatio,
  isVertical,
  LINE_IDS,
  lineFocus,
  moveLine,
  RING_STROKE,
  sameLine,
  type CenteringVerdict,
  type Edge,
  type LineId,
  type Ring,
} from "@/lib/grader/centering";
import { apiErrorMessage } from "@/lib/grader/format";
import { imageToScreen, MAX_ZOOM, MIN_ZOOM } from "@/lib/grader/viewport";
import type { AnalysisResult, Lines, SideAnalysis, UpdateLinesBody } from "@/types/grader";
import {
  AlertTriangle,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Loader2,
  Minus,
  Plus,
  RotateCcw,
  SkipForward,
} from "lucide-react";
import { useEffect, useEffectEvent, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

const SAVE_DEBOUNCE_MS = 400;
/** Jumping to a line zooms this far, centred on it. */
const JUMP_ZOOM = 6;
const ZOOM_STEP = 1.5;
const PSA_CHIP_GRADES = [10, 9, 8] as const;
const VERDICT_CHIP: Record<CenteringVerdict, { className: string; mark: string }> = {
  pass: { className: "badge-green", mark: "✓" },
  borderline: { className: "badge-yellow", mark: "~" },
  fail: { className: "badge-red", mark: "✗" },
};

const EDGE_SHORT: Record<Edge, string> = { left: "L", top: "T", right: "R", bottom: "B" };
const RING_NAME: Record<Ring, string> = { outer: "Cut", inner: "Border" };

/** Arrow keys that nudge a vertical (left/right) or horizontal (top/bottom) line. */
const NUDGE_KEYS: Record<"vertical" | "horizontal", Partial<Record<string, 1 | -1>>> = {
  vertical: { ArrowLeft: -1, ArrowRight: 1 },
  horizontal: { ArrowUp: -1, ArrowDown: 1 },
};

const lineName = (id: LineId) => `${RING_NAME[id.ring]} ${id.edge}`;

/**
 * Centering editor for one side: the card cut (cyan) and the inside of the
 * printed border (magenta) as eight lines over a zoomable view of the
 * rectified image. Lines drag directly, or pick one with the edge chips (which
 * zoom onto it) and nudge it 1 image px at a time with the arrow buttons/keys.
 * Ratios and PSA chips (in the header) update live and edits are saved
 * (debounced) so the server re-grades and the page's odds follow.
 */
export function CenteringEditor({
  analysisId,
  side,
  onUpdated,
}: {
  analysisId: string;
  side: SideAnalysis;
  onUpdated: (result: AnalysisResult) => void;
}) {
  const { width, height } = side;
  // Local edits not yet confirmed by the server; null = show the server's lines.
  const [draft, setDraft] = useState<Lines | null>(null);
  const lines = draft ?? side.lines;
  const [selected, setSelected] = useState<LineId | null>(null);
  const [dragging, setDragging] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const saveSeq = useRef(0);
  const viewport = useViewport(width, height);

  /**
   * POST new lines (or a reset). Only the latest request's result is applied,
   * and the draft is cleared only if it's still the one that was sent.
   */
  const send = async (body: UpdateLinesBody, sent: Lines | null) => {
    const seq = ++saveSeq.current;
    setSaving(true);
    setError(null);
    try {
      const result = await updateLines(analysisId, body);
      if (seq !== saveSeq.current) return;
      setDraft((current) => (current === sent ? null : current));
      onUpdated(result);
    } catch (err) {
      if (seq === saveSeq.current) setError(apiErrorMessage(err));
    } finally {
      if (seq === saveSeq.current) setSaving(false);
    }
  };

  const saveDraft = useEffectEvent((next: Lines) =>
    send({ side: side.side, outer: next.outer, inner: next.inner }, next)
  );

  // Save a settled draft: once the drag ends, debounced across nudges.
  useEffect(() => {
    if (!draft || dragging) return;
    const timer = setTimeout(() => saveDraft(draft), SAVE_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [draft, dragging]);

  const resetToAuto = () => {
    setDraft(null);
    send({ side: side.side, reset: true }, null);
  };

  const move = (id: LineId, value: number) =>
    setDraft((current) => moveLine(current ?? side.lines, id, value, width, height));

  const nudge = (step: number) => {
    if (!selected) return;
    setDraft((current) => {
      const base = current ?? side.lines;
      return moveLine(base, selected, base[selected.ring][selected.edge] + step, width, height);
    });
  };

  /** Select a line, zoom onto it, and bring the card back on screen (the chips sit below it). */
  const jumpTo = (id: LineId) => {
    setSelected(id);
    viewport.focus(lineFocus(id, lines), Math.max(JUMP_ZOOM, viewport.view.zoom));
    viewport.frameRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };

  /**
   * Zoom with the buttons/keys, holding the selected line still when it's on
   * screen (so zooming in after a jump keeps the edge in view), else the centre.
   */
  const zoomStep = (factor: number) => {
    if (!selected) return viewport.zoomBy(factor);
    const { view, stage } = viewport;
    const frame = { x: stage.frameWidth, y: (stage.frameWidth * height) / width };
    const value = lines[selected.ring][selected.edge];
    const at = imageToScreen(view, stage, { x: value, y: value });
    const axis = isVertical(selected.edge) ? "x" : "y";
    if (at[axis] < 0 || at[axis] > frame[axis]) return viewport.zoomBy(factor);
    viewport.zoomBy(factor, { x: frame.x / 2, y: frame.y / 2, [axis]: at[axis] });
  };

  const nextLine = () => {
    const index = selected ? LINE_IDS.findIndex((id) => sameLine(selected, id)) : -1;
    jumpTo(LINE_IDS[(index + 1) % LINE_IDS.length]);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === "+" || e.key === "=") return zoomStep(ZOOM_STEP);
    if (e.key === "-") return zoomStep(1 / ZOOM_STEP);
    if (e.key === "0") return viewport.fit();
    if (!selected) return;
    const direction = NUDGE_KEYS[isVertical(selected.edge) ? "vertical" : "horizontal"][e.key];
    if (!direction) return;
    e.preventDefault();
    nudge(direction * (e.shiftKey ? 5 : 1));
  };

  const ratios = centeringFromLines(lines);
  const limits = CENTERING_LIMITS[side.side];
  const sideName = side.side === "front" ? "Front" : "Back";
  const { zoom } = viewport.view;

  return (
    <section className="card-panel min-w-0 space-y-3 p-3 md:p-4" onKeyDown={onKeyDown}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <h3 className="text-sm font-semibold text-content-primary">{sideName} centering</h3>
        <p className="font-mono text-xs tabular-nums text-content-primary">
          L/R {formatRatio(ratios.lr)} <span className="text-content-faint">·</span> T/B {formatRatio(ratios.tb)}
        </p>
        <div className="flex gap-1">
          {PSA_CHIP_GRADES.map((grade) => {
            const p = centeringPassProb(side.side, lines, side.centering.confidence, grade);
            const chip = VERDICT_CHIP[centeringVerdict(p)];
            const limit = `${limits[grade]}/${100 - limits[grade]}`;
            return (
              <span
                key={grade}
                title={`PSA ${grade} needs ${sideName.toLowerCase()} within ${limit} · ${Math.round(p * 100)}% after line error`}
                className={chip.className}
              >
                {grade} {chip.mark}
              </span>
            );
          })}
        </div>
        <div className="ml-auto flex items-center gap-1">
          {saving && <Loader2 size={14} className="animate-spin text-content-muted" aria-label="Saving" />}
          <button onClick={resetToAuto} disabled={saving} className="btn-ghost px-2 py-1 text-xs">
            <RotateCcw size={12} /> Reset to auto
          </button>
        </div>
      </div>

      {side.centering.confidence < 0.4 && !draft && (
        <Callout>
          Auto-detection wasn't confident — drag the magenta lines onto the inner edge of the printed border.
        </Callout>
      )}
      {Math.abs(side.centering.skew_deg) > 0.5 && (
        <Callout>
          Print is rotated {Math.abs(side.centering.skew_deg).toFixed(1)}° vs the cut — PSA judges the worst point.
        </Callout>
      )}

      <CardCanvas
        side={side}
        lines={lines}
        selected={selected}
        viewport={viewport}
        onSelect={setSelected}
        onMoveLine={move}
        onDraggingChange={setDragging}
      />

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div className="flex items-center gap-1" role="group" aria-label="Zoom">
          <IconButton label="Zoom out" disabled={zoom <= MIN_ZOOM} onClick={() => zoomStep(1 / ZOOM_STEP)}>
            <Minus size={14} />
          </IconButton>
          <span className="w-10 text-center font-mono text-xs tabular-nums text-content-secondary">
            {zoom.toFixed(1)}×
          </span>
          <IconButton label="Zoom in" disabled={zoom >= MAX_ZOOM} onClick={() => zoomStep(ZOOM_STEP)}>
            <Plus size={14} />
          </IconButton>
          <button
            onClick={viewport.fit}
            disabled={zoom <= MIN_ZOOM}
            className="btn-secondary touch-manipulation px-2.5 py-1.5 text-xs"
          >
            Fit
          </button>
        </div>
        <NudgeControls selected={selected} onNudge={nudge} onNext={nextLine} />
        <LinePicker selected={selected} onPick={jumpTo} />
      </div>

      <p className="text-[11px] text-content-faint">
        Pinch, ⌘/Ctrl+scroll or double-tap to zoom; drag off a line to pan. Pick an edge to jump to it, then nudge 1 px
        (arrow keys; Shift = 5 px).
      </p>
      {error && <p className="text-xs text-red-500">{error}</p>}
    </section>
  );
}

function IconButton({
  label,
  disabled,
  onClick,
  children,
}: {
  label: string;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      className="btn-secondary touch-manipulation px-2 py-1.5"
    >
      {children}
    </button>
  );
}

/** Press-and-hold nudge arrows for the selected line (◀ ▶ or ▲ ▼ to match its axis), plus "next line". */
function NudgeControls({
  selected,
  onNudge,
  onNext,
}: {
  selected: LineId | null;
  onNudge: (step: number) => void;
  onNext: () => void;
}) {
  const vertical = selected ? isVertical(selected.edge) : true;
  const back = useHoldRepeat(() => onNudge(-1));
  const forward = useHoldRepeat(() => onNudge(1));
  const [BackIcon, ForwardIcon] = vertical ? [ChevronLeft, ChevronRight] : [ChevronUp, ChevronDown];
  const axis = vertical ? ["left", "right"] : ["up", "down"];
  const nudgeClass = "btn-secondary touch-manipulation select-none px-2.5 py-1.5";

  return (
    <div className="flex items-center gap-1" role="group" aria-label="Nudge selected line">
      <button
        {...back}
        disabled={!selected}
        aria-label={`Nudge ${axis[0]} 1 px`}
        className={nudgeClass}
        style={selected ? { borderColor: RING_STROKE[selected.ring] } : undefined}
      >
        <BackIcon size={16} />
      </button>
      <button
        {...forward}
        disabled={!selected}
        aria-label={`Nudge ${axis[1]} 1 px`}
        className={nudgeClass}
        style={selected ? { borderColor: RING_STROKE[selected.ring] } : undefined}
      >
        <ForwardIcon size={16} />
      </button>
      <button onClick={onNext} className="btn-secondary touch-manipulation px-2.5 py-1.5 text-xs">
        <SkipForward size={14} /> Next line
      </button>
    </div>
  );
}

/**
 * Jump-to-line chips: one row per ring (cut, border), one column per side.
 * Picking one selects the line and zooms onto it.
 */
function LinePicker({ selected, onPick }: { selected: LineId | null; onPick: (id: LineId) => void }) {
  const rings: readonly Ring[] = ["outer", "inner"];
  const edges: readonly Edge[] = ["left", "top", "right", "bottom"];
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
      <p className="text-xs text-content-muted">
        {selected ? (
          <>
            Editing <span className="font-medium text-content-primary">{lineName(selected)}</span>
          </>
        ) : (
          "Jump to a line:"
        )}
      </p>
      <div className="grid grid-cols-[auto_repeat(4,2.5rem)] items-center gap-1">
        {rings.map((ring) => (
          <div key={ring} className="contents">
            <span className="flex items-center gap-1 pr-1 text-[11px] text-content-muted">
              <span className="h-2.5 w-0.5 rounded-full" style={{ background: RING_STROKE[ring] }} />
              {RING_NAME[ring]}
            </span>
            {edges.map((edge) => {
              const id = { ring, edge };
              const active = sameLine(selected, id);
              return (
                <button
                  key={edge}
                  onClick={() => onPick(id)}
                  aria-pressed={active}
                  aria-label={`Jump to ${lineName(id)} line`}
                  className="touch-manipulation rounded-md border py-1 text-xs font-semibold transition-colors"
                  style={{
                    borderColor: RING_STROKE[ring],
                    background: active ? RING_STROKE[ring] : "transparent",
                    color: active ? "#000" : undefined,
                  }}
                >
                  {EDGE_SHORT[edge]}
                </button>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

function Callout({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
      <AlertTriangle size={14} className="mt-px flex-shrink-0" />
      <span>{children}</span>
    </p>
  );
}
