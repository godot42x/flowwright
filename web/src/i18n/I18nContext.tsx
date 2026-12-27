import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import {
  initialLanguage,
  localizeText,
  translate,
  writeStored,
  type Language,
} from "./index";

export type Translate = (text: string | null | undefined, vars?: Record<string, string | number>) => string;

interface I18nValue {
  lang: Language;
  setLang: (lang: Language) => void;
  t: Translate;
  localize: (value: unknown) => string;
}

const I18nContext = createContext<I18nValue | null>(null);

function requestedLanguage(): Language | null {
  try {
    const lang = new URLSearchParams(window.location.search).get("lang");
    return lang === "zh" || lang === "en" ? lang : null;
  } catch {
    return null;
  }
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Language>(() => {
    const requested = requestedLanguage();
    if (requested) {
      writeStored("flowwright.console.lang", requested);
      return requested;
    }
    return initialLanguage();
  });

  const setLang = useCallback((next: Language) => {
    setLangState(next);
    writeStored("flowwright.console.lang", next);
  }, []);

  const value = useMemo<I18nValue>(() => {
    const t: Translate = (text, vars) => translate(lang, text, vars);
    return {
      lang,
      setLang,
      t,
      localize: (input) => localizeText(lang, input),
    };
  }, [lang, setLang]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nValue {
  const value = useContext(I18nContext);
  if (!value) throw new Error("useI18n must be used inside I18nProvider");
  return value;
}
