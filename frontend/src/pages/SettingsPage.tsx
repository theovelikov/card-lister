import { useAppState } from "@/hooks/useAppState";
import type { EbayExportSettings } from "@/types";
import { AppWindow, Briefcase, Check, DollarSign, Link2, Package, Tag } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";

const TABS: { path: string; label: string; icon: typeof Tag }[] = [
  { path: "listings", label: "Listings", icon: Tag },
  { path: "pricing", label: "Pricing", icon: DollarSign },
  { path: "policies", label: "Business Policies", icon: Briefcase },
  { path: "storage", label: "Storage", icon: Package },
  { path: "ebay", label: "eBay Account", icon: Link2 },
  { path: "app", label: "App", icon: AppWindow },
];

export type SettingsOutletContext = {
  s: EbayExportSettings;
  update: (u: Partial<EbayExportSettings>) => void;
};

export default function SettingsPage() {
  const { state, dispatch } = useAppState();
  const [showSaveToast, setShowSaveToast] = useState(false);
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const prevSettingsRef = useRef(state.settings);
  const s = state.settings;

  const update = useCallback(
    (updates: Partial<EbayExportSettings>) => {
      dispatch({ type: "UPDATE_SETTINGS", settings: updates });
    },
    [dispatch]
  );

  useEffect(() => {
    if (prevSettingsRef.current === state.settings) return;
    prevSettingsRef.current = state.settings;
    setShowSaveToast(true);
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    toastTimerRef.current = setTimeout(() => setShowSaveToast(false), 1500);
  }, [state.settings]);

  const outletContext = useMemo<SettingsOutletContext>(() => ({ s, update }), [s, update]);

  return (
    <div className="mx-auto max-w-5xl px-3 py-4 md:px-6 md:py-8">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-content-primary">Settings</h1>
        <p className="mt-1 text-sm text-content-muted">
          Listing defaults, pricing, your eBay connection and app options.
        </p>
      </div>

      {/* Tabs */}
      <div className="scrollbar-none mb-4 grid grid-cols-3 gap-1 border-b border-border pb-px md:mb-6 md:flex md:overflow-x-auto">
        {TABS.map((tab) => {
          const Icon = tab.icon;
          return (
            <NavLink
              key={tab.path}
              to={`/settings/${tab.path}`}
              className={({ isActive }) =>
                `inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-t-md border-b-2 px-2 py-3 text-xs font-medium transition-colors md:justify-start md:px-3 md:py-2.5 md:text-sm ${
                  isActive
                    ? "border-accent text-accent"
                    : "border-transparent text-content-tertiary hover:border-content-faint hover:text-content-primary"
                }`
              }
            >
              <Icon size={15} className="shrink-0" />
              <span className="truncate">{tab.label}</span>
            </NavLink>
          );
        })}
      </div>

      {/* Tab content */}
      <div className="card-panel">
        <Outlet context={outletContext} />
      </div>

      {/* Auto-save toast */}
      <div
        className={`fixed bottom-6 right-6 flex items-center gap-2 rounded-lg border border-green-300 bg-green-50 px-4 py-2.5 text-sm text-green-700 shadow-elevated backdrop-blur transition-all duration-300 dark:border-green-800 dark:bg-green-950/90 dark:text-green-400 ${
          showSaveToast ? "translate-y-0 opacity-100" : "pointer-events-none translate-y-2 opacity-0"
        }`}
      >
        <Check size={14} />
        Settings saved
      </div>
    </div>
  );
}
