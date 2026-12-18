import { useNavigationGuard } from "@/hooks/useNavigationGuard";
import { getOrders } from "@/lib/api";
import { Layers, MoreHorizontal, Package, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";

/**
 * Primary navigation on a phone.
 *
 * The four destinations are the four things you actually do away from the desk:
 * ship what sold, look a card up, work the current scan session, and everything
 * else. Nav used to live behind a hamburger in the top-left — the furthest point
 * from a thumb on a tall phone, and two taps from any destination. This is one
 * tap, in reach, and always shows where you are.
 *
 * Everything that is genuinely a desk job — Channels, Performance, Aspect Audit,
 * Combine Duplicates, Settings — lives under More rather than competing for a
 * slot here.
 */
interface Tab {
  to: string;
  icon: typeof Package;
  label: string;
  /** Routes that should also light this tab up. */
  matches?: (path: string, search: string) => boolean;
}

const TABS: Tab[] = [
  {
    to: "/ship",
    icon: Package,
    label: "Ship",
    matches: (p, s) => p === "/ship" || (p === "/inventory" && s.includes("tab=orders")),
  },
  { to: "/lookup", icon: Search, label: "Lookup" },
  { to: "/review", icon: Layers, label: "Review", matches: (p) => p.startsWith("/review") || p === "/sessions" },
  {
    to: "/more",
    icon: MoreHorizontal,
    label: "More",
    matches: (p) =>
      p === "/more" ||
      p === "/settings" ||
      p.startsWith("/settings/") ||
      p === "/channels" ||
      p === "/tcgplayer" ||
      p === "/cardkingdom" ||
      p === "/print-label" ||
      p === "/notifications" ||
      p === "/grader" ||
      p === "/",
  },
];

/**
 * Awaiting-shipment count for the Ship badge.
 *
 * Module-level so switching tabs doesn't refetch. The backend caches /orders,
 * so the first call is the same one the Ship page makes anyway.
 */
let cachedAwaiting: number | null = null;

export function MobileTabBar() {
  const location = useLocation();
  const { hasActiveBlocker, requestNavigation } = useNavigationGuard();
  const [awaiting, setAwaiting] = useState<number | null>(cachedAwaiting);
  const onShipTab = location.pathname === "/ship";

  useEffect(() => {
    let cancelled = false;
    getOrders()
      .then((data) => {
        const n = (data.orders ?? []).filter((o) => o.status === "AWAITING_SHIPMENT").length;
        cachedAwaiting = n;
        if (!cancelled) setAwaiting(n);
      })
      .catch(() => {
        /* the badge is a nicety — never block nav on it */
      });
    return () => {
      cancelled = true;
    };
    // Refresh the badge whenever the user lands back on Ship.
  }, [onShipTab]);

  return (
    <nav
      aria-label="Primary"
      className="pb-home-indicator z-40 flex-shrink-0 border-t border-overlay/[0.08] bg-surface md:hidden"
    >
      <div className="flex items-stretch">
        {TABS.map(({ to, icon: Icon, label, matches }) => {
          const active = matches
            ? matches(location.pathname, location.search)
            : location.pathname === to || location.pathname.startsWith(`${to}/`);
          const badge = to === "/ship" && awaiting ? awaiting : null;
          return (
            <NavLink
              key={to}
              to={to}
              onClick={(e) => {
                if (hasActiveBlocker()) {
                  e.preventDefault();
                  requestNavigation(to);
                }
              }}
              aria-current={active ? "page" : undefined}
              className={`relative flex min-h-[3rem] flex-1 flex-col items-center justify-center gap-[3px] py-1.5 text-[11px] font-medium leading-none transition-colors ${
                active ? "text-accent" : "text-content-tertiary"
              }`}
            >
              <span className="relative">
                <Icon size={21} strokeWidth={active ? 2.4 : 1.9} />
                {badge != null && (
                  <span className="absolute -right-2.5 -top-1.5 min-w-[1.05rem] rounded-full bg-amber-500 px-1 text-center text-[10px] font-bold leading-[1.05rem] text-black">
                    {badge > 99 ? "99+" : badge}
                  </span>
                )}
              </span>
              {label}
            </NavLink>
          );
        })}
      </div>
    </nav>
  );
}
