import { useEffect, useState } from "react";
import { api } from "../api/client";
import { ChipList, PageHead, Panel, Pill } from "../components/Primitives";
import { useI18n } from "../i18n/I18nContext";
import { statusTone } from "../utils/format";
import { displayValue } from "./run/urls";

interface CompareViewProps {
  leftName: string;
  rightName: string;
  onBack: () => void;
  onOpenRun: (name: string) => void;
}

export function CompareView({ leftName, rightName, onBack, onOpenRun }: CompareViewProps) {
  const { t } = useI18n();
  const [data, setData] = useState<Record<string, any> | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setError(null);
    api<Record<string, any>>(
      `/api/runs/compare?left=${encodeURIComponent(leftName)}&right=${encodeURIComponent(rightName)}`,
    )
      .then((result) => {
        if (!cancelled) setData(result);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(caught instanceof Error ? caught.message : String(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [leftName, rightName]);

  if (error) return <div className="error-box">{error}</div>;
  if (!data) return <div className="empty">{t("Comparing runs…")}</div>;

  const left = data.left || {};
  const right = data.right || {};
  const verdict = data.verdict || {};
  const labels: Record<string, string> = {
    status: t("Status"),
    exit_code: t("Exit code"),
    error_category: t("Category"),
    error: t("Error"),
    cleanup_error: t("Cleanup error"),
    cleanup_category: t("Cleanup category"),
    failure_capture: t("Failure capture"),
    soft_failures: t("Soft failures"),
    close: t("Close"),
    flow_hash: t("Flow hash"),
    registry_hash: t("Registry hash"),
  };
  const leftValues: Record<string, any> = {
    ...(verdict.left || {}),
    flow_hash: left.flow_hash,
    registry_hash: left.registry_hash,
  };
  const rightValues: Record<string, any> = {
    ...(verdict.right || {}),
    flow_hash: right.flow_hash,
    registry_hash: right.registry_hash,
  };
  const trace = data.trace || {};
  const files = data.files || {};

  return (
    <>
      <PageHead
        title="Run comparison"
        sub={`${left.name} → ${right.name}`}
        badges={
          <>
            <Pill
              text={t(data.same_flow ? "same flow" : "different flow")}
              tone={data.same_flow ? "green" : "yellow"}
            />
            <Pill
              text={t(data.same_flow_hash ? "same flow hash" : "flow hash changed")}
              tone={data.same_flow_hash ? "green" : "yellow"}
            />
            <Pill
              text={t(data.same_registry_hash ? "same registry" : "registry changed")}
              tone={data.same_registry_hash ? "green" : "yellow"}
            />
            <button type="button" className="pill" onClick={() => onOpenRun(String(left.name))}>
              {t("Left run")}
            </button>
            <button type="button" className="pill" onClick={() => onOpenRun(String(right.name))}>
              {t("Right run")}
            </button>
            <button type="button" className="pill" onClick={onBack}>
              {t("Back to history")}
            </button>
          </>
        }
      />

      <div className="compare-pair">
        {[left, right].map((side) => (
          <div key={String(side.name)} className="compare-card">
            <div className="title">
              <span>{side.name}</span>{" "}
              <Pill text={t(String(side.status || "unknown"))} tone={statusTone(side.status)} />
            </div>
            <div className="path">{side.flow_id || "—"}</div>
            <div className="muted">
              {t("exit {code} · {events} event(s) · {files} file(s)", {
                code: side.exit_code ?? "—",
                events: side.event_count ?? 0,
                files: side.file_count ?? 0,
              })}
            </div>
          </div>
        ))}
      </div>

      <Panel
        title="Verdict and identity"
        hint={t(verdict.changed ? "verdict changed" : "verdict identical")}
        flush
      >
        <table>
          <thead>
            <tr>
              <th>{t("Field")}</th>
              <th>{left.name}</th>
              <th>{right.name}</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(labels).map(([key, label]) => {
              const leftText =
                key === "status" ? t(displayValue(leftValues[key])) : displayValue(leftValues[key]);
              const rightText =
                key === "status" ? t(displayValue(rightValues[key])) : displayValue(rightValues[key]);
              const changed =
                JSON.stringify(leftValues[key] ?? null) !== JSON.stringify(rightValues[key] ?? null);
              return (
                <tr key={key} className={changed ? "compare-changed" : ""}>
                  <td>{label}</td>
                  <td className="mono">{leftText}</td>
                  <td className="mono">{rightText}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Panel>

      <Panel
        title="Trace"
        hint={
          trace.changed
            ? t("{left} → {right} event(s), different", { left: trace.left_events, right: trace.right_events })
            : t("{left} event(s), identical", { left: trace.left_events })
        }
        flush
      >
        <div>
          <table>
            <thead>
              <tr>
                <th>{t("Kind")}</th>
                <th>{t("Left")}</th>
                <th>{t("Right")}</th>
                <th>{t("Delta")}</th>
              </tr>
            </thead>
            <tbody>
              {(trace.by_kind || []).map((row: any) => (
                <tr key={row.kind} className={row.delta ? "compare-changed" : ""}>
                  <td className="mono">{row.kind}</td>
                  <td className="num">{row.left}</td>
                  <td className="num">{row.right}</td>
                  <td className="num">{row.delta > 0 ? `+${row.delta}` : row.delta}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {trace.first_difference ? (
            <div className="panel-body">
              <strong>{t("First event difference at index {index}", { index: trace.first_difference.index })}</strong>
              <pre className="json">
                {JSON.stringify({ left: trace.first_difference.left, right: trace.first_difference.right }, null, 2)}
              </pre>
            </div>
          ) : null}
        </div>
      </Panel>

      <Panel
        title="Artifact files"
        hint={t(files.changed ? "file set changed" : "file set identical")}
      >
        <dl className="kv">
          {[
            ["Only left", files.only_left || []],
            ["Only right", files.only_right || []],
            ["Changed size", files.changed_paths || []],
          ].map(([label, values]) => (
            <div key={String(label)} style={{ display: "contents" }}>
              <dt>{t(String(label))}</dt>
              <dd>
                <ChipList values={values as string[]} className="mono" />
              </dd>
            </div>
          ))}
        </dl>
      </Panel>
    </>
  );
}
