import { useClickOutside } from "@/hooks/useClickOutside";
import { Check } from "lucide-react";
import { useCallback, useRef, useState } from "react";

export interface DropdownPickerItem {
  id: string;
  label: string;
  icon?: React.ReactNode;
}

export function DropdownPicker<T extends DropdownPickerItem>({
  items,
  selectedId,
  onSelect,
  triggerIcon,
  triggerLabel,
  title,
  width = "w-64",
  defaultOption,
}: {
  items: T[];
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  triggerIcon: React.ReactNode;
  triggerLabel: string;
  title?: string;
  width?: string;
  defaultOption?: { label: string; icon: React.ReactNode };
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useClickOutside(
    ref,
    useCallback(() => setOpen(false), [])
  );

  const pick = (id: string | null) => {
    onSelect(id);
    setOpen(false);
  };

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen(!open)}
        className="flex items-center gap-2 rounded-lg p-1.5 transition-colors hover:bg-elevated"
        title={title}
      >
        {triggerIcon}
        <span className="text-xs text-content-secondary">{triggerLabel}</span>
      </button>

      {open && (
        <div
          className={`absolute bottom-full left-0 z-50 mb-2 ${width} rounded-xl border border-overlay/[0.08] bg-surface/95 p-1.5 shadow-dropdown backdrop-blur-xl`}
        >
          {defaultOption && (
            <>
              <button
                onClick={() => pick(null)}
                className={`flex w-full items-center gap-3 rounded-md px-3 py-2 text-sm transition-colors ${
                  !selectedId
                    ? "bg-accent/10 text-accent"
                    : "text-content-secondary hover:bg-elevated hover:text-content-primary"
                }`}
              >
                {defaultOption.icon}
                <span className="flex-1 text-left font-medium">{defaultOption.label}</span>
                {!selectedId && <Check size={14} />}
              </button>
              <div className="my-1.5 h-px bg-border" />
            </>
          )}

          <div className="grid grid-cols-2 gap-1">
            {items.map((item) => (
              <button
                key={item.id}
                onClick={() => pick(item.id)}
                className={`flex items-center gap-2 rounded-md px-2.5 py-1.5 text-sm transition-colors ${
                  selectedId === item.id
                    ? "bg-accent/10 text-accent"
                    : "text-content-secondary hover:bg-elevated hover:text-content-primary"
                }`}
              >
                {item.icon}
                <span className="flex-1 text-left text-xs font-medium">{item.label}</span>
                {selectedId === item.id && <Check size={12} />}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
