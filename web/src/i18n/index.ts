import { ZH } from "./zh";

export type Language = "zh" | "en";

export function readStored(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function writeStored(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // localStorage may be unavailable in privacy modes.
  }
}

export function initialLanguage(): Language {
  const saved = readStored("flowwright.console.lang");
  if (saved === "zh" || saved === "en") return saved;
  return String(navigator.language || "en").toLowerCase().startsWith("zh") ? "zh" : "en";
}

export function translate(
  lang: Language,
  text: string | null | undefined,
  vars?: Record<string, string | number>,
): string {
  if (text == null) return "";
  let value = String(text);
  if (lang === "zh" && Object.prototype.hasOwnProperty.call(ZH, value)) {
    value = ZH[value];
  }
  if (vars) {
    value = value.replace(/\{(\w+)\}/g, (match, key: string) =>
      Object.prototype.hasOwnProperty.call(vars, key) ? String(vars[key]) : match,
    );
  }
  return value;
}

export function localizeText(lang: Language, value: unknown): string {
  if (value == null) return "";
  if (typeof value === "string") return value;
  if (typeof value === "object" && !Array.isArray(value)) {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, item]) => typeof item === "string")
      .map(([key, item]) => [String(key).replace(/_/g, "-").toLowerCase(), String(item)]);
    if (!entries.length) return "";
    const wanted = String(lang || "zh").toLowerCase();
    const exact = entries.find(([key]) => key === wanted);
    if (exact && exact[1].trim()) return exact[1];
    const base = wanted.split("-")[0];
    const baseExact = entries.find(([key]) => key === base);
    if (baseExact && baseExact[1].trim()) return baseExact[1];
    const prefixed = entries.find(([key, item]) => key.split("-")[0] === base && item);
    if (prefixed && prefixed[1].trim()) return prefixed[1];
    const fallback = entries.find(([key]) => key === "default");
    if (fallback && fallback[1].trim()) return fallback[1];
    const any = entries.find(([, item]) => item);
    return any && any[1].trim() ? any[1] : "";
  }
  return String(value);
}

export function localizedSearchText(value: unknown): string {
  if (value == null) return "";
  if (typeof value === "string") return value;
  if (typeof value === "object" && !Array.isArray(value)) {
    return Object.values(value as Record<string, unknown>)
      .filter((item): item is string => typeof item === "string")
      .join(" ");
  }
  return String(value);
}
