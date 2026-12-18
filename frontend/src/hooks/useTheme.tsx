import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

export type ThemeId = "light" | "dark";

export type Theme = ThemeId | "system";

export interface ThemeMeta {
  id: ThemeId;
  label: string;
  isDark: boolean;
  preview: [string, string, string];
}

export const THEMES: ThemeMeta[] = [
  {
    id: "light",
    label: "Light",
    isDark: false,
    preview: ["#fafaf9", "#ffffff", "#4f46e5"],
  },
  {
    id: "dark",
    label: "Dark",
    isDark: true,
    preview: ["#0a0a0a", "#141414", "#6e78ff"],
  },
];

const VALID_THEME_IDS = new Set<string>(THEMES.map((t) => t.id));
const VALID_THEMES = new Set<string>([...VALID_THEME_IDS, "system"]);
const DARK_THEMES = new Set<string>(THEMES.filter((t) => t.isDark).map((t) => t.id));

interface ThemeContextValue {
  theme: Theme;
  resolvedTheme: ThemeId;
  setTheme: (theme: Theme) => void;
}

const STORAGE_KEY = "pokemon-lister-theme";

function getSystemTheme(): ThemeId {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function resolveTheme(theme: Theme): ThemeId {
  return theme === "system" ? getSystemTheme() : theme;
}

function applyTheme(resolved: ThemeId) {
  const el = document.documentElement;
  el.setAttribute("data-theme", resolved);
  if (DARK_THEMES.has(resolved)) {
    el.classList.add("dark");
  } else {
    el.classList.remove("dark");
  }
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<Theme>(() => {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored && VALID_THEMES.has(stored)) return stored as Theme;
    return "dark";
  });

  const [resolvedTheme, setResolvedTheme] = useState<ThemeId>(() => resolveTheme(theme));

  const setTheme = useCallback((next: Theme) => {
    setThemeState(next);
    localStorage.setItem(STORAGE_KEY, next);
    const resolved = resolveTheme(next);
    setResolvedTheme(resolved);
    applyTheme(resolved);
  }, []);

  useEffect(() => {
    applyTheme(resolveTheme(theme));
  }, [theme]);

  useEffect(() => {
    if (theme !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const handler = () => {
      const resolved = getSystemTheme();
      setResolvedTheme(resolved);
      applyTheme(resolved);
    };
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, [theme]);

  return <ThemeContext.Provider value={{ theme, resolvedTheme, setTheme }}>{children}</ThemeContext.Provider>;
}

export function useTheme() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used within ThemeProvider");
  return ctx;
}
