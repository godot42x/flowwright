import { ChipList, Pill } from "../../components/Primitives";
import type { Translate } from "../../i18n/I18nContext";
import { statusTone } from "../../utils/format";

export function HistoryStatusPill({ status, t }: { status: string | null | undefined; t: Translate }) {
  return <Pill text={t(status || "unknown")} tone={statusTone(status)} />;
}

export function totalsText(totals: Record<string, number> | undefined, t: Translate): string {
  if (!totals) return "";
  return (
    Object.entries(totals)
      .filter(([, count]) => count)
      .map(([key, count]) => `${count} ${t(key)}`)
      .join(" · ") || t("empty")
  );
}

export function statusSummary(byStatus: Record<string, number> | undefined, t: Translate): string {
  const parts = Object.entries(byStatus || {});
  if (!parts.length) return t("no evidence yet");
  return parts.map(([status, count]) => `${count} ${t(status)}`).join(" · ");
}

export function pathName(value: unknown): string {
  const text = String(value || "");
  const parts = text.replace(/\\/g, "/").split("/").filter(Boolean);
  return parts.length ? parts[parts.length - 1] : text;
}

export function exitTone(code: number | null | undefined): string {
  if (code === 0) return "green";
  if (code === 1) return "red";
  return "yellow";
}

export function TagsMono({ values }: { values?: string[] | null }) {
  return <ChipList values={values || []} className="mono" />;
}

export function Lifecycle({ suite, t }: { suite: Record<string, any>; t: Translate }) {
  const modifiers = Object.entries(suite.modifiers || {})
    .map(([flowId, kind]) => `${t(String(kind))}: ${flowId}`)
    .join(", ");
  const lifecycle = [
    (suite.setup || []).length ? `${t("setup")}: ${(suite.setup || []).join(", ")}` : "",
    (suite.teardown || []).length ? `${t("teardown")}: ${(suite.teardown || []).join(", ")}` : "",
    modifiers,
  ]
    .filter(Boolean)
    .join(" · ") || t("none");
  return <span className="muted">{lifecycle}</span>;
}
