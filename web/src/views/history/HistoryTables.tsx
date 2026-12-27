import { ChipList } from "../../components/Primitives";
import type { Translate } from "../../i18n/I18nContext";
import { localizeText } from "../../i18n";
import type { HistoryEntry, RunRow, TestPlanRow } from "../../api/types";
import { formatTime } from "../../utils/format";
import { formatBytes, shortHash } from "../run/urls";
import { exitTone, HistoryStatusPill, TagsMono, totalsText } from "./shared";

export function HistoryCleanupTable({
  rows,
  t,
  lang,
}: {
  rows: HistoryEntry[];
  t: Translate;
  lang: "zh" | "en";
}) {
  if (!rows || rows.length === 0) {
    return <div className="empty">{t("No result directories match these filters.")}</div>;
  }
  return (
    <table>
      <thead>
        <tr>
          <th>{t("Name")}</th>
          <th>{t("Kind")}</th>
          <th>Flow</th>
          <th>{t("Age")}</th>
          <th>{t("Size")}</th>
          <th>{t("Files")}</th>
          <th>{t("Modified")}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.name}>
            <td className="mono">{row.name}</td>
            <td>
              <span className={`pill ${row.kind === "run" ? "blue" : "purple"}`}>{t(row.kind)}</span>
            </td>
            <td className="mono">{row.flow_id || "—"}</td>
            <td>{t("{days} d", { days: row.age_days ?? 0 })}</td>
            <td className="num">{formatBytes(row.bytes)}</td>
            <td className="num">{row.files}</td>
            <td className="mono">{formatTime(row.modified, lang)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function RunsTable({
  rows,
  t,
  lang,
  onOpenRun,
}: {
  rows: RunRow[];
  t: Translate;
  lang: "zh" | "en";
  onOpenRun: (name: string) => void;
}) {
  if (!rows || rows.length === 0) {
    return <div className="empty">{t("No runs under artifact_root.")}</div>;
  }
  return (
    <table>
      <thead>
        <tr>
          <th>{t("Status")}</th>
          <th>Flow</th>
          <th>{t("Evidence")}</th>
          <th>{t("Exit")}</th>
          <th>{t("Flow hash")}</th>
          <th>{t("Time")}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((run) => (
          <tr key={run.name} className="clickable" onClick={() => onOpenRun(run.name)}>
            <td>
              <HistoryStatusPill status={run.status} t={t} />
            </td>
            <td className="mono">{run.flow_id || "—"}</td>
            <td className="mono">{run.name}</td>
            <td className="num">{run.exit_code ?? "—"}</td>
            <td className="mono">{shortHash(run.flow_hash)}</td>
            <td className="muted">{formatTime(run.modified, lang)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function TestPlansTable({
  rows,
  t,
  lang,
  onOpenPlan,
}: {
  rows: TestPlanRow[];
  t: Translate;
  lang: "zh" | "en";
  onOpenPlan: (kind: "matrix" | "suite", name: string) => void;
}) {
  if (!rows || rows.length === 0) {
    return <div className="empty">{t("No test plan results under artifact_root.")}</div>;
  }
  return (
    <table>
      <thead>
        <tr>
          <th>{t("Exit")}</th>
          <th>{t("Kind")}</th>
          <th>{t("Plan")}</th>
          <th>{t("Title")}</th>
          <th>{t("Tags")}</th>
          <th>{t("Entries")}</th>
          <th>{t("Totals")}</th>
          <th>{t("Evidence")}</th>
          <th>{t("Time")}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => {
          const legacy = row.kind === "legacy-matrix" || Boolean(row.legacy_matrix);
          const shard = row.shard ? `${row.shard.index}/${row.shard.count}` : t("all");
          return (
            <tr
              key={`${row.kind || "suite"}:${row.name}`}
              className="clickable"
              onClick={() => onOpenPlan(legacy ? "matrix" : "suite", row.name)}
            >
              <td>
                <span className={`pill ${exitTone(row.exit_code)}`}>
                  {t("exit {code}", { code: row.exit_code ?? "—" })}
                </span>
              </td>
              <td>
                {legacy ? (
                  <span className="pill yellow">{t("legacy matrix")}</span>
                ) : (
                  <span className="pill blue">{t("Test plan (suite)")}</span>
                )}
              </td>
              <td className="mono">{row.plan_id || "—"}</td>
              <td>{localizeText(lang, row.title) || "—"}</td>
              <td>
                <TagsMono values={row.tags || []} />
              </td>
              <td className="num">{row.entry_count ?? 0}</td>
              <td>{totalsText(row.totals, t)}</td>
              <td className="mono">{legacy ? shard : row.name || "—"}</td>
              <td className="muted">{formatTime(row.modified, lang)}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
