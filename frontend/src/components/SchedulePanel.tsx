import NumberInput from "@/components/ui/NumberInput";
import { toDatetimeLocalValue } from "@/lib/format";
import { Calendar, Check, Clock, Trash2, X } from "lucide-react";
import { useMemo, useState } from "react";

type IntervalUnit = "minutes" | "hours" | "days";

function roundToNext15(date: Date): Date {
  const d = new Date(date);
  const mins = d.getMinutes();
  const remainder = mins % 15;
  if (remainder !== 0) d.setMinutes(mins + (15 - remainder), 0, 0);
  else d.setSeconds(0, 0);
  return d;
}

export default function SchedulePanel({
  targetCardIds,
  selectedCount,
  totalCount,
  lastPublishedTime,
  onApply,
  onClear,
  onClose,
}: {
  targetCardIds: string[];
  selectedCount: number;
  totalCount: number;
  lastPublishedTime?: string;
  onApply: (startTime: string, intervalMinutes: number, cardIds: string[]) => void;
  onClear: (cardIds: string[]) => void;
  onClose: () => void;
}) {
  const defaultStart = useMemo(() => toDatetimeLocalValue(roundToNext15(new Date())), []);
  const [startTime, setStartTime] = useState(defaultStart);
  const [intervalValue, setIntervalValue] = useState<number | "" | undefined>(5);
  const [intervalUnit, setIntervalUnit] = useState<IntervalUnit>("minutes");

  const effectiveInterval = typeof intervalValue === "number" ? intervalValue : 5;
  const intervalMinutes = useMemo(() => {
    switch (intervalUnit) {
      case "minutes":
        return effectiveInterval;
      case "hours":
        return effectiveInterval * 60;
      case "days":
        return effectiveInterval * 1440;
    }
  }, [effectiveInterval, intervalUnit]);

  const scope = selectedCount > 0 ? `${selectedCount} selected` : `all ${totalCount}`;
  const count = targetCardIds.length;

  const lastTime = useMemo(() => {
    if (count === 0 || !startTime) return null;
    const startMs = new Date(startTime).getTime();
    const endMs = startMs + (count - 1) * intervalMinutes * 60_000;
    return new Date(endMs);
  }, [startTime, count, intervalMinutes]);

  const handleApply = () => {
    if (!startTime) return;
    onApply(new Date(startTime).toISOString(), intervalMinutes, targetCardIds);
  };

  return (
    <div className="rounded-xl border border-overlay/[0.07] bg-overlay/[0.03] shadow-elevated backdrop-blur-md">
      <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
        <div className="flex items-center gap-2">
          <Calendar size={14} className="text-accent" />
          <span className="text-sm font-semibold text-content-primary">Schedule eBay Uploads</span>
          <span className="rounded-full bg-accent/10 px-2 py-0.5 text-[10px] font-medium text-accent">{scope}</span>
        </div>
        <button
          onClick={onClose}
          className="rounded p-1 text-content-muted transition-colors hover:bg-elevated hover:text-content-secondary"
        >
          <X size={14} />
        </button>
      </div>

      <div className="px-4 py-3">
        <div className="flex flex-wrap items-end gap-3">
          {/* Start Date/Time */}
          <div className="flex flex-col gap-1">
            <label className="text-[10px] font-medium text-content-muted">Start Date & Time</label>
            <input
              type="datetime-local"
              value={startTime}
              onChange={(e) => setStartTime(e.target.value)}
              className="input-field py-1.5 text-sm"
            />
            {lastPublishedTime && (
              <button
                type="button"
                onClick={() => setStartTime(toDatetimeLocalValue(new Date(lastPublishedTime)))}
                className="mt-1 inline-flex items-center gap-1 rounded-full bg-green-500/10 px-2 py-0.5 text-[10px] font-medium text-green-400 transition-colors hover:bg-green-500/20"
                title="Click to use as start time"
              >
                Last published:{" "}
                {new Date(lastPublishedTime).toLocaleString([], {
                  month: "short",
                  day: "numeric",
                  hour: "numeric",
                  minute: "2-digit",
                })}
              </button>
            )}
          </div>

          {/* Interval */}
          <div className="flex flex-col gap-1">
            <label className="text-[10px] font-medium text-content-muted">Interval Between Listings</label>
            <div className="flex items-center gap-1.5">
              <NumberInput
                value={intervalValue}
                onChange={(val) => setIntervalValue(val ?? "")}
                step={1}
                min={1}
                placeholder="5"
                className="w-20"
              />
              <select
                value={intervalUnit}
                onChange={(e) => setIntervalUnit(e.target.value as IntervalUnit)}
                className="select-field py-1.5 text-sm"
              >
                <option value="minutes">minutes</option>
                <option value="hours">hours</option>
                <option value="days">days</option>
              </select>
            </div>
          </div>

          {/* Actions */}
          <div className="flex items-center gap-2">
            <button
              onClick={handleApply}
              disabled={!startTime || count === 0}
              className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-accent/80 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Check size={13} />
              Apply to {scope}
            </button>
            <button
              onClick={() => onClear(targetCardIds)}
              disabled={count === 0}
              className="hover:bg-hover inline-flex items-center gap-1.5 rounded-lg border border-border-input bg-elevated px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Trash2 size={12} />
              Clear
            </button>
          </div>
        </div>

        {/* Preview of schedule range */}
        <div className="mt-2.5 flex items-center gap-1.5 text-[11px] text-content-tertiary">
          <Clock size={11} />
          {count === 0 ? (
            <span>No cards to schedule</span>
          ) : count === 1 ? (
            <span>
              1 listing at{" "}
              <span className="font-medium text-content-secondary">
                {startTime
                  ? new Date(startTime).toLocaleString([], {
                      month: "short",
                      day: "numeric",
                      hour: "numeric",
                      minute: "2-digit",
                    })
                  : "—"}
              </span>
            </span>
          ) : (
            <span>
              {count} listings from{" "}
              <span className="font-medium text-content-secondary">
                {startTime
                  ? new Date(startTime).toLocaleString([], {
                      month: "short",
                      day: "numeric",
                      hour: "numeric",
                      minute: "2-digit",
                    })
                  : "—"}
              </span>{" "}
              to{" "}
              <span className="font-medium text-content-secondary">
                {lastTime
                  ? lastTime.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
                  : "—"}
              </span>{" "}
              ({effectiveInterval} {intervalUnit} apart)
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
