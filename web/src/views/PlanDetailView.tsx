import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { SuiteEntry } from "../api/types";
import { PageHead, Panel, Pill, Stat } from "../components/Primitives";
import { useI18n } from "../i18n/I18nContext";
import { durationText } from "../utils/format";
import { exitTone, HistoryStatusPill, pathName, totalsText } from "./history/shared";

export interface PlanRef {
  kind: "suite";
  name: string;
}

interface PlanDetailViewProps {
  plan: PlanRef;
  onBack: () => void;
  onOpenRun: (name: string) => void;
}

function RawSummary({ title, summary }: { title: string; summary: Record<string, unknown> }) {
  const { t } = useI18n();
  return (
    <section className="panel">
      <details className="raw">
        <summary>{t(title)}</summary>
        <pre className="json">{JSON.stringify(summary, null, 2)}</pre>
      </details>
    </section>
  );
}

function ErrorPage({ error, t }: { error: string; t: (text: string | null | undefined) => string }) {
  return (
    <>
      <PageHead title="Console error" sub={error} />
      <div className="error-box">{t("The console could not read this view. Check the server terminal for details.")}</div>
    </>
  );
}

function SuiteDetail({
  detail,
  onBack,
  onReload,
  onOpenRun,
}: {
  detail: { name: string; summary: Record<string, any> };
  onBack: () => void;
  onReload: () => void;
  onOpenRun: (name: string) => void;
}) {
  const { t } = useI18n();
  const summary = detail.summary || {};
  const suite = summary.suite || {};
  const entries: SuiteEntry[] = (summary.entries || []) as SuiteEntry[];
  const flows: string[] = summary.flows || [];
  const setup: string[] = summary.setup || [];
  const teardown: string[] = summary.teardown || [];
  const envKeys: string[] = summary.environment_keys || [];
  return (
    <>
      <PageHead
        title="Test plan result"
        sub={detail.name}
        badges={
          <>
            <Pill
              text={t("exit {code}", { code: summary.exit_code ?? "—" })}
              tone={exitTone(summary.exit_code)}
            />
            {suite.id ? <Pill text={t("suite {id}", { id: suite.id })} tone="mono" /> : null}
            <button type="button" className="pill blue" onClick={onReload}>
              {t("Reload")}
            </button>
            <button type="button" className="pill" onClick={onBack}>
              {t("Back")}
            </button>
          </>
        }
      />
      <div className="stat-grid">
        <Stat label="Entries" value={entries.length} note={totalsText(summary.totals, t)} />
        <Stat label="Flows" value={flows.length} note={flows.join(", ") || t("none")} />
        <Stat
          label="Setup / Teardown"
          value={`${setup.length} / ${teardown.length}`}
          note={[...setup, ...teardown].join(", ") || t("none")}
        />
        <Stat label="Env keys" value={envKeys.length} note={envKeys.join(", ") || t("none")} />
      </div>
      <Panel title="Entries" hint={t("{count} entry/entries", { count: entries.length })} flush>
        <table>
          <thead>
            <tr>
              <th>{t("Status")}</th>
              <th>{t("Role")}</th>
              <th>Flow</th>
              <th>{t("Category")}</th>
              <th>{t("Modifier")}</th>
              <th>{t("Time")}</th>
              <th>{t("Detail")}</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry, index) => {
              const open = entry.artifacts ? () => onOpenRun(pathName(entry.artifacts)) : undefined;
              const soft = entry.soft_failures || [];
              const detailText =
                entry.error ||
                entry.reason ||
                (soft.length ? t("{count} soft failure(s)", { count: soft.length }) : "");
              return (
                <tr key={entry.id || entry.flow_id || index} className={open ? "clickable" : ""} onClick={open}>
                  <td>
                    <HistoryStatusPill status={entry.status} t={t} />
                  </td>
                  <td className="mono">{entry.role || "—"}</td>
                  <td className="mono">{entry.id || entry.flow_id || "—"}</td>
                  <td className="mono">{entry.error_category || "—"}</td>
                  <td className="mono">{entry.modifier || "—"}</td>
                  <td className="num">{durationText(entry.duration_s)}</td>
                  <td>{detailText}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Panel>
      <RawSummary title="Suite summary JSON" summary={summary} />
    </>
  );
}

export function PlanDetailView({ plan, onBack, onOpenRun }: PlanDetailViewProps) {
  const { t } = useI18n();
  const [detail, setDetail] = useState<{ name: string; summary: Record<string, any> } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const path = useMemo(
    () => `/api/test-plans/${encodeURIComponent(plan.name)}`,
    [plan.name],
  );

  useEffect(() => {
    let cancelled = false;
    setDetail(null);
    setError(null);
    api<{ name: string; summary: Record<string, any> }>(path)
      .then((data) => {
        if (!cancelled) setDetail(data);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(caught instanceof Error ? caught.message : String(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [path, reloadKey]);

  if (error) return <ErrorPage error={error} t={t} />;
  if (!detail) return <div className="loading">{t("Loading {name}…", { name: plan.name })}</div>;
  const shared = {
    detail,
    onBack,
    onReload: () => setReloadKey((value) => value + 1),
    onOpenRun,
  };
  return <SuiteDetail {...shared} />;
}
