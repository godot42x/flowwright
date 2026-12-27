import type { ReactNode } from "react";
import { useI18n } from "../i18n/I18nContext";

export function Pill({ text, tone, title }: { text: string; tone?: string; title?: string }) {
  const { t, localize } = useI18n();
  const content = localize(text);
  return (
    <span className={`pill ${tone || ""}`.trim()} title={title ? t(title) : undefined}>
      {content || t(text)}
    </span>
  );
}

export function Chip({ text, className }: { text: ReactNode; className?: string }) {
  return <span className={`chip ${className || ""}`.trim()}>{text}</span>;
}

export function ChipList({ values, className }: { values?: string[] | null; className?: string }) {
  const { t } = useI18n();
  if (!values || values.length === 0) return <Chip text={t("none")} className="blank" />;
  return (
    <div className="chips">
      {values.map((value) => (
        <Chip key={value} text={value} className={className} />
      ))}
    </div>
  );
}

export function Stat({ label, value, note }: { label: string; value: ReactNode; note?: string | null }) {
  const { t } = useI18n();
  return (
    <div className="stat compact">
      <div className="label">{t(label)}</div>
      <div className="value">{value}</div>
      {note ? (
        <div className="note" title={t(note)}>
          {t(note)}
        </div>
      ) : null}
    </div>
  );
}

export function Panel({
  title,
  hint,
  actions,
  flush,
  children,
}: {
  title: string;
  hint?: string | null;
  actions?: ReactNode;
  flush?: boolean;
  children: ReactNode;
}) {
  const { t } = useI18n();
  const hintNode = hint ? <span className="hint">{t(hint)}</span> : null;
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{t(title)}</h2>
        {actions ? (
          <div className="panel-head-side">
            {hintNode}
            {actions}
          </div>
        ) : (
          hintNode
        )}
      </div>
      <div className={`panel-body ${flush ? "flush" : ""}`.trim()}>{children}</div>
    </section>
  );
}

export function PageHead({ title, sub, badges }: { title: string; sub?: ReactNode; badges?: ReactNode }) {
  const { t } = useI18n();
  return (
    <div className="page-head">
      <div>
        <h1>{t(title)}</h1>
        {sub ? <div className="sub">{typeof sub === "string" ? t(sub) : sub}</div> : null}
      </div>
      <div className="badges">{badges}</div>
    </div>
  );
}
