import type { ReactNode } from "react";
import type { FlowRow } from "../../api/types";
import { Pill } from "../../components/Primitives";
import { formatElapsed, statusTone } from "../../utils/format";

type Translate = (text: string, vars?: Record<string, string | number>) => string;
type Localize = (value: unknown) => string;

export interface LiveProgress {
  phase?: string;
  phase_elapsed_s?: number;
  elapsed_s?: number;
  last_activity_s?: number | null;
  last_event?: Record<string, any> | null;
  current?: Record<string, any> | null;
  active?: Array<Record<string, any>>;
  steps?: Array<Record<string, any>>;
  recent_events?: Array<Record<string, any>>;
  flow_path?: { frames?: Array<Record<string, any>> };
  flow_progress?: Array<Record<string, any>>;
  steps_started?: number;
  steps_finished?: number;
  root_flow_id?: string | null;
}

export function flowTitle(flowId: string, flows: FlowRow[], localize: Localize): string {
  const flow = flows.find((item) => item.id === flowId);
  return flow && localize(flow.title) ? localize(flow.title) : flowId;
}

export function stepDescription(step: Record<string, any> | null | undefined, localize: Localize): string {
  if (!step) return "";
  const description = localize(step.description);
  if (description) return description;
  if (step.event) return `await ${step.event}`;
  return step.action || "";
}

export function statusPill(status: string | null | undefined, t: Translate): ReactNode {
  return <Pill key="status" text={t(status || "unknown")} tone={statusTone(status)} />;
}

export function stepStatusPill(status: string | null | undefined, t: Translate): ReactNode {
  if (status === "ok") return <Pill text={t("ok")} tone="green" />;
  return statusPill(status || "unknown", t);
}

export function eventSummary(event: Record<string, any> | null | undefined, t: Translate, localize: Localize): string {
  if (!event) return "";
  const description = localize(event.description);
  return [
    event.kind,
    event.context ? t("context {name}", { name: event.context }) : null,
    event.action,
    description && description !== event.action ? description : null,
    event.target && event.target !== event.action ? event.target : null,
    event.status && event.status !== "ok" ? t(event.status) : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

export function LivePathBlock({ progress, flows, t, localize }: { progress: LiveProgress | null | undefined; flows: FlowRow[]; t: Translate; localize: Localize }) {
  const frames = progress?.flow_path?.frames || [];
  if (!frames.length) return null;
  const children: ReactNode[] = [
    <span key="label" className="label">
      {t("Call path")}
    </span>,
  ];
  frames.forEach((frame, index) => {
    if (index > 0) {
      const via = frame.via;
      const viaText = via
        ? localize(via.description) || via.action || via.pointer || "—"
        : "—";
      children.push(
        <span key={`via-${index}`} className="live-path-via">
          <span className="mono faint">→</span>
          <span className="via-text">{viaText}</span>
          {via && via.pointer ? <span className="mono faint">{via.pointer}</span> : null}
        </span>,
      );
    }
    const title = localize(frame.title) || flowTitle(frame.flow_id, flows, localize);
    children.push(
      <span key={`frame-${index}`} className={`live-path-frame${frame.root ? " root" : ""}`}>
        <Pill text={t(frame.root ? "Root flow" : "Called flow")} tone={frame.root ? "mono" : "blue"} />
        <span className="flow-title">{title}</span>
        <span className="mono faint">{frame.flow_id || ""}</span>
        {frame.elapsed_s != null ? <span className="mono faint">{formatElapsed(frame.elapsed_s)}</span> : null}
      </span>,
    );
  });
  return <div className="live-path">{children}</div>;
}

export function LivePhaseStrip({ progress, t }: { progress: LiveProgress | null | undefined; t: Translate }) {
  if (!progress) return null;
  const phase = progress.phase || "starting";
  const phaseElapsed = Number(progress.phase_elapsed_s || 0);
  const idle = progress.last_activity_s == null ? null : Number(progress.last_activity_s);
  const stalled = idle != null && Number.isFinite(idle) && idle >= 8.0;
  const flowElapsed = Number(progress.elapsed_s || 0);
  return (
    <div className={`live-phase${stalled ? " stalled" : ""}`}>
      <div className="live-phase-head">
        <span className="label">{t("Phase")}</span>
        <span className="phase-name">{t(phase)}</span>
        <span className="phase-elapsed mono">{t("in this phase for {elapsed}", { elapsed: formatElapsed(phaseElapsed) })}</span>
      </div>
      <div className="live-phase-meta">
        <span className="mono">{t("Flow elapsed {elapsed}", { elapsed: formatElapsed(flowElapsed) })}</span>
        {idle != null && Number.isFinite(idle) ? (
          <span className="mono">{t("last event {elapsed} ago", { elapsed: formatElapsed(idle) })}</span>
        ) : null}
      </div>
      {stalled ? (
        <div className="phase-warning">
          {t("No new events for {elapsed} — likely waiting on the provider or a blocked action.", {
            elapsed: formatElapsed(idle),
          })}
        </div>
      ) : null}
    </div>
  );
}

export function LiveStepBlock({
  current,
  progress,
  extraActive = [],
  flows,
  t,
  localize,
}: {
  current: Record<string, any> | null | undefined;
  progress: LiveProgress | null | undefined;
  extraActive?: Array<Record<string, any>>;
  flows: FlowRow[];
  t: Translate;
  localize: Localize;
}) {
  if (!current) return null;
  const description = stepDescription(current, localize);
  const elapsed = Number(current.elapsed_s || 0);
  const long = elapsed >= 8.0;
  const idle = progress?.last_activity_s == null ? null : Number(progress.last_activity_s);
  const stalled = idle != null && Number.isFinite(idle) && idle >= 8.0;
  const event = progress?.last_event;
  const eventText = event
    ? `${eventSummary(event, t, localize)}${
        event.ago_s != null ? ` · ${t("{elapsed} ago", { elapsed: formatElapsed(event.ago_s) })}` : ""
      }`
    : null;
  const warning = stalled
    ? t("No new events for {elapsed} — likely waiting on the provider or a blocked action.", {
        elapsed: formatElapsed(idle),
      })
    : long
      ? t("This step has been active for {elapsed} — it may be waiting or stuck.", {
          elapsed: formatElapsed(elapsed),
        })
      : null;
  const note = eventText ? t("Last event: {event}", { event: eventText }) : t("Waiting for the step to finish");
  return (
    <div className={`live-step${long || stalled ? " long" : ""}`}>
      {description ? <div className="step-description">{description}</div> : null}
      <div className="step-line">
        {current.flow_id ? <span className="step-flow">{flowTitle(current.flow_id, flows, localize)}</span> : null}
        <span className="step-pointer">{current.pointer || "—"}</span>
        {current.context ? <Pill text={t("context {name}", { name: current.context })} tone="blue" /> : null}
        {current.action ? <span className="step-action">{current.action}</span> : null}
        <span className="step-time">{t("running {elapsed}", { elapsed: formatElapsed(elapsed) })}</span>
      </div>
      <div className="step-note">{note}</div>
      {warning ? <div className="step-warning">{warning}</div> : null}
      {extraActive.length ? (
        <div className="step-parallel">
          <span className="muted">{t("{count} other active step(s):", { count: extraActive.length })}</span>
          {extraActive.map((entry, index) => (
            <span key={`${entry.pointer}-${index}`} className="step-parallel-item">
              {stepDescription(entry, localize) ? (
                <span className="step-parallel-description">{stepDescription(entry, localize)}</span>
              ) : null}
              {entry.flow_id ? <span className="step-flow">{flowTitle(entry.flow_id, flows, localize)}</span> : null}
              <span className="step-pointer">{entry.pointer || "—"}</span>
              {entry.context ? <Pill text={t("context {name}", { name: entry.context })} tone="blue" /> : null}
              {entry.action ? <span className="step-action">{entry.action}</span> : null}
              <span className="step-time">{formatElapsed(entry.elapsed_s || 0)}</span>
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function LiveTimelinePanel({ progress, flows, t, localize }: { progress: LiveProgress | null | undefined; flows: FlowRow[]; t: Translate; localize: Localize }) {
  const steps = progress?.steps || [];
  const rootFlowId = progress?.root_flow_id;
  const rows = [...steps].reverse().map((record, index) => {
    const label = stepDescription(record, localize);
    const status = record.status || (record.active ? "running" : "ok");
    return (
      <div
        key={`${record.pointer}-${index}`}
        className={`live-timeline-row${record.active ? " running" : ""}${
          record.status === "failed" || record.status === "error" ? " failed" : ""
        }`}
      >
        <div className="timeline-head">
          {stepStatusPill(status, t)}
          {record.flow_id && record.flow_id !== rootFlowId ? (
            <span className="timeline-flow">{flowTitle(record.flow_id, flows, localize)}</span>
          ) : null}
          <span className="timeline-pointer mono">{record.pointer || "—"}</span>
          {record.context ? <Pill text={t("context {name}", { name: record.context })} tone="blue" /> : null}
          <span className="timeline-time mono">
            {record.active
              ? t("running {elapsed}", { elapsed: formatElapsed(record.elapsed_s || 0) })
              : t("done in {elapsed}", { elapsed: formatElapsed(record.elapsed_s || 0) })}
          </span>
        </div>
        <div className="timeline-description">{label || record.action || record.pointer || "—"}</div>
        {record.action && record.action !== label ? (
          <div className="timeline-action mono muted">{record.action}</div>
        ) : null}
        {record.error ? <div className="timeline-error">{record.error}</div> : null}
      </div>
    );
  });
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{t("Step timeline")}</h2>
        <span className="hint">{t("{count} step(s)", { count: steps.length })}</span>
      </div>
      <div className="live-timeline">
        {rows.length ? rows : <div className="empty">{t("No steps started yet.")}</div>}
      </div>
    </section>
  );
}

export function LiveFlowsPanel({ progress, flows, t, localize }: { progress: LiveProgress | null | undefined; flows: FlowRow[]; t: Translate; localize: Localize }) {
  const flowProgress = progress?.flow_progress || [];
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{t("Flows in this run")}</h2>
      </div>
      <div className="live-flows">
        {flowProgress.length ? (
          flowProgress.map((flow, index) => {
            const title = localize(flow.title) || flowTitle(flow.flow_id, flows, localize);
            return (
              <div key={`${flow.flow_id}-${index}`} className={`live-flow-row${flow.active ? " active" : ""}`}>
                <div className="live-flow-head">
                  <Pill text={t(flow.root ? "Root flow" : "Called flow")} tone={flow.root ? "mono" : "blue"} />
                  <span className="flow-title">{title}</span>
                  <span className="flow-id mono faint">{flow.flow_id}</span>
                  {flow.active ? statusPill("running", t) : null}
                </div>
                <div className="live-flow-meta mono muted">
                  {t("{finished}/{started} step(s) finished", {
                    finished: flow.steps_finished || 0,
                    started: flow.steps_started || 0,
                  })}
                </div>
                {flow.current ? (
                  <div className="live-flow-current">
                    {stepDescription(flow.current, localize) || flow.current.action || flow.current.pointer || "—"}
                    {flow.current.elapsed_s != null ? (
                      <span className="mono muted">
                        {t("running {elapsed}", { elapsed: formatElapsed(flow.current.elapsed_s || 0) })}
                      </span>
                    ) : null}
                  </div>
                ) : null}
              </div>
            );
          })
        ) : (
          <div className="empty">{t("No steps started yet.")}</div>
        )}
      </div>
    </section>
  );
}

export function LiveEventsPanel({ progress, flows, t, localize }: { progress: LiveProgress | null | undefined; flows: FlowRow[]; t: Translate; localize: Localize }) {
  const events = [...(progress?.recent_events || [])].reverse();
  const rootFlowId = progress?.root_flow_id;
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{t("Recent events")}</h2>
        <span className="hint">{t("{count} event(s)", { count: events.length })}</span>
      </div>
      <div className="live-events">
        {events.length ? (
          events.map((event, index) => {
            const description = localize(event.description);
            const flowName = event.flow_id && event.flow_id !== rootFlowId ? flowTitle(event.flow_id, flows, localize) : null;
            const hasDetail = description || event.action || event.target || event.context;
            return (
              <div key={`${event.at_s}-${event.kind}-${index}`} className="live-event-row">
                <div className="event-head">
                  <span className="event-time mono">+{formatElapsed(event.at_s || 0)}</span>
                  <span className="event-kind mono">{event.kind || "—"}</span>
                  {flowName ? <span className="event-flow">{flowName}</span> : null}
                  {event.status && event.status !== "ok" ? (
                    <Pill text={t(event.status)} tone={statusTone(event.status)} />
                  ) : null}
                  <span className="event-ago mono faint">
                    {t("{elapsed} ago", { elapsed: formatElapsed(event.ago_s || 0) })}
                  </span>
                </div>
                {hasDetail ? (
                  <div className="event-detail">
                    {description && description !== event.action ? (
                      <span className="event-description">{description}</span>
                    ) : null}
                    {event.action && event.action !== description ? <span className="mono">{event.action}</span> : null}
                    {event.target && event.target !== event.action ? (
                      <span className="mono faint">{event.target}</span>
                    ) : null}
                    {event.context ? <Pill text={t("context {name}", { name: event.context })} tone="blue" /> : null}
                  </div>
                ) : null}
              </div>
            );
          })
        ) : (
          <div className="empty">{t("No events yet.")}</div>
        )}
      </div>
    </section>
  );
}
