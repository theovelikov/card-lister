import { useEffect, useState } from "react";

/**
 * Only mounts children once the tab is first visited, then keeps alive.
 * Hidden tabs use `display: none` so they retain state.
 */
export function LazyTab({ active, children }: { active: boolean; children: React.ReactNode }) {
  const [mounted, setMounted] = useState(false);
  useEffect(() => {
    if (active && !mounted) setMounted(true);
  }, [active, mounted]);
  if (!mounted) return null;
  return <div className={active ? "animate-view-enter" : "hidden"}>{children}</div>;
}
