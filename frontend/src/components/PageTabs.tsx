import { Sheet, SheetRow } from "@/components/ui/Sheet";
import { useIsMobile } from "@/hooks/useIsMobile";
import type { DevGated } from "@/lib/devMode";
import type { LucideIcon } from "lucide-react";
import { ChevronDown } from "lucide-react";
import { useState, type ReactNode } from "react";

export interface PageTabItem<K extends string = string> extends DevGated {
  key: K;
  label: string;
  icon: LucideIcon;
  /** Optional count pill or status dot rendered after the label. */
  badge?: ReactNode;
}

interface PageTabsProps<K extends string> {
  tabs: PageTabItem<K>[];
  active: K;
  onChange: (key: K) => void;
  /** Classes applied to the active tab; lets pages theme the highlight. */
  activeClass?: string;
}

/**
 * Shared page-level tab bar: icon + label pills in a subtle track, scrollable
 * when they overflow. Used by the Inventory and TCGplayer pages.
 *
 * On a phone it isn't a strip at all. Inventory's seven tabs need 817px of
 * track in a 364px window, so four of them sat off-screen behind a horizontal
 * scroll with no scrollbar and no edge cue — invisible unless you happened to
 * swipe the right part of the page. The same tabs as a labelled sheet are one
 * tap away and all of them are visible at once.
 */
export function PageTabs<K extends string>({
  tabs,
  active,
  onChange,
  activeClass = "bg-accent/15 text-accent",
}: PageTabsProps<K>) {
  const isMobile = useIsMobile();
  const [open, setOpen] = useState(false);
  const current = tabs.find((t) => t.key === active) ?? tabs[0];

  if (isMobile) {
    const CurrentIcon = current?.icon;
    return (
      <>
        <button
          onClick={() => setOpen(true)}
          aria-haspopup="dialog"
          className={`flex min-h-10 w-full items-center gap-2 rounded-xl border border-overlay/[0.06] px-3 text-sm font-semibold ${activeClass}`}
        >
          {CurrentIcon && <CurrentIcon size={16} />}
          <span className="min-w-0 flex-1 truncate text-left">{current?.label}</span>
          {current?.badge}
          <ChevronDown size={16} className="opacity-70" />
        </button>
        <Sheet open={open} onClose={() => setOpen(false)} title="Sections">
          {tabs.map(({ key, label, icon, badge }) => (
            <SheetRow
              key={key}
              icon={icon}
              label={label}
              hint={badge}
              active={key === active}
              onClick={() => {
                onChange(key);
                setOpen(false);
              }}
            />
          ))}
        </Sheet>
      </>
    );
  }

  return (
    <div
      role="tablist"
      className="scrollbar-none flex w-fit max-w-full gap-0.5 overflow-x-auto rounded-xl border border-overlay/[0.06] bg-overlay/[0.02] p-1"
    >
      {tabs.map(({ key, label, icon: Icon, badge }) => {
        const isActive = key === active;
        return (
          <button
            key={key}
            role="tab"
            aria-selected={isActive}
            onClick={() => onChange(key)}
            className={`flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-2.5 text-sm font-medium transition-all duration-150 md:py-1.5 ${
              isActive
                ? `${activeClass} shadow-sm`
                : "text-content-tertiary hover:bg-overlay/[0.05] hover:text-content-primary"
            }`}
          >
            <Icon size={14} className={isActive ? "" : "opacity-70"} />
            {label}
            {badge}
          </button>
        );
      })}
    </div>
  );
}
