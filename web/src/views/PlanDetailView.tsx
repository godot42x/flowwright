import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { MatrixCell, SuiteEntry } from "../api/types";
import { PageHead, Panel, Pill, Stat } from "../components/Primitives";
import { useI18n } from "../i18n/I18nContext";
import { durationText } from "../utils/format";
import { shortHash } from "./run/urls";
import { exitTone, HistoryStatusPill, pathName, totalsText } from "./history/shared";

export interface PlanRef {
  kind: "matrix" | "suite";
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

function MatrixDetail({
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
  const { t, lang } = useI18n();
  const summary = detail.summary || {};
  const cells: MatrixCell[] = (summary.cells || []) as MatrixCell[];
  const flows: string[] = (summary.matrix || {}).flows || [];
  const flakeRate = summary.flake_rate == null ? "—" : `${(Number(summary.flake_rate) * 100).toFixed(1)}%`;
  const shardValue = summary.shard ? `${summary.shard.index}/${summary.shard.count}` : t("all");
  const shardNote = summary.shard
    ? t("shard {index}/{count}", { index: summary.shard.index, count: summary.shard.count })
    : null;
  return (
    <>
      <PageHead
        title="Test plan result (legacy matrix)"
        sub={detail.name}
        badges={
          <>
            <Pill text={t("legacy matrix")} tone="yellow" />
            <Pill
              text={t("exit {code}", { code: summary.exit_code ?? "—" })}
              tone={exitTone(summary.exit_code)}
            />
            <Pill text={t("matrix {hash}", { hash: shortHash(summary.matrix_id) })} tone="mono" />
            {summary.shard ? (
              <Pill
                text={t("shard {index}/{count}", {
                  index: summary.shard.index,
                  count: summary.shard.count,
                })}
                tone="mono"
              />
            ) : null}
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
        <Stat label="Cells" value={cells.length} note={totalsText(summary.totals, t)} />
        <Stat label="Flows" value={flows.length} note={flows.join(", ") || t("none")} />
        <Stat label="Flake rate" value={flakeRate} note={t("budget {count}", { count: summary.flake_budget ?? 0 })} />
        <Stat label="Shard" value={shardValue} note={shardNote} />
      </div>
      <Panel title="Cells" hint={t("{count} cell(s)", { count: cells.length })} flush>
        <table>
          <thead>
            <tr>
              <th>{t("Status")}</th>
              <th>{t("Cell")}</th>
              <th>{t("Category")}</th>
              <th>{t("Inputs")}</th>
              <th>{t("Time")}</th>
              <th>{t("Attempts")}</th>
              <th>{t("Detail")}</th>
            </tr>
          </thead>
          <tbody>
            {cells.map((cell, index) => {
              const attempts = cell.attempts || [];
              const inputs = cell.inputs && Object.keys(cell.inputs).length ? JSON.stringify(cell.inputs) : "";
              const open = cell.artifacts ? () => onOpenRun(pathName(cell.artifacts)) : undefined;
              return (
                <tr key={cell.id || index} className={open ? "clickable" : ""} onClick={open}>
                  <td>
                    <HistoryStatusPill status={cell.status} t={t} />
                  </td>
                  <td className="mono">{cell.id || "—"}</td>
                  <td className="mono">{cell.error_category || "—"}</td>
                  <td className="mono">{inputs || "—"}</td>
                  <td className="num">{durationText(cell.duration_s)}</td>
                  <td className="num">{attempts.length || "—"}</td>
                  <td>
                    {cell.error ? (
                      <span className="muted">{cell.error}</span>
                    ) : cell.flaky ? (
                      <Pill text={t("flaky")} tone="yellow" />
                    ) : (
                      ""
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Panel>
      <RawSummary title="Legacy matrix summary JSON" summary={summary} />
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
    () =>
      plan.kind === "matrix"
        ? `/api/matrices/${encodeURIComponent(plan.name)}`
        : `/api/suite-results/${encodeURIComponent(plan.name)}`,
    [plan.kind, plan.name],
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
  return plan.kind === "matrix" ? <MatrixDetail {...shared} /> : <SuiteDetail {...shared} />;
}
