import { useTheme } from "@/hooks/useTheme";
import { Monitor, Moon, Sun } from "lucide-react";

export function ThemePicker({ collapsed }: { collapsed?: boolean }) {
  const { theme, resolvedTheme, setTheme } = useTheme();

  const cycleTheme = () => {
    if (theme === "system") setTheme("light");
    else if (theme === "light") setTheme("dark");
    else setTheme("system");
  };

  const label = theme === "system" ? "System" : theme === "light" ? "Light" : "Dark";
  const icon =
    theme === "system" ? (
      <Monitor size={14} className="flex-shrink-0 text-content-muted" />
    ) : resolvedTheme === "dark" ? (
      <Moon size={14} className="flex-shrink-0 text-content-muted" />
    ) : (
      <Sun size={14} className="flex-shrink-0 text-content-muted" />
    );

  return (
    <button
      onClick={cycleTheme}
      className={`flex min-h-11 items-center gap-2 rounded-lg p-1.5 transition-colors hover:bg-overlay/[0.04] md:min-h-0 ${collapsed ? "justify-center" : ""}`}
      title={`Theme: ${label}`}
    >
      {icon}
      {!collapsed && <span className="text-xs text-content-secondary">{label}</span>}
    </button>
  );
}
