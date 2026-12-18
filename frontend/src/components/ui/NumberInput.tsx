import { useCallback, useRef, useState, type KeyboardEvent } from "react";

export interface NumberInputProps {
  value: number | "" | undefined;
  onChange: (value: number | undefined) => void;
  min?: number;
  max?: number;
  step?: number;
  placeholder?: string;
  className?: string;
  prefix?: string;
  disabled?: boolean;
}

export default function NumberInput({
  value,
  onChange,
  min,
  max,
  step = 1,
  placeholder,
  className = "",
  prefix,
  disabled = false,
}: NumberInputProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [localValue, setLocalValue] = useState<string | null>(null);

  const displayValue = localValue !== null ? localValue : value === "" || value === undefined ? "" : String(value);

  const clamp = useCallback(
    (n: number) => {
      let v = n;
      if (min !== undefined) v = Math.max(min, v);
      if (max !== undefined) v = Math.min(max, v);
      return v;
    },
    [min, max]
  );

  const commit = useCallback(
    (raw: string) => {
      setLocalValue(null);
      if (raw.trim() === "") {
        onChange(undefined);
        return;
      }
      const parsed = parseFloat(raw);
      if (isNaN(parsed)) {
        onChange(undefined);
        return;
      }
      const decimals = String(step).split(".")[1]?.length ?? 0;
      const rounded = parseFloat(clamp(parsed).toFixed(decimals));
      onChange(rounded);
    },
    [onChange, clamp, step]
  );

  const nudge = useCallback(
    (direction: 1 | -1) => {
      const current = value === "" || value === undefined ? 0 : value;
      const decimals = String(step).split(".")[1]?.length ?? 0;
      const next = parseFloat((current + step * direction).toFixed(decimals));
      onChange(clamp(next));
      setLocalValue(null);
    },
    [value, step, onChange, clamp]
  );

  const handleKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowUp") {
      e.preventDefault();
      nudge(1);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      nudge(-1);
    } else if (e.key === "Enter") {
      commit((e.target as HTMLInputElement).value);
      inputRef.current?.blur();
    }
  };

  return (
    <div className={`relative flex items-center ${className}`}>
      {prefix && <span className="pointer-events-none absolute left-3 text-sm text-content-muted">{prefix}</span>}
      <input
        ref={inputRef}
        type="text"
        inputMode="decimal"
        value={displayValue}
        onChange={(e) => {
          const raw = e.target.value;
          if (raw === "" || raw === "-" || /^-?\d*\.?\d*$/.test(raw)) {
            setLocalValue(raw);
            const parsed = parseFloat(raw);
            onChange(isNaN(parsed) ? undefined : parsed);
          }
        }}
        onBlur={(e) => commit(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={placeholder}
        disabled={disabled}
        className={`input-field w-full ${prefix ? "pl-7" : ""}`}
      />
    </div>
  );
}
