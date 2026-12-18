import { notifyRetrainStarted, useRetrainJobs } from "@/hooks/useRetrainJobs";
import {
  getEstimatorModels,
  retrainEstimator,
  type EstimatorJob,
  type EstimatorModelMeta,
  type EstimatorModelsResponse,
} from "@/lib/api";
import { Brain, Loader2, Sparkles } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

function fmtWhen(iso?: string): string {
  if (!iso) return "never";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "never";
  const secs = Math.max(0, Math.round((Date.now() - then) / 1000));
  if (secs < 60) return "just now";
  if (secs < 3600) return `${Math.round(secs / 60)}m ago`;
  if (secs < 86400) return `${Math.round(secs / 3600)}h ago`;
  return `${Math.round(secs / 86400)}d ago`;
}

interface CardSpec {
  key: "condition" | "finish";
  title: string;
  blurb: string;
  metric: (m: EstimatorModelMeta) => string | null;
  countCol: (s: EstimatorModelsResponse["sessions"][number]) => number;
  countLabel: string;
}

const SPECS: CardSpec[] = [
  {
    key: "condition",
    title: "Condition (back wear)",
    blurb: "Learns worn vs clean from your back-scan grades (NM / LP / MP / HP).",
    metric: (m) => (m.cv_auc != null ? `AUC ${m.cv_auc.toFixed(2)}` : null),
    countCol: (s) => s.n_condition,
    countLabel: "graded backs",
  },
  {
    key: "finish",
    title: "Finish (holo / reverse holo)",
    blurb: "Learns foiled vs matte bodies from your finish grades, on top of the curated set.",
    metric: (m) => (m.cv_acc != null ? `acc ${(m.cv_acc * 100).toFixed(0)}%` : null),
    countCol: (s) => s.n_finish,
    countLabel: "graded fronts",
  },
];

// Last models payload, kept across mounts so reopening the training modal
// renders immediately (stale) while the fresh fetch replaces it.
let cachedModels: EstimatorModelsResponse | null = null;

export default function ModelTrainingPanel() {
  const [data, setData] = useState<EstimatorModelsResponse | null>(cachedModels);
  const [error, setError] = useState<string | null>(null);
  // Optimistic per-model flag so the button flips to "Training…" the instant
  // it is clicked, before the start request and first status poll round-trip.
  const [pending, setPending] = useState<{ condition?: boolean; finish?: boolean }>({});
  const jobs = useRetrainJobs();
  const prevStatusRef = useRef<{ condition: string; finish: string } | null>(null);

  const load = useCallback(async () => {
    try {
      const fresh = await getEstimatorModels();
      cachedModels = fresh;
      setData(fresh);
      setError(null);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to load model status");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // The live poll covers job state; the heavy models/sessions payload only
  // needs a refetch when a job finishes (to pick up fresh model metadata).
  useEffect(() => {
    if (!jobs) return;
    const prev = prevStatusRef.current;
    if (prev) {
      for (const key of ["condition", "finish"] as const) {
        if (jobs[key].status === "running" && pending[key]) {
          setPending((p) => ({ ...p, [key]: false }));
        }
        if (prev[key] === "running" && jobs[key].status !== "running") {
          load();
        }
      }
    }
    prevStatusRef.current = { condition: jobs.condition.status, finish: jobs.finish.status };
  }, [jobs, pending, load]);

  const retrain = async (model: "condition" | "finish") => {
    setPending((p) => ({ ...p, [model]: true }));
    try {
      await retrainEstimator(model);
      notifyRetrainStarted();
    } catch (e: unknown) {
      setPending((p) => ({ ...p, [model]: false }));
      setError(e instanceof Error ? e.message : "Failed to start retrain");
    }
  };

  if (!data) {
    return (
      <div className="rounded-lg border border-border bg-inset p-4">
        <div className="flex items-center gap-2 text-sm text-content-muted">
          <Loader2 size={14} className="animate-spin" /> Loading models…
        </div>
      </div>
    );
  }

  const totalCards = data.sessions.reduce((n, s) => n + s.n_cards, 0);

  return (
    <div className="space-y-2 rounded-lg border border-border bg-inset p-4">
      <div className="flex items-center gap-2">
        <Brain size={15} className="text-content-secondary" />
        <p className="text-sm font-medium text-content-primary">Model Training</p>
      </div>
      <p className="text-xs text-content-muted">
        Retrain the scan suggesters from your own grades. As you correct condition and finish in review, retraining
        teaches the models your calls — nothing here changes a listing.
      </p>

      {SPECS.map((spec) => {
        const meta = data.models[spec.key];
        const job: EstimatorJob = jobs?.[spec.key] ?? data.jobs[spec.key];
        const isRunning = job.status === "running" || Boolean(pending[spec.key]);
        const pct = job.status === "running" ? Math.round(job.progress * 100) : 0;
        const labeled = data.sessions.reduce((n, s) => n + spec.countCol(s), 0);
        const metric = spec.metric(meta);
        return (
          <div key={spec.key} className="rounded-md border border-border/70 bg-surface/40 p-3">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-sm font-medium text-content-primary">{spec.title}</p>
                <p className="mt-0.5 text-xs text-content-muted">{spec.blurb}</p>
                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-content-muted">
                  {meta.exists ? (
                    <>
                      {metric && <span className="text-emerald-400">{metric}</span>}
                      {meta.n_train != null && <span>{meta.n_train} cards</span>}
                      <span>trained {fmtWhen(meta.trained_at ?? meta.mtime)}</span>
                    </>
                  ) : (
                    <span className="text-amber-400">not trained yet</span>
                  )}
                  <span>
                    · {labeled} {spec.countLabel} available
                  </span>
                </div>
                {job.status === "done" && job.result && (
                  <p className="mt-1 text-xs text-emerald-400">Retrained: {formatResult(spec.key, job.result)}</p>
                )}
                {job.status === "error" && <p className="mt-1 text-xs text-red-400">Retrain failed: {job.error}</p>}
              </div>
              <button
                onClick={() => retrain(spec.key)}
                disabled={isRunning}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-border bg-surface px-3 py-1.5 text-xs font-medium text-content-primary transition-colors hover:bg-surface/70 disabled:opacity-50"
              >
                {isRunning ? (
                  <>
                    <Loader2 size={12} className="animate-spin" />
                    {job.status === "running" ? `Training… ${pct}%` : "Training…"}
                  </>
                ) : (
                  <>
                    <Sparkles size={12} /> Retrain
                  </>
                )}
              </button>
            </div>
            {isRunning && (
              <div className="mt-2.5">
                <div className="h-1 w-full overflow-hidden rounded-full bg-elevated">
                  <div
                    className="h-full rounded-full bg-emerald-500 transition-[width] duration-700 ease-out"
                    style={{ width: `${Math.max(2, pct)}%` }}
                  />
                </div>
                {job.stage && <p className="mt-1 text-[10px] text-content-faint">{job.stage}</p>}
              </div>
            )}
          </div>
        );
      })}

      <p className="pt-0.5 text-xs text-content-muted">
        Training data: {data.sessions.length} cached session{data.sessions.length === 1 ? "" : "s"} ({totalCards}{" "}
        cards).
        {data.sessions.length === 0 && " Scan a batch so its raw images are cached, then grade cards to build labels."}
      </p>
      {error && <p className="text-xs text-red-400">{error}</p>}
    </div>
  );
}

function formatResult(model: "condition" | "finish", r: Record<string, unknown>): string {
  if (model === "condition") {
    return `AUC ${num(r.cv_auc)}, ${num(r.n_worn)} worn / ${num(r.n_clean)} clean, recall ${num(r.recall)}, ${num(r.n_corrections)} corrections upweighted`;
  }
  return `acc ${pct(r.cv_acc)}, ${num(r.n_train)} cards (${num(r.n_session)} from your grades, ${num(r.n_corrections)} corrections upweighted)`;
}

function num(v: unknown): string {
  return typeof v === "number" ? String(v) : "—";
}
function pct(v: unknown): string {
  return typeof v === "number" ? `${(v * 100).toFixed(0)}%` : "—";
}
