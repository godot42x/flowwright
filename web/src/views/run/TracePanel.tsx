import { useEffect, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { Panel, Pill } from "../../components/Primitives";
import { useI18n } from "../../i18n/I18nContext";
import { statusTone } from "../../utils/format";
import { formatElapsed } from "../../utils/format";
import { formatDurationMs, buildTraceTree, groupTraceScreenshotsByStep, traceStepPointerCounts, type TraceTreeNode } from "./trace";
import { fileUrl, truncateText } from "./urls";

interface TracePanelProps {
  runName: string;
  otel: Record<string, any> | null | undefined;
  trace: any[];
  screenshots: Array<Record<string, any>>;
  onOpenImage: (url: string, caption: string, meta: string) => void;
}

function traceNodeTone(status: string): string {
  if (status === "error") return "red";
  if (status === "ok") return "green";
  return "";
}

export function TracePanel({ runName, otel, trace, screenshots, onOpenImage }: TracePanelProps) {
  const { t } = useI18n();
  const [document, setDocument] = useState<any | null>(null);
  const [error, setError] = useState(false);
  const [openMap, setOpenMap] = useState<Record<string, boolean>>({});
  const [loaded, setLoaded] = useState(false);

  // Load the raw OTel document once per run.
  const runKey = runName;
  useEffect(() => {
    if (!otel) {
      setLoaded(true);
      return;
    }
    let cancelled = false;
    api<any>(`/api/runs/${encodeURIComponent(runName)}/otel`)
      .then((doc) => {
        if (cancelled) return;
        setDocument(doc);
        setLoaded(true);
      })
      .catch(() => {
        if (cancelled) return;
        setError(true);
        setLoaded(true);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runKey]);

  if (!otel && (!trace || trace.length === 0)) return null;
  const hint = otel
    ? t("{source} · {spans} span(s) · {events} event(s) · {trace} trace event(s)", {
        source: otel.source,
        spans: otel.span_count,
        events: otel.event_count,
        trace: trace.length,
      })
    : t("{count} event(s)", { count: trace.length });

  let body: ReactNode;
  if (!otel) {
    body = <div className="panel-body">{traceTable(trace, t)}</div>;
  } else if (error) {
    body = <div className="panel-body">{traceTable(trace, t)}</div>;
  } else if (!loaded || !document) {
    body = (
      <div className="trace-host">
        <div className="loading trace-loading">{t("Loading trace tree…")}</div>
      </div>
    );
  } else {
    const problems = (document && document.problems) || otel.problems || [];
    const roots = buildTraceTree(document && document.document);
    const shotsByStep = groupTraceScreenshotsByStep(roots, screenshots);
    const stepPointerCounts = traceStepPointerCounts(roots);
    const allIds: string[] = [];
    const collect = (nodes: TraceTreeNode[]) => {
      for (const node of nodes) {
        allIds.push(node.spanId);
        collect(node.children);
      }
    };
    collect(roots);
    const setAll = (open: boolean) => {
      const next: Record<string, boolean> = {};
      for (const id of allIds) next[id] = open;
      setOpenMap(next);
    };
    body = (
      <>
        <div className="panel-body toolbar trace-toolbar">
          <a
            className="pill blue"
            href={`/api/runs/${encodeURIComponent(runName)}/otel`}
            target="_blank"
            rel="noopener"
          >
            {t("Raw OTLP/JSON")}
          </a>
          {problems.length ? (
            <Pill text={t("{count} validation problem(s)", { count: problems.length })} tone="red" />
          ) : (
            <Pill text={t("valid OTLP structure")} tone="green" />
          )}
          <button type="button" className="pill" onClick={() => setAll(true)}>
            {t("Expand all")}
          </button>
          <button type="button" className="pill" onClick={() => setAll(false)}>
            {t("Collapse all")}
          </button>
        </div>
        <div className="trace-host">
          {roots.length ? (
            <div className="trace-tree">
              {roots.map((node) => (
                <TraceNode
                  key={node.spanId}
                  runName={runName}
                  node={node}
                  shotsByStep={shotsByStep}
                  stepPointerCounts={stepPointerCounts}
                  depth={0}
                  openMap={openMap}
                  setOpenMap={setOpenMap}
                  onOpenImage={onOpenImage}
                />
              ))}
            </div>
          ) : (
            <div className="empty">{t("This trace has no spans.")}</div>
          )}
        </div>
      </>
    );
  }
  return (
    <Panel title="OTel / Trace" hint={hint} flush>
      {body}
    </Panel>
  );
}

function TraceNode({
  runName,
  node,
  shotsByStep,
  stepPointerCounts,
  depth,
  openMap,
  setOpenMap,
  onOpenImage,
}: {
  runName: string;
  node: TraceTreeNode;
  shotsByStep: Map<string, Array<Record<string, any>>>;
  stepPointerCounts: Map<string, number>;
  depth: number;
  openMap: Record<string, boolean>;
  setOpenMap: (updater: (current: Record<string, boolean>) => Record<string, boolean>) => void;
  onOpenImage: (url: string, caption: string, meta: string) => void;
}) {
  const { t } = useI18n();
  let shots = node.kind === "step" ? shotsByStep.get(node.pointer || node.label) || [] : [];
  if (shots.length && (stepPointerCounts.get(node.pointer || node.label) || 0) > 1) {
    const hasVisualEvent = node.events.some(
      (event) => event.name === "screenshot" || event.name === "artifact" || event.name === "evidence",
    );
    if (!hasVisualEvent) shots = [];
  }
  const subParts: string[] = [];
  if (node.kind !== "step" && node.pointer && node.pointer !== node.label) subParts.push(node.pointer);

  const rowChildren: ReactNode[] = [
    <span key="toggle" className="trace-toggle" aria-hidden="true" />,
    <span key="kind" className="trace-kind">
      {node.kind}
    </span>,
    <span key="main" className="trace-main">
      <span className="trace-name mono" title={node.name}>
        {node.label || "—"}
      </span>
      {subParts.length ? (
        <span className="trace-sub mono" title={subParts.join(" · ")}>
          {subParts.join(" · ")}
        </span>
      ) : null}
    </span>,
    <span key="right" className="trace-right">
      <Pill text={node.status || "unset"} tone={traceNodeTone(node.status)} />
      <span className="trace-duration mono">{formatDurationMs(node.durationMs)}</span>
      {shots.length ? (
        <span className="trace-shots">
          {shots.slice(0, 6).map((shot, index) => {
            const url = fileUrl(runName, String(shot.path));
            const label = String(shot.label || shot.name || shot.path);
            const meta = [shot.pointer, shot.step_id ? `id: ${shot.step_id}` : "", shot.path]
              .filter(Boolean)
              .join(" · ");
            return (
              <button
                key={`${shot.path}-${index}`}
                type="button"
                className="trace-shot"
                title={meta ? `${label} · ${meta}` : label}
                aria-label={t("Open screenshot {name}", { name: label })}
                data-shot-pointer={shot.pointer || ""}
                onClick={(event) => {
                  event.preventDefault();
                  event.stopPropagation();
                  onOpenImage(url, label, meta);
                }}
              >
                <img src={url} alt={label} loading="lazy" />
              </button>
            );
          })}
          {shots.length > 6 ? <span className="chip mono">{`+${shots.length - 6}`}</span> : null}
        </span>
      ) : null}
    </span>,
  ];

  const hasBody = node.children.length > 0 || node.events.length > 0;
  const defaultOpen = node.kind === "flow" && depth === 0;
  const isOpen = openMap[node.spanId] ?? defaultOpen;

  if (!hasBody) {
    return (
      <div className={`trace-node-leaf kind-${node.kind}`}>
        <div className="trace-row">{rowChildren}</div>
      </div>
    );
  }

  const body = (
    <div className="trace-body">
      {node.children.length ? (
        <div className="trace-children">
          {node.children.map((child) => (
            <TraceNode
              key={child.spanId}
              runName={runName}
              node={child}
              shotsByStep={shotsByStep}
              stepPointerCounts={stepPointerCounts}
              depth={depth + 1}
              openMap={openMap}
              setOpenMap={setOpenMap}
              onOpenImage={onOpenImage}
            />
          ))}
        </div>
      ) : null}
      {node.events.length ? (
        <details className="trace-event-group">
          <summary>{t("{count} event(s)", { count: node.events.length })}</summary>
          <div className="trace-events">
            {node.events.map((event, index) => {
              const payload = JSON.stringify(event.detail || {}, null, 2);
              const offsetMs = event.timeNs && node.startNs ? Math.max(0, (event.timeNs - node.startNs) / 1e6) : null;
              return (
                <details key={`${event.name}-${index}`} className="trace-event">
                  <summary>
                    <span className="trace-event-name mono">{event.name}</span>
                    {offsetMs != null ? (
                      <span className="trace-event-time mono">{`+${formatDurationMs(offsetMs)}`}</span>
                    ) : null}
                  </summary>
                  <pre>{payload.length > 20000 ? `${payload.slice(0, 20000)}…` : payload}</pre>
                </details>
              );
            })}
          </div>
        </details>
      ) : null}
    </div>
  );

  return (
    <details
      className={`trace-node kind-${node.kind}`}
      open={isOpen}
      onToggle={(event) => {
        const open = (event.currentTarget as HTMLDetailsElement).open;
        setOpenMap((current) => ({ ...current, [node.spanId]: open }));
      }}
    >
      <summary className="trace-row">{rowChildren}</summary>
      {body}
    </details>
  );
}

function traceTable(events: any[], t: (text: string, vars?: Record<string, string | number>) => string): ReactNode {
  if (!events || events.length === 0) return <div className="empty">{t("No trace events.")}</div>;
  const shown = events.slice(0, 800);
  return (
    <div>
      <table>
        <thead>
          <tr>
            <th>#</th>
            <th>{t("Kind")}</th>
            <th>{t("Pointer")}</th>
            <th>{t("Context")}</th>
            <th>{t("Action")}</th>
            <th>{t("Status")}</th>
            <th>{t("Detail")}</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((event, index) => {
            const detail = event.detail == null ? "" : JSON.stringify(event.detail, null, 2);
            const context =
              event.detail && typeof event.detail === "object" && event.detail.context
                ? String(event.detail.context)
                : "—";
            return (
              <tr key={index}>
                <td className="num">{index + 1}</td>
                <td className="mono">{event.kind || "—"}</td>
                <td className="mono">{event.pointer || "—"}</td>
                <td className="mono">{context}</td>
                <td className="mono">{event.action || "—"}</td>
                <td>{event.status ? <Pill text={event.status} tone={statusTone(event.status)} /> : ""}</td>
                <td>
                  {detail ? (
                    <details className="trace-detail">
                      <summary>{truncateText(detail.replace(/\s+/g, " "), 90)}</summary>
                      <pre>{detail.slice(0, 20000)}</pre>
                    </details>
                  ) : (
                    ""
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {events.length > shown.length ? (
        <div className="panel-body muted">
          {t("Showing {shown} of {total} events.", { shown: shown.length, total: events.length })}
        </div>
      ) : null}
    </div>
  );
}
