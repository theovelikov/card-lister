import { EbayIcon, TcgplayerIcon } from "@/components/icons/BrandIcons";
import { useAppInfo } from "@/hooks/useAppInfo";
import { useNavigationGuard } from "@/hooks/useNavigationGuard";
import { useNotificationCount } from "@/hooks/useNotificationCount";
import { visibleForMode, type DevGated } from "@/lib/devMode";
import { RestockPage } from "@/pages/optionalPages";
import {
  Bell,
  Crosshair,
  Crown,
  Globe,
  Layers,
  Microscope,
  Printer,
  Search,
  Settings,
  Upload as UploadIcon,
} from "lucide-react";
import type { ComponentType } from "react";
import { NavLink } from "react-router-dom";

interface NavItem extends DevGated {
  to: string;
  // Loose enough for both lucide icons and our own brand marks.
  icon: ComponentType<{ size?: number; className?: string }>;
  label: string;
  /**
   * Icon colour, held constant across active/hover states so the collapsed rail
   * is scannable by colour. The marketplace marks bring their own brand
   * colours; the rest get one hue each so they don't sit next to two vivid
   * logos looking washed out.
   */
  tint?: string;
}

interface NavSection {
  label?: string;
  items: NavItem[];
}

const restockItem: NavItem = {
  to: "/restock",
  icon: Crosshair,
  label: "Restock",
  tint: "text-rose-400",
  devOnly: true,
};

// Grouped sidebar sections. "Marketplaces" is its own section, with Channels —
// the cross-channel hub where one physical card is kept in sync everywhere.
const navSections: NavSection[] = [
  {
    items: [
      { to: "/", icon: UploadIcon, label: "Upload", tint: "text-violet-400" },
      // "History" said nothing about what's in there — these are past scan
      // sessions, which is what the page itself calls them.
      { to: "/sessions", icon: Layers, label: "Sessions", tint: "text-rose-400" },
      { to: "/lookup", icon: Search, label: "Lookup", tint: "text-teal-400" },
      { to: "/print-label", icon: Printer, label: "Print Label", tint: "text-emerald-400" },
      ...(RestockPage ? [restockItem] : []),
      { to: "/grader", icon: Microscope, label: "Virtual Grader", tint: "text-sky-400" },
    ],
  },
  {
    label: "Marketplaces",
    items: [
      { to: "/inventory", icon: EbayIcon, label: "eBay" },
      { to: "/tcgplayer", icon: TcgplayerIcon, label: "TCGPlayer" },
      { to: "/cardkingdom", icon: Crown, label: "Card Kingdom", tint: "text-amber-400" },
      { to: "/channels", icon: Globe, label: "Channels", tint: "text-cyan-400" },
    ],
  },
  {
    items: [
      { to: "/notifications", icon: Bell, label: "Notifications", tint: "text-blue-400", devOnly: true },
      { to: "/settings", icon: Settings, label: "Settings", tint: "text-amber-400" },
    ],
  },
];

export function SidebarNav({ sidebarOpen }: { sidebarOpen: boolean }) {
  const { hasActiveBlocker, requestNavigation } = useNavigationGuard();
  const { devMode } = useAppInfo();
  const notificationCount = useNotificationCount(devMode);
  const sections = navSections
    .map((section) => ({ ...section, items: visibleForMode(section.items, devMode) }))
    .filter((section) => section.items.length > 0);
  return (
    <div className={`flex flex-1 flex-col py-2 ${sidebarOpen ? "px-3" : "px-1.5"}`}>
      {sections.map((section, idx) => (
        <div key={section.label ?? `section-${idx}`} className={idx > 0 ? "mt-3" : ""}>
          {idx > 0 && <div className={`mb-1 ${sidebarOpen ? "mx-2.5" : "mx-1"} border-t border-overlay/[0.06]`} />}
          {section.label && sidebarOpen && (
            <div className="px-2.5 pb-1 pt-1 text-[10px] font-semibold uppercase tracking-wider text-content-tertiary">
              {section.label}
            </div>
          )}
          <div className="flex flex-col gap-0.5">
            {section.items.map(({ to, icon: Icon, label, tint }) => (
              <NavLink
                key={to}
                to={to}
                end={to === "/"}
                title={sidebarOpen ? undefined : label}
                onClick={(e) => {
                  if (hasActiveBlocker()) {
                    e.preventDefault();
                    requestNavigation(to);
                  }
                }}
                className={({ isActive }) =>
                  `relative flex items-center rounded-lg text-sm font-medium transition-all duration-150 ${
                    sidebarOpen ? "gap-2.5 px-2.5 py-3 md:py-2" : "justify-center px-0 py-3 md:py-2"
                  } ${
                    isActive
                      ? "bg-overlay/[0.06] text-accent shadow-sm"
                      : "text-content-tertiary hover:bg-overlay/[0.04] hover:text-content-primary"
                  }`
                }
              >
                <Icon size={16} className={`flex-shrink-0 ${tint ?? ""}`} />
                {sidebarOpen && <span className="whitespace-nowrap">{label}</span>}
                {to === "/notifications" && notificationCount > 0 && (
                  <span
                    className={`${sidebarOpen ? "ml-auto" : "absolute right-0.5 top-0.5"} min-w-[1rem] rounded-full bg-amber-500 px-1 text-center text-[9px] font-bold leading-4 text-black`}
                  >
                    {notificationCount > 99 ? "99+" : notificationCount}
                  </span>
                )}
              </NavLink>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
