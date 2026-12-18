import { listUploadSessions } from "@/lib/api";
import { Sparkles } from "lucide-react";
import { useEffect, useState } from "react";

const STEPS = [
  "Choose the game and language of the cards below.",
  "Drop in your card scans or photos — one image per card side.",
  "Check the matches and prices, then list on eBay or export a CSV.",
];

export function FirstScanHint() {
  const [firstTime, setFirstTime] = useState(false);

  useEffect(() => {
    let cancelled = false;
    listUploadSessions(0, 1)
      .then((data) => {
        if (!cancelled) setFirstTime(data.sessions.length === 0);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  if (!firstTime) return null;

  return (
    <div className="mb-5 rounded-xl border border-accent/20 bg-accent/[0.06] p-4">
      <p className="flex items-center gap-2 text-sm font-semibold text-content-primary">
        <Sparkles size={15} className="text-accent" />
        Your first scan
      </p>
      <ol className="mt-2 space-y-1 text-sm text-content-secondary">
        {STEPS.map((step, i) => (
          <li key={step} className="flex gap-2">
            <span className="font-semibold text-accent">{i + 1}.</span>
            {step}
          </li>
        ))}
      </ol>
    </div>
  );
}
