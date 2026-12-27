import { useCallback, useEffect, useState, type ReactNode } from "react";
import { ApiError, api } from "../api/client";
import { ChipList, PageHead, Panel, Pill } from "../components/Primitives";
import { useI18n } from "../i18n/I18nContext";
import { formatElapsed, statusTone } from "../utils/format";
import { FilesPanel } from "./run/FilesPanel";
import { TracePanel } from "./run/TracePanel";
import { traceDurationSeconds } from "./run/trace";
import { displayValue, formatBytes, shortHash, truncateText } from "./run/urls";

interface RunDetailViewProps {
  name: string;
  onBackToRuns: () => void;
  onCompare: (left: string, right: string) => void;
  onOpenFlow: (flowId: string) => void;
}

interface LightboxState {
  url: string;
  caption: string;
  meta: string;
}

function KV({ rows }: { rows: Array<[string, ReactNode] | null> }) {
  return (
    <dl className="kv">
      {rows
        .filter((row): row is [string, ReactNode] => Boolean(row))
        .map(([key, value]) => (
          <div key={key} style={{ display: "contents" }}>
            <dt>{key}</dt>
            <dd>{value}</dd>
          </div>
        ))}
    </dl>
  );
}

function namedContexts(contexts: any[] | undefined): any[] {
  if (!Array.isArray(contexts) || !contexts.length) return [];
  if (contexts.length > 1) return contexts;
  return contexts.filter((context) => context && (context.name !== "default" || context.artifacts));
}

export function RunDetailView({ name, onBackToRuns, onCompare, onOpenFlow }: RunDetailViewProps) {
  const { t, localize } = useI18n();
  const [detail, setDetail] = useState<Record<string, any> | null>(null);
  const [runs, setRuns] = useState<Array<Record<string, any>>>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reloadKey, setReloadKey] = useState(0);
  const [compareWith, setCompareWith] = useState<string>("");
  const [lightbox, setLightbox] = useState<LightboxState | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    api<Record<string, any>>(`/api/runs/${encodeURIComponent(name)}`)
      .then((data) => {
        if (cancelled) return;
        setDetail(data);
        setLoading(false);
      })
      .catch((caught: unknown) => {
        if (cancelled) return;
        setLoading(false);
        setError(caught instanceof Error ? caught.message : String(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [name, reloadKey]);

  useEffect(() => {
    let cancelled = false;
    api<{ runs: Array<Record<string, any>> }>("/api/runs")
      .then((data) => {
        if (cancelled) return;
        const others = (data.runs || []).filter((run) => run.name !== name);
        const flowId = detail?.outcome?.flow_id;
        others.sort((a, b) => Number(b.flow_id === flowId) - Number(a.flow_id === flowId));
        setRuns(others);
        if (others.length) setCompareWith(String(others[0].name));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [name, detail]);

  useEffect(() => {
    if (!lightbox) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setLightbox(null);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [lightbox]);

  if (loading) return <div className="empty">{t("Loading {name}…", { name })}</div>;
  if (error) {
    return (
      <>
        <PageHead title="Console error" sub={error} />
        <div className="error-box">{t("The console could not read this view. Check the server terminal for details.")}</div>
      </>
    );
  }
  if (!detail) return null;

  const outcome = detail.outcome || {};
  const manifest = detail.manifest || {};
  const status = outcome.status || "unknown";
  const flowId = outcome.flow_id || manifest.flow_id || null;
  const hasOtel = detail.otel != null;
  const hasRecording = detail.recording != null;
  const durationSeconds = traceDurationSeconds(detail.trace || []);
  const screenshots = (detail.screenshots || []) as Array<Record<string, any>>;
  const files = (detail.files || []) as Array<{ path: string; size: number }>;
  const contexts = namedContexts(outcome.contexts || manifest.contexts);
  const totalFileSize = files.reduce((sum, file) => sum + file.size, 0);

  const openImage = (url: string, caption: string, meta: string) => setLightbox({ url, caption, meta });

  const comparePanel = runs.length ? (
    <Panel title="Compare with another run" hint="diff verdict, trace kinds and artifact files">
      <div className="toolbar">
        <select
          aria-label={t("Compare with run")}
          value={compareWith}
          onChange={(event) => setCompareWith(event.target.value)}
        >
          {runs.map((run) => {
            const statusLabel = run.status ? t(String(run.status)) : "?";
            const label = `${run.name} · ${statusLabel}${run.flow_id ? ` · ${run.flow_id}` : ""}`;
            return (
              <option key={String(run.name)} value={String(run.name)}>
                {label}
              </option>
            );
          })}
        </select>
        <button type="button" className="pill blue" onClick={() => onCompare(compareWith, name)}>
          {t("Compare")}
        </button>
      </div>
    </Panel>
  ) : null;

  const evidenceRows = [
    <section className="panel" key="outcome">
      <Panel title="Outcome">
        <KV
          rows={[
            [t("Status"), <Pill text={t(status)} tone={statusTone(status)} />],
            [t("Exit code"), String(outcome.exit_code ?? "—")],
            [t("Category"), outcome.error_category || "—"],
            [t("Soft failures"), (outcome.soft_failures || []).join(" · ") || "—"],
            [
              t("Cleanup"),
              outcome.cleanup_error
                ? `${outcome.cleanup_category || t("error")}: ${outcome.cleanup_error}`
                : "—",
            ],
            [t("Failure capture"), outcome.failure_capture ? JSON.stringify(outcome.failure_capture) : "—"],
            [t("Close"), outcome.close ? t(outcome.close.clean ? "clean" : "failed") : "—"],
            [t("Close detail"), outcome.close ? outcome.close.reason || outcome.close.notes || "—" : "—"],
          ]}
        />
      </Panel>
    </section>,
  ];

  return (
    <>
      <PageHead
        title={detail.name}
        sub={
          flowId ? (
            <a
              href="#"
              className="flow-link mono"
              onClick={(event) => {
                event.preventDefault();
                onOpenFlow(flowId);
              }}
            >
              {flowId}
            </a>
          ) : undefined
        }
        badges={
          <>
            <Pill text={t(status)} tone={statusTone(status)} />
            <Pill text={t("exit {code}", { code: outcome.exit_code ?? "—" })} tone="mono" />
            {hasRecording ? <Pill text={t("recording")} tone="purple" /> : null}
            {hasOtel ? <Pill text={t("OTel {count}", { count: detail.otel.span_count })} tone="blue" /> : null}
            <button type="button" className="pill blue" onClick={() => setReloadKey((value) => value + 1)}>
              {t("Reload")}
            </button>
            <button type="button" className="pill" onClick={onBackToRuns}>
              {t("Back to runs")}
            </button>
          </>
        }
      />
      {outcome.error ? <div className="error-box">{outcome.error}</div> : null}

      <div className="stat-grid">
        <div className="stat compact">
          <div className="label">{t("Duration")}</div>
          <div className="value">{durationSeconds == null ? "—" : formatElapsed(durationSeconds)}</div>
          <div className="note" title="flow.start → flow.end">
            {t("flow.start → flow.end")}
          </div>
        </div>
        <div className="stat compact">
          <div className="label">{t("Flow hash")}</div>
          <div className="value mono">{shortHash(outcome.flow_hash || manifest.flow_hash)}</div>
          <div className="note">{t("canonical AST + referenced Flows")}</div>
        </div>
        <div className="stat compact">
          <div className="label">{t("Registry hash")}</div>
          <div className="value mono">{shortHash(outcome.registry_hash || manifest.registry_hash)}</div>
          <div className="note">{t("provider {name}", { name: manifest.provider || "—" })}</div>
        </div>
        <div className="stat compact">
          <div className="label">{t("Events")}</div>
          <div className="value">{detail.trace.length}</div>
          <div className="note">trace.jsonl</div>
        </div>
        <div className="stat compact">
          <div className="label">{t("Screenshots")}</div>
          <div className="value">{screenshots.length}</div>
          <div className="note">{t("step-attached visuals")}</div>
        </div>
        <div className="stat compact">
          <div className="label">{t("Files")}</div>
          <div className="value">{files.length}</div>
          <div className="note">{formatBytes(totalFileSize)}</div>
        </div>
      </div>

      {comparePanel}
      {evidenceRows}

      {contexts.length ? (
        <Panel title="Contexts" hint={t("{count} context(s)", { count: contexts.length })} flush>
          <table>
            <thead>
              <tr>
                <th>{t("Context")}</th>
                <th>{t("Provider")}</th>
                <th>{t("Close")}</th>
                <th>{t("Failure capture")}</th>
                <th>{t("Artifacts")}</th>
              </tr>
            </thead>
            <tbody>
              {contexts.map((context, index) => {
                const closeText = context.close_error
                  ? context.close_error
                  : context.close
                    ? `${t(context.close.clean ? "clean" : "failed")}${
                        context.close.reason || context.close.notes
                          ? ` · ${context.close.reason || context.close.notes}`
                          : ""
                      }`
                    : "—";
                return (
                  <tr key={`${context.name}-${index}`}>
                    <td className="mono">{context.name || "—"}</td>
                    <td className="mono">{context.provider || "—"}</td>
                    <td>{closeText}</td>
                    <td className="mono">
                      {context.failure_capture == null
                        ? "—"
                        : truncateText(JSON.stringify(context.failure_capture), 120)}
                    </td>
                    <td className="mono">{context.artifacts || "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Panel>
      ) : null}

      {detail.recording ? (
        <Panel
          title="Recording"
          hint={t("{count} action(s) · {source}", {
            count: (detail.recording.document?.actions || []).length,
            source: detail.recording.source,
          })}
          flush
        >
          <RecordingTable recording={detail.recording} />
        </Panel>
      ) : null}

      <TracePanel
        runName={detail.name}
        otel={detail.otel}
        trace={detail.trace || []}
        screenshots={screenshots}
        onOpenImage={openImage}
      />

      <FilesPanel runName={detail.name} files={files} />

      <section className="panel">
        <details className="raw">
          <summary>{t("Manifest and outcome JSON")}</summary>
          <pre className="json">{JSON.stringify({ manifest: detail.manifest, outcome: detail.outcome }, null, 2)}</pre>
        </details>
      </section>

      {lightbox ? (
        <div
          className="lightbox"
          role="dialog"
          aria-modal="true"
          onClick={(event) => {
            if (event.target === event.currentTarget) setLightbox(null);
          }}
        >
          <figure>
            <div className="lightbox-head">
              <div className="lightbox-title">{lightbox.caption}</div>
              <div className="lightbox-actions">
                <a className="pill blue" href={lightbox.url} target="_blank" rel="noopener">
                  {t("Open original image")}
                </a>
                <button
                  type="button"
                  className="pill"
                  aria-label={t("Close preview")}
                  onClick={() => setLightbox(null)}
                >
                  ×
                </button>
              </div>
            </div>
            <img src={lightbox.url} alt={lightbox.caption} />
            {lightbox.meta ? <figcaption className="mono">{lightbox.meta}</figcaption> : null}
          </figure>
        </div>
      ) : null}
    </>
  );
}

function RecordingTable({ recording }: { recording: Record<string, any> }) {
  const { t } = useI18n();
  const actions = (recording.document?.actions || []) as Array<Record<string, any>>;
  const hasContext = actions.some((action) => action.context);
  if (!actions.length) return <div className="empty">{t("Recording has no Actions.")}</div>;
  return (
    <table>
      <thead>
        <tr>
          <th>#</th>
          <th>{t("Action")}</th>
          <th>{t("Pointer")}</th>
          {hasContext ? <th>{t("Context")}</th> : null}
          <th>{t("Status")}</th>
          <th>{t("Result / error")}</th>
        </tr>
      </thead>
      <tbody>
        {actions.map((action, index) => {
          const payload =
            action.status === "error"
              ? `${action.category || t("error")}: ${action.error || ""}`
              : JSON.stringify(action.result);
          return (
            <tr key={index}>
              <td className="num">{index + 1}</td>
              <td className="mono">{action.action || "—"}</td>
              <td className="mono">{action.pointer || "—"}</td>
              {hasContext ? <td className="mono">{action.context || "—"}</td> : null}
              <td>
                <Pill text={String(action.status || "unknown")} tone={statusTone(action.status)} />
              </td>
              <td>
                <details className="trace-detail">
                  <summary>{truncateText(payload, 100)}</summary>
                  <pre>{payload.slice(0, 20000)}</pre>
                </details>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
