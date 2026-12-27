import { useCallback, useEffect, useMemo, useState } from "react";
import { api, postJson } from "../api/client";
import type {
  ActionsSnapshot,
  CollectionRow,
  ExecutionJob,
  ExecutionItem,
  ExecutionsSummary,
  FlowRow,
} from "../api/types";
import { PageHead, Panel, Pill } from "../components/Primitives";
import { useI18n } from "../i18n/I18nContext";
import { localizedSearchText } from "../i18n";
import { useSelection } from "../state/console";
import { durationText, formatElapsed, statusTone } from "../utils/format";
import { FlowTree } from "./explore/FlowTree";
import { flowDestructiveActions, flowHasProvider } from "./explore/helpers";
import {
  LiveEventsPanel,
  LiveFlowsPanel,
  LivePathBlock,
  LivePhaseStrip,
  LiveStepBlock,
  LiveTimelinePanel,
  eventSummary,
  flowTitle,
  statusPill,
  stepDescription,
  type LiveProgress,
} from "./run/liveHelpers";

type ViewName = "explore" | "run" | "instances" | "history" | "actions";

interface RunViewProps {
  onNavigate: (view: ViewName) => void;
}

function openUrl(params: Record<string, string | null>): void {
  const url = new URL(window.location.href);
  for (const [key, value] of Object.entries(params)) {
    if (value == null) url.searchParams.delete(key);
    else url.searchParams.set(key, value);
  }
  window.location.assign(url.toString());
}

export function RunView({ onNavigate }: RunViewProps) {
  const { t, localize } = useI18n();
  const { selectedFlows, setFlowSelected, addFlows, invertFlows, clearSelection } = useSelection();
  const [flows, setFlows] = useState<FlowRow[]>([]);
  const [collections, setCollections] = useState<CollectionRow[]>([]);
  const [actions, setActions] = useState<ActionsSnapshot | null>(null);
  const [executions, setExecutions] = useState<ExecutionsSummary | null>(null);
  const [activeJob, setActiveJob] = useState<ExecutionJob | null>(null);
  const [completedJob, setCompletedJob] = useState<ExecutionJob | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [filter, setFilter] = useState("");
  const [tagFilter, setTagFilter] = useState<Set<string>>(() => new Set());
  const [collectionFilter, setCollectionFilter] = useState<string | null>(null);
  const [groupBy, setGroupBy] = useState<"namespace" | "tag" | "collection">("namespace");
  const [collapsedTree, setCollapsedTree] = useState<Set<string>>(() => new Set());
  const [approveDestructive, setApproveDestructive] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const applyExecutions = useCallback((data: ExecutionsSummary, previousId?: string | null) => {
    setExecutions(data);
    if (data.active) {
      setActiveJob(data.active);
      setCompletedJob(null);
    } else {
      setActiveJob(null);
      if (previousId) {
        const finished = (data.recent || []).find((job) => job.id === previousId);
        if (finished) setCompletedJob(finished);
      }
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api<{ flows: FlowRow[] }>("/api/flows"),
      api<{ collections: CollectionRow[] }>("/api/collections"),
      api<ActionsSnapshot>("/api/actions"),
      api<ExecutionsSummary>("/api/executions"),
    ])
      .then(([nextFlows, nextCollections, nextActions, nextExecutions]) => {
        if (cancelled) return;
        setFlows(nextFlows.flows || []);
        setCollections(nextCollections.collections || []);
        setActions(nextActions);
        applyExecutions(nextExecutions);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setLoadError(caught instanceof Error ? caught.message : String(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [applyExecutions]);

  const activeJobId = activeJob?.id ?? null;
  useEffect(() => {
    if (!activeJobId) return undefined;
    let cancelled = false;
    const timer = window.setInterval(() => {
      api<ExecutionsSummary>("/api/executions")
        .then((data) => {
          if (!cancelled) applyExecutions(data, activeJobId);
        })
        .catch(() => {});
    }, 400);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeJobId, applyExecutions]);

  const runnableFlows = useMemo(() => flows.filter((flow) => flow.runnable), [flows]);
  const actionsList = actions?.actions || [];
  const available = executions ? Boolean(executions.available) : false;

  const collectionsByFlow = useMemo(() => {
    const map = new Map<string, CollectionRow[]>();
    for (const collection of collections) {
      for (const flowId of collection.flows || []) {
        if (!map.has(flowId)) map.set(flowId, []);
        map.get(flowId)!.push(collection);
      }
    }
    return map;
  }, [collections]);

  const callersByFlow = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const flow of flows) {
      for (const target of flow.calls || []) {
        if (!map.has(target)) map.set(target, []);
        map.get(target)!.push(flow.id);
      }
    }
    return map;
  }, [flows]);

  const tagCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const flow of runnableFlows) {
      for (const tag of flow.tags || []) counts.set(tag, (counts.get(tag) || 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [runnableFlows]);

  const visibleFlows = useMemo(() => {
    const search = filter.trim().toLowerCase();
    return runnableFlows.filter((flow) => {
      const tags = flow.tags || [];
      for (const tag of tagFilter) if (!tags.includes(tag)) return false;
      if (collectionFilter) {
        const listed = collectionsByFlow.get(flow.id) || [];
        if (collectionFilter === "unclassified") {
          if (listed.length > 0) return false;
        } else if (!listed.some((collection) => collection.key === collectionFilter)) {
          return false;
        }
      }
      if (!search) return true;
      const collectionText = (collectionsByFlow.get(flow.id) || [])
        .map((collection) => `${collection.kind} ${collection.id}`)
        .join(" ");
      const searchable = [
        flow.id,
        localizedSearchText(flow.title),
        localizedSearchText(flow.description),
        flow.path || "",
        flow.suite || "",
        flow.provider || "",
        ...(flow.contexts || []).map((context) => `${context.name} ${context.provider || ""}`),
        collectionText,
        ...tags,
        ...(flow.requirements || []),
      ].join(" ");
      return searchable.toLowerCase().includes(search);
    });
  }, [filter, tagFilter, collectionFilter, runnableFlows, collectionsByFlow]);

  const selectableVisible = visibleFlows.filter((flow) => flowHasProvider(flow));
  const selectedRunFlows = runnableFlows.filter((flow) => selectedFlows.has(flow.id) && flowHasProvider(flow));
  const destructive = Array.from(
    new Set(selectedRunFlows.flatMap((flow) => flowDestructiveActions(flow, actionsList))),
  );

  useEffect(() => {
    if (destructive.length === 0) setApproveDestructive(false);
  }, [destructive.length]);

  async function startBatch() {
    setActionError(null);
    if (selectedRunFlows.length === 0) {
      setActionError(t("Select at least one runnable Flow."));
      return;
    }
    if (destructive.length > 0 && !approveDestructive) {
      setActionError(t("Check \"Approve destructive Actions\" before starting: {list}", { list: destructive.join(", ") }));
      return;
    }
    try {
      const response = await postJson<{ execution: ExecutionJob }>("/api/executions", {
        flows: selectedRunFlows.map((flow) => flow.id),
        approvals: destructive.length > 0 ? destructive : [],
      });
      const previous = executions || { schema: "flowwright.console.executions/v1", available: true, active: null, recent: [] };
      setExecutions({ ...previous, active: response.execution });
      setActiveJob(response.execution);
      setCompletedJob(null);
      setApproveDestructive(false);
    } catch (caught) {
      setActionError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  async function cancelExecution() {
    if (!activeJob) return;
    try {
      await postJson(`/api/executions/${encodeURIComponent(activeJob.id)}/cancel`, {});
      const data = await api<ExecutionsSummary>("/api/executions");
      applyExecutions(data, activeJob.id);
    } catch (caught) {
      setActionError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  if (loadError) {
    return <div className="error-box fatal-error">{t("Console UI error: {message}", { message: loadError })}</div>;
  }
  if (!executions) {
    return <div className="empty">{t("Loading the workspace…")}</div>;
  }

  const job = activeJob || executions.active;
  if (job) {
    return (
      <LiveExecutionView
        job={job}
        runs={executions.recent || []}
        flows={flows}
        onCancel={() => void cancelExecution()}
        onOpenRun={(name) => openUrl({ run: name, view: null, flow: null })}
        onSelectFlow={(flowId) => openUrl({ flow: flowId, view: null, run: null })}
      />
    );
  }
  if (completedJob) {
    return (
      <CompletedBatchView
        job={completedJob}
        flows={flows}
        onStartAnother={() => setCompletedJob(null)}
        onOpenHistory={() => onNavigate("history")}
        onOpenRun={(name) => openUrl({ run: name, view: null, flow: null })}
        onSelectFlow={(flowId) => openUrl({ flow: flowId, view: null, run: null })}
      />
    );
  }

  return (
    <>
      <PageHead
        title="Run a batch"
        sub="Select runnable Flows here; the queue runs them one at a time in managed workers."
        badges={
          <>
            <Pill text={t(available ? "execution ready" : "execution unavailable")} tone={available ? "green" : "yellow"} />
            <button type="button" className="pill" onClick={() => onNavigate("history")}>
              {t("Open history")}
            </button>
          </>
        }
      />
      {!available ? (
        <div className="error-box">
          {t("Execution unavailable: {reason}", {
            reason: t(executions.reason || "unknown reason"),
          })}
        </div>
      ) : null}
      {actionError ? <div className="error-box">{actionError}</div> : null}

      <div className="run-layout">
        <section className="panel tree-pane">
          <div className="panel-head">
            <h2>{t("Select Flows")}</h2>
            <span className="hint">{t("Group, filter, then check the runnable leaves")}</span>
          </div>
          <div className="panel-body">
            <div className="search-box">
              <input
                type="search"
                id="run-search"
                data-flow-search="true"
                placeholder={t("Filter by id, title, tag or path")}
                autoComplete="off"
                spellCheck={false}
                aria-label={t("Filter flows for the batch")}
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
              />
              <kbd aria-hidden="true">/</kbd>
            </div>

            <div className="filter-panel">
              {tagCounts.length > 0 ? (
                <div className="filter-group">
                  <div className="filter-label-col">
                    <span className="filter-label">{t("Tags")}</span>
                    {tagFilter.size ? <span className="filter-hint">{t("all match")}</span> : null}
                  </div>
                  <div className="filter-chips">
                    {tagCounts.map(([tag, count]) => {
                      const active = tagFilter.has(tag);
                      return (
                        <button
                          key={tag}
                          type="button"
                          className={`filter-chip${active ? " active" : ""}`}
                          data-filter-key={`tag:${tag}`}
                          aria-pressed={active ? "true" : "false"}
                          onClick={() =>
                            setTagFilter((current) => {
                              const next = new Set(current);
                              if (next.has(tag)) next.delete(tag);
                              else next.add(tag);
                              return next;
                            })
                          }
                        >
                          <span className="label">{tag}</span>
                          <span className="count">{count}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ) : null}

              {collections.length > 0 ? (
                <div className="filter-group">
                  <div className="filter-label-col">
                    <label className="filter-label" htmlFor="run-collection-filter">
                      {t("Collection")}
                    </label>
                  </div>
                  <select
                    id="run-collection-filter"
                    className="filter-select"
                    data-filter-key="collection"
                    aria-label={t("Filter by collection")}
                    value={collectionFilter ?? ""}
                    onChange={(event) => setCollectionFilter(event.target.value || null)}
                  >
                    <option value="">{t("All flows ({count})", { count: runnableFlows.length })}</option>
                    {collections.map((collection) => (
                      <option key={collection.key} value={collection.key}>
                        {`${t("Test plan")} · ${collection.id} (${(collection.flows || []).length})`}
                      </option>
                    ))}
                  </select>
                </div>
              ) : null}

              <div className="filter-group">
                <div className="filter-label-col">
                  <span className="filter-label">{t("Group by")}</span>
                </div>
                <div className="segmented" role="group" aria-label={t("Group flows in the tree")}>
                  {([
                    ["namespace", "Namespace"],
                    ["tag", "Tag"],
                    ["collection", "Collection"],
                  ] as Array<["namespace" | "tag" | "collection", string]>).map(([value, label]) => (
                    <button
                      key={value}
                      type="button"
                      className={groupBy === value ? "active" : ""}
                      data-filter-key={`group:${value}`}
                      aria-pressed={groupBy === value ? "true" : "false"}
                      onClick={() => setGroupBy(value)}
                    >
                      {t(label)}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="toolbar tree-toolbar">
              <div className="toolbar-left">
                <button
                  type="button"
                  className="pill"
                  disabled={!available}
                  onClick={() => addFlows(visibleFlows.filter((flow) => flowHasProvider(flow)).map((flow) => flow.id))}
                >
                  {t("Select shown")}
                </button>
                <button
                  type="button"
                  className="pill"
                  disabled={!available}
                  onClick={() => invertFlows(selectableVisible.map((flow) => flow.id))}
                >
                  {t("Invert shown")}
                </button>
                <button
                  type="button"
                  className="pill"
                  disabled={!available || selectedFlows.size === 0}
                  onClick={clearSelection}
                >
                  {t("Clear")}
                </button>
              </div>
              <div className="toolbar-left">
                <span className="selected-count">
                  {t("{selected} selected · {shown} of {total} shown", {
                    selected: selectedRunFlows.length,
                    shown: visibleFlows.length,
                    total: runnableFlows.length,
                  })}
                </span>
              </div>
            </div>

            <div className="tree-scroll">
              <div id="runner-tree" className="flow-tree">
                {visibleFlows.length === 0 ? (
                  <div className="empty">{t("No Flows match the current filters.")}</div>
                ) : (
                  <FlowTree
                    flows={visibleFlows}
                    groupBy={groupBy}
                    collectionsByFlow={collectionsByFlow}
                    callersByFlow={callersByFlow}
                    actions={actionsList}
                    available={available}
                    busy={!available}
                    activeFlowId={null}
                    selectedFlows={selectedFlows}
                    collapsedTree={collapsedTree}
                    setCollapsedTree={setCollapsedTree}
                    onSelectFlow={(flowId) => openUrl({ flow: flowId, view: null, run: null })}
                    setFlowSelected={setFlowSelected}
                    addFlows={addFlows}
                    invertFlows={invertFlows}
                  />
                )}
              </div>
            </div>
          </div>
        </section>

        <section className="panel run-summary">
          <div className="panel-head">
            <h2>{t("Batch queue")}</h2>
            <span className="hint">{t("serial · one Flow at a time")}</span>
          </div>
          <div className="panel-body">
            <div className="queue-list">
              {selectedRunFlows.length === 0 ? (
                <div className="queue-empty">
                  {t("No Flows selected yet. Check leaves in the tree to build the batch.")}
                </div>
              ) : (
                selectedRunFlows.map((flow, index) => (
                  <div key={flow.id} className="queue-item">
                    <span className="order">{String(index + 1).padStart(2, "0")}</span>
                    <div className="body">
                      <a
                        href="#"
                        className="flow-link title"
                        onClick={(event) => {
                          event.preventDefault();
                          openUrl({ flow: flow.id, view: null, run: null });
                        }}
                      >
                        {localize(flow.title) || flow.id}
                      </a>
                      <span className="id">{flow.id}</span>
                    </div>
                    <button
                      type="button"
                      className="pill red"
                      aria-label={t("Remove {id} from the batch", { id: flow.id })}
                      onClick={() => setFlowSelected(flow.id, false)}
                    >
                      {t("Remove")}
                    </button>
                  </div>
                ))
              )}
            </div>
            {destructive.length > 0 ? (
              <div className="approval-row">
                <label className="check-label">
                  <input
                    id="runner-approve"
                    type="checkbox"
                    checked={approveDestructive}
                    disabled={!available}
                    onChange={(event) => setApproveDestructive(event.target.checked)}
                  />
                  <span>{t("Approve destructive Actions: {list}", { list: destructive.join(", ") })}</span>
                </label>
              </div>
            ) : null}
            <div className="run-start-row">
              <button
                type="button"
                id="start-batch"
                className="pill blue big"
                disabled={!available || selectedRunFlows.length === 0}
                onClick={() => void startBatch()}
              >
                {selectedRunFlows.length
                  ? t("Start batch ({count})", { count: selectedRunFlows.length })
                  : t("Start batch")}
              </button>
              <span className="muted">{t("Approved destructive Actions apply to this batch only.")}</span>
            </div>
          </div>
        </section>
      </div>

    </>
  );
}

function LiveExecutionView({
  job,
  runs,
  flows,
  onCancel,
  onOpenRun,
  onSelectFlow,
}: {
  job: ExecutionJob;
  runs: ExecutionJob[];
  flows: FlowRow[];
  onCancel: () => void;
  onOpenRun: (runName: string) => void;
  onSelectFlow: (flowId: string) => void;
}) {
  const { t, localize } = useI18n();
  const totals = job.totals || {};
  const total = (job.flows || []).length;
  const finished =
    (totals.passed || 0) + (totals.failed || 0) + (totals.error || 0) + (totals.cancelled || 0);
  const failed = (totals.failed || 0) + (totals.error || 0);
  const percent = total ? Math.round((finished / total) * 100) : 0;
  const items = job.items || [];
  const activeItem = items.find((item) => item.status === "running");
  const progress = (activeItem?.progress || null) as LiveProgress | null;
  const current = progress?.current || null;

  return (
    <>
      <PageHead
        title="Live execution"
        sub={t("Batch {id} · managed serial queue", { id: job.id })}
        badges={
          <>
            {statusPill(job.status, t)}
            <Pill text={t("{finished}/{total} finished", { finished, total })} tone="mono" />
            <Pill text={durationText(job.duration_s)} tone="mono" />
            {failed ? <Pill text={t("{count} failed", { count: failed })} tone="red" /> : null}
            {totals.cancelled ? <Pill text={t("{count} cancelled", { count: totals.cancelled })} tone="purple" /> : null}
            <button type="button" className="pill red big" onClick={onCancel}>
              {t("Stop batch")}
            </button>
          </>
        }
      />

      <section className="panel">
        <div className="panel-body live-summary">
          <div className="progress-caption">
            <span>{t("{finished} of {total} Flows finished", { finished, total })}</span>
            <span className="mono">{`${percent}% · ${durationText(job.duration_s)}`}</span>
          </div>
          <div
            className="progress-track"
            role="progressbar"
            aria-label={t("Batch progress")}
            aria-valuemin={0}
            aria-valuemax={total || 1}
            aria-valuenow={finished}
          >
            <div className={`progress-fill${job.status === "cancelled" ? " failed" : ""}`} style={{ width: `${percent}%` }} />
          </div>
        </div>
      </section>

      <div className={`live-grid${progress ? "" : " single"}`}>
        <div className="live-main">
          <section className="panel live-active">
            {activeItem ? (
              <>
                <div className="label">{t("Currently running")}</div>
                <div className="flow-line">
                  <span className="flow-title">{flowTitle(activeItem.flow_id, flows, localize)}</span>
                  <span className="mono muted">{activeItem.flow_id}</span>
                  {statusPill("running", t)}
                  {progress?.elapsed_s != null ? (
                    <Pill text={t("Flow elapsed {elapsed}", { elapsed: formatElapsed(progress.elapsed_s) })} tone="mono" />
                  ) : null}
                </div>
                <LivePathBlock progress={progress} flows={flows} t={t} localize={localize} />
                <LivePhaseStrip progress={progress} t={t} />
                {current ? (
                  <LiveStepBlock
                    current={current}
                    progress={progress}
                    extraActive={(progress?.active || []).filter((entry) => entry.pointer !== current.pointer)}
                    flows={flows}
                    t={t}
                    localize={localize}
                  />
                ) : (
                  <div className="detail muted">
                    {progress
                      ? t("Phase: {phase}…", { phase: t(progress.phase || "") })
                      : t("Starting the Flow process…")}
                    {progress?.last_event ? (
                      <div className="step-note">
                        {t("Last event: {event}", { event: eventSummary(progress.last_event, t, localize) })}
                      </div>
                    ) : null}
                    {progress && progress.steps_started === 0 ? (
                      <div className="step-note">{t("No steps started yet.")}</div>
                    ) : null}
                  </div>
                )}
                {progress ? (
                  <div className="detail muted">
                    {t("Phase: {phase} · {finished} step(s) finished · {started} started", {
                      phase: t(progress.phase || "starting"),
                      finished: progress.steps_finished || 0,
                      started: progress.steps_started || 0,
                    })}
                  </div>
                ) : (
                  <div className="detail muted">{t("Waiting for the first progress event.")}</div>
                )}
              </>
            ) : (
              <>
                <div className="label">{t("Current Flow")}</div>
                <div className="muted">{t("No Flow is active right now.")}</div>
              </>
            )}
          </section>
          {activeItem ? <LiveTimelinePanel progress={progress} flows={flows} t={t} localize={localize} /> : null}
        </div>
        <div className="live-side">
          {activeItem && progress ? (
            <>
              <LiveFlowsPanel progress={progress} flows={flows} t={t} localize={localize} />
              <LiveEventsPanel progress={progress} flows={flows} t={t} localize={localize} />
            </>
          ) : null}
        </div>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2>{t("Batch items")}</h2>
          <span className="hint">{t("{count} Flow(s) · live state every 0.4s", { count: items.length })}</span>
        </div>
        <div className="live-items">
          {items.map((item, index) => (
            <LiveBatchItem
              key={`${item.flow_id}-${index}`}
              item={item}
              index={index}
              flows={flows}
              onOpenRun={onOpenRun}
              onSelectFlow={onSelectFlow}
            />
          ))}
        </div>
      </section>
      {runs.length ? null : null}
    </>
  );
}

function LiveBatchItem({
  item,
  index,
  flows,
  onOpenRun,
  onSelectFlow,
}: {
  item: ExecutionItem;
  index: number;
  flows: FlowRow[];
  onOpenRun: (runName: string) => void;
  onSelectFlow: (flowId: string) => void;
}) {
  const { t, localize } = useI18n();
  return (
    <div className={`live-item${item.status === "running" ? " running" : ""}`}>
      <div className="live-item-head">
        <span className="order">{String(index + 1).padStart(2, "0")}</span>
        <a
          href="#"
          className="flow-link flow-title"
          onClick={(event) => {
            event.preventDefault();
            onSelectFlow(item.flow_id);
          }}
        >
          {flowTitle(item.flow_id, flows, localize)}
        </a>
        <span className="flow-id">{item.flow_id}</span>
        <div className="right">
          {statusPill(item.status, t)}
          <span className="mono faint">{durationText(item.duration_s)}</span>
          {item.run_name ? (
            <button type="button" className="pill blue" onClick={() => onOpenRun(item.run_name!)}>
              {t("View run")}
            </button>
          ) : null}
        </div>
      </div>
      {item.status === "running" ? (
        item.progress?.current ? (
          <LiveStepBlock
            current={item.progress.current}
            progress={item.progress as LiveProgress}
            flows={flows}
            t={t}
            localize={localize}
          />
        ) : (
          <div className="detail muted">
            {item.progress ? t("Phase: {phase}…", { phase: t(item.progress.phase || "") }) : t("Starting…")}
          </div>
        )
      ) : item.status === "pending" ? (
        <div className="detail muted">{t("Queued — waiting for earlier Flows in the batch.")}</div>
      ) : null}
      {item.error ? (
        <div className="detail" style={{ color: "var(--red)" }}>
          {item.error}
        </div>
      ) : null}
    </div>
  );
}

function CompletedBatchView({
  job,
  flows,
  onStartAnother,
  onOpenHistory,
  onOpenRun,
  onSelectFlow,
}: {
  job: ExecutionJob;
  flows: FlowRow[];
  onStartAnother: () => void;
  onOpenHistory: () => void;
  onOpenRun: (runName: string) => void;
  onSelectFlow: (flowId: string) => void;
}) {
  const { t, localize } = useI18n();
  const totals = job.totals || {};
  const total = (job.flows || []).length;
  const finished =
    (totals.passed || 0) + (totals.failed || 0) + (totals.error || 0) + (totals.cancelled || 0);
  const failed = (totals.failed || 0) + (totals.error || 0);
  const cancelled = job.status === "cancelled";
  const percent = total ? Math.round((finished / total) * 100) : 0;
  return (
    <>
      <PageHead
        title={cancelled ? "Batch cancelled" : "Batch finished"}
        sub={t("Batch {id} · managed serial queue", { id: job.id })}
        badges={
          <>
            {statusPill(job.status, t)}
            <Pill text={t("{finished}/{total} finished", { finished, total })} tone="mono" />
            <Pill text={durationText(job.duration_s)} tone="mono" />
            {totals.failed ? <Pill text={t("{count} failed", { count: totals.failed })} tone="red" /> : null}
            {totals.error ? <Pill text={t("{count} error", { count: totals.error })} tone="yellow" /> : null}
          </>
        }
      />
      <div className="completed-actions">
        <button type="button" className="pill blue big" onClick={onStartAnother}>
          {t("Start another batch")}
        </button>
        <button type="button" className="pill big" onClick={onOpenHistory}>
          {t("Open run history")}
        </button>
      </div>
      <section className="panel">
        <div className="panel-body live-summary">
          <div className="progress-caption">
            <span>
              {failed
                ? t("{finished} of {total} Flows finished · {failed} need attention", { finished, total, failed })
                : t("{finished} of {total} Flows finished", { finished, total })}
            </span>
            <span className="mono">{`${percent}%`}</span>
          </div>
          <div
            className="progress-track"
            role="progressbar"
            aria-label={t("Batch result")}
            aria-valuemin={0}
            aria-valuemax={total || 1}
            aria-valuenow={finished}
          >
            <div className={`progress-fill${cancelled || failed ? " failed" : " done"}`} style={{ width: `${percent}%` }} />
          </div>
          {(job.approvals || []).length ? (
            <div className="muted">
              {t("Approved destructive Actions: {list}", { list: (job.approvals || []).join(", ") })}
            </div>
          ) : (
            <div className="muted">{t("No destructive Actions were approved for this batch.")}</div>
          )}
        </div>
      </section>
      <Panel title="Results" hint={t("{count} Flow(s)", { count: total })} flush>
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>Flow</th>
              <th>{t("Status")}</th>
              <th>{t("Exit")}</th>
              <th>{t("Time")}</th>
              <th>{t("Evidence")}</th>
              <th>{t("Detail")}</th>
            </tr>
          </thead>
          <tbody>
            {(job.items || []).map((item, index) => (
              <tr key={`${item.flow_id}-${index}`}>
                <td className="num">{index + 1}</td>
                <td>
                  <a
                    href="#"
                    className="flow-link"
                    onClick={(event) => {
                      event.preventDefault();
                      onSelectFlow(item.flow_id);
                    }}
                  >
                    {flowTitle(item.flow_id, flows, localize)}
                  </a>
                  <div className="mono faint">{item.flow_id}</div>
                </td>
                <td>{statusPill(item.status, t)}</td>
                <td className="num">{item.exit_code ?? "—"}</td>
                <td className="num">{durationText(item.duration_s)}</td>
                <td>
                  {item.run_name ? (
                    <button type="button" className="pill blue" onClick={() => onOpenRun(item.run_name!)}>
                      {t("View run")}
                    </button>
                  ) : (
                    "—"
                  )}
                </td>
                <td>{item.error ? <span className="muted">{item.error}</span> : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
    </>
  );
}
