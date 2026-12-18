import { CheckCircle2, ChevronRight } from "lucide-react";

export type UploadStep = "settings" | "upload" | "results";

export const STEPS = [
  { key: "settings" as const, label: "Configure", number: 1 },
  { key: "upload" as const, label: "Upload", number: 2 },
  { key: "results" as const, label: "Results", number: 3 },
];

interface StepIndicatorProps {
  effectiveStep: UploadStep;
  isProcessing: boolean;
  hasCards: boolean;
  onNavigateToStep: (step: UploadStep) => void;
}

export default function StepIndicator({ effectiveStep, isProcessing, hasCards, onNavigateToStep }: StepIndicatorProps) {
  const stepIndex = STEPS.findIndex((s) => s.key === effectiveStep);

  return (
    <div className="mb-5 flex min-w-0 items-center justify-center gap-1 md:mb-8 md:gap-2">
      {STEPS.map((s, i) => {
        const isCompleted = i < stepIndex;
        const isCurrent = s.key === effectiveStep;
        const canClick = s.key === "settings" && effectiveStep !== "settings" && !isProcessing && !hasCards;

        return (
          <div key={s.key} className="flex items-center gap-2">
            {i > 0 && <ChevronRight size={14} className={i <= stepIndex ? "text-accent" : "text-content-faint/40"} />}
            <button
              onClick={() => canClick && onNavigateToStep(s.key)}
              disabled={!canClick}
              className={`flex items-center gap-2 rounded-full px-3 py-1.5 text-sm font-medium transition-all ${
                isCurrent ? "bg-accent/10 text-accent" : isCompleted ? "text-accent/70" : "text-content-faint"
              } ${canClick ? "cursor-pointer hover:bg-accent/5" : "cursor-default"}`}
            >
              <span
                className={`flex h-5 w-5 items-center justify-center rounded-full text-xs font-bold ${
                  isCurrent
                    ? "bg-accent text-white"
                    : isCompleted
                      ? "bg-accent/20 text-accent"
                      : "bg-elevated text-content-faint"
                }`}
              >
                {isCompleted ? <CheckCircle2 size={12} /> : s.number}
              </span>
              {s.label}
            </button>
          </div>
        );
      })}
    </div>
  );
}
