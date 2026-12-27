import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { readStored, writeStored } from "./i18n";

export type ThemePref = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";

const THEME_CYCLE: ThemePref[] = ["system", "light", "dark"];

function initialTheme(): ThemePref {
  const saved = readStored("flowwright.console.theme");
  return saved === "light" || saved === "dark" || saved === "system" ? saved : "system";
}

export function resolveTheme(pref: ThemePref): ResolvedTheme {
  if (pref === "light" || pref === "dark") return pref;
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

interface ThemeValue {
  pref: ThemePref;
  resolved: ResolvedTheme;
  cycleTheme: () => void;
}

const ThemeContext = createContext<ThemeValue | null>(null);

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [pref, setPref] = useState<ThemePref>(initialTheme);
  const [resolved, setResolved] = useState<ResolvedTheme>(() => resolveTheme(initialTheme()));

  useEffect(() => {
    const next = resolveTheme(pref);
    setResolved(next);
    document.documentElement.dataset.theme = next;
    document.documentElement.style.colorScheme = next;
    writeStored("flowwright.console.theme", pref);
  }, [pref]);

  useEffect(() => {
    if (!window.matchMedia) return undefined;
    const query = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      if (pref === "system") setResolved(resolveTheme(pref));
    };
    if (query.addEventListener) query.addEventListener("change", onChange);
    return () => {
      if (query.removeEventListener) query.removeEventListener("change", onChange);
    };
  }, [pref]);

  const cycleTheme = useCallback(() => {
    setPref((current) => THEME_CYCLE[(THEME_CYCLE.indexOf(current) + 1) % THEME_CYCLE.length]);
  }, []);

  const value = useMemo(() => ({ pref, resolved, cycleTheme }), [pref, resolved, cycleTheme]);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeValue {
  const value = useContext(ThemeContext);
  if (!value) throw new Error("useTheme must be used inside ThemeProvider");
  return value;
}
