import { OverlayPicker } from "@/components/OverlayPicker";
import { ThemePicker } from "@/components/ThemePicker";
import { UserSection } from "@/components/UserSection";
import { useAppInfo } from "@/hooks/useAppInfo";
import { useNavigationGuard } from "@/hooks/useNavigationGuard";
import { useNotificationCount } from "@/hooks/useNotificationCount";
import { APP_VERSION } from "@/lib/constants";
import { visibleForMode, type DevGated } from "@/lib/devMode";
import {
  Bell,
  Boxes,
  ChevronRight,
  CircleDollarSign,
  Clock,
  Combine,
  Crown,
  Globe,
  HeartPulse,
  Microscope,
  Printer,
  Recycle,
  Settings,
  Store,
  TrendingUp,
  Umbrella,
  Upload as UploadIcon,
} from "lucide-react";
import { Link } from "react-router-dom";

/**
 * Everything that isn't one of the four phone jobs.
 *
 * This replaces the hamburger drawer. A drawer hid these behind a tap on the
 * least reachable corner of the screen and still only exposed the seven
 * top-level routes — the deeper destinations (Aspect Audit, Churn, Set
 * Coverage) were another horizontal tab strip away, off-screen. A plain
 * scrolling list of real destinations is both cheaper to reach and complete.
 */
interface MoreItem extends DevGated {
  to: string;
  icon: typeof Boxes;
  label: string;
  hint: string;
  badge?: "notifications";
}

interface MoreSection {
  label: string;
  items: MoreItem[];
}

const SECTIONS: MoreSection[] = [
  {
    label: "Scanning",
    items: [
      { to: "/", icon: UploadIcon, label: "New scan session", hint: "Upload or drop card scans" },
      { to: "/sessions", icon: Clock, label: "Session history", hint: "Browse and reopen past sessions" },
      { to: "/print-label", icon: Printer, label: "Print a label", hint: "Send any PDF to the label printer" },
      {
        to: "/grader",
        icon: Microscope,
        label: "Virtual Grader",
        hint: "Pre-grade cards & find PSA 9 regrades",
      },
    ],
  },
  {
    label: "eBay",
    items: [
      { to: "/inventory?tab=local", icon: Boxes, label: "Local inventory", hint: "Everything you hold, by location" },
      { to: "/inventory?tab=ebay", icon: Store, label: "eBay listings", hint: "Active listings synced from eBay" },
      {
        to: "/inventory?tab=listing-credits",
        icon: CircleDollarSign,
        label: "Listing credits",
        hint: "Monthly usage, fee guard and relist queue",
        devOnly: true,
      },
      {
        to: "/inventory?tab=listing-health",
        icon: HeartPulse,
        label: "Listing health",
        hint: "Refresher, aspect and price audits",
      },
      {
        to: "/inventory?tab=performance",
        icon: TrendingUp,
        label: "Performance",
        hint: "Traffic, conversion and ad health",
      },
      {
        to: "/inventory?tab=combine",
        icon: Combine,
        label: "Combine duplicates",
        hint: "Merge listings of the same card",
      },
      {
        to: "/inventory?tab=claims",
        icon: Umbrella,
        label: "ShipCover claims",
        hint: "Recover on lost packages",
        devOnly: true,
      },
    ],
  },
  {
    label: "Other marketplaces",
    items: [
      {
        to: "/tcgplayer?tab=inventory",
        icon: Boxes,
        label: "TCGplayer inventory",
        hint: "SKUs, quantities and pricing",
      },
      { to: "/tcgplayer?tab=churn", icon: Recycle, label: "TCGplayer churn", hint: "Sections that aren't moving" },
      { to: "/cardkingdom", icon: Crown, label: "Card Kingdom buylist", hint: "Queued Magic cards for one order" },
      { to: "/channels", icon: Globe, label: "Channels", hint: "Cross-marketplace sync and oversells" },
    ],
  },
  {
    label: "App",
    items: [
      {
        to: "/notifications",
        icon: Bell,
        label: "Notifications",
        hint: "Alerts and device push settings",
        badge: "notifications",
        devOnly: true,
      },
      { to: "/settings", icon: Settings, label: "Settings", hint: "Listing defaults, pricing, policies" },
    ],
  },
];

export default function MorePage() {
  const { hasActiveBlocker, requestNavigation } = useNavigationGuard();
  const { devMode } = useAppInfo();
  const notificationCount = useNotificationCount(devMode);
  const sections = SECTIONS.map((section) => ({ ...section, items: visibleForMode(section.items, devMode) })).filter(
    (section) => section.items.length > 0
  );

  return (
    <div className="mx-auto max-w-3xl px-3 py-3 md:px-6 md:py-6">
      <h1 className="mb-4 hidden text-xl font-bold tracking-tight text-content-primary md:block">More</h1>

      <div className="space-y-5">
        {sections.map((section) => (
          <div key={section.label}>
            <p className="px-1 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-content-tertiary">
              {section.label}
            </p>
            <div className="overflow-hidden rounded-xl border border-overlay/[0.07] bg-surface">
              {section.items.map(({ to, icon: Icon, label, hint, badge }, i) => (
                <Link
                  key={to}
                  to={to}
                  onClick={(e) => {
                    if (hasActiveBlocker()) {
                      e.preventDefault();
                      requestNavigation(to);
                    }
                  }}
                  className={`flex min-h-[3.5rem] items-center gap-3 px-3.5 py-2.5 transition-colors active:bg-overlay/[0.06] ${
                    i > 0 ? "border-t border-overlay/[0.05]" : ""
                  }`}
                >
                  <Icon size={19} className="flex-shrink-0 text-content-muted" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[15px] font-medium text-content-primary">{label}</span>
                    <span className="block truncate text-xs text-content-muted">{hint}</span>
                  </span>
                  {badge === "notifications" && notificationCount > 0 && (
                    <span className="min-w-[1.25rem] rounded-full bg-amber-500 px-1.5 text-center text-[10px] font-bold leading-5 text-black">
                      {notificationCount > 99 ? "99+" : notificationCount}
                    </span>
                  )}
                  <ChevronRight size={17} className="flex-shrink-0 text-content-faint" />
                </Link>
              ))}
            </div>
          </div>
        ))}

        <div className="rounded-xl border border-overlay/[0.07] bg-surface px-3 py-2.5">
          <UserSection />
          <div className="mt-1 flex items-center justify-between">
            <OverlayPicker />
            <p className="text-xs text-content-faint">v{APP_VERSION}</p>
          </div>
          <ThemePicker />
        </div>
      </div>
    </div>
  );
}
