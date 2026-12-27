import { useCallback, useEffect, useMemo, useState, type Dispatch, type SetStateAction } from "react";
import { api, postJson } from "../api/client";
import type {
  ActionsSnapshot,
  CollectionRow,
  ExecutionsSummary,
  FlowDetail,
  FlowRow,
} from "../api/types";
import { ChipList, PageHead, Stat } from "../components/Primitives";
import { useI18n } from "../i18n/I18nContext";
import { localizedSearchText } from "../i18n";
import { useSelection } from "../state/console";
import { FlowTree } from "./explore/FlowTree";
import { FlowPreview } from "./explore/FlowPreview";
import { flowDestructiveActions, flowHasProvider, runnerFlowSelectable } from "./explore/helpers";

type GroupBy = "namespace" | "tag" | "collection";

interface OverviewData {
  workspace: { root: string; path: string | null; artifact_root: string | null; registry_version: string };
  flows: {
    total: number;
    runnable: number;
    reusable: number;
    unreachable?: string[];
    duplicates?: string[];
    cycles?: string[];
  };
  actions: {
    total: number;
    required_uncovered?: string[];
    waived?: unknown[];
    expired_waivers?: Array<{ action: string; expires: string }>;
    unmatched_required?: string[];
  };
  runs: { total: number; by_status: Record<string, number> };
  suites?: { total: number; ids: string[] };
  test_plans?: { total: number };
  [key: string]: unknown;
}

interface ExploreViewProps {
  onNavigate: (view: "explore" | "run" | "instances" | "history" | "actions") => void;
}

function initialFlowFromUrl(): string | null {
  try {
    return new URLSearchParams(window.location.search).get("flow");
  } catch {
    return null;
  }
}

export function ExploreView({ onNavigate }: ExploreViewProps) {
  const { t } = useI18n();
  const { selectedFlows, setFlowSelected, addFlows, invertFlows, clearSelection } = useSelection();
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [flows, setFlows] = useState<FlowRow[]>([]);
  const [collections, setCollections] = useState<CollectionRow[]>([]);
  const [actions, setActions] = useState<ActionsSnapshot | null>(null);
  const [executions, setExecutions] = useState<ExecutionsSummary | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [filter, setFilter] = useState("");
  const [tagFilter, setTagFilter] = useState<Set<string>>(() => new Set());
  const [collectionFilter, setCollectionFilter] = useState<string | null>(null);
  const [groupBy, setGroupBy] = useState<GroupBy>("namespace");
  const [runnableOnly, setRunnableOnly] = useState(false);
  const [showSelectedOnly, setShowSelectedOnly] = useState(false);
  const [collapsedTree, setCollapsedTree] = useState<Set<string>>(() => new Set());

  const [activeFlowId, setActiveFlowId] = useState<string | null>(initialFlowFromUrl);
  const [detail, setDetail] = useState<FlowDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoadError(null);
    try {
      const [nextOverview, nextFlows, nextCollections, nextActions, nextExecutions] = await Promise.all([
        api<OverviewData>("/api/overview"),
        api<{ flows: FlowRow[] }>("/api/flows"),
        api<{ collections: CollectionRow[] }>("/api/collections"),
        api<ActionsSnapshot>("/api/actions"),
        api<ExecutionsSummary>("/api/executions"),
      ]);
      setOverview(nextOverview);
      setFlows(nextFlows.flows || []);
      setCollections(nextCollections.collections || []);
      setActions(nextActions);
      setExecutions(nextExecutions);
    } catch (caught) {
      setLoadError(caught instanceof Error ? caught.message : String(caught));
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  useEffect(() => {
    if (!activeFlowId) {
      setDetail(null);
      setDetailError(null);
      setDetailLoading(false);
      return;
    }
    let cancelled = false;
    setDetailLoading(true);
    setDetailError(null);
    api<FlowDetail>(`/api/flows/${encodeURIComponent(activeFlowId)}`)
      .then((nextDetail) => {
        if (cancelled) return;
        setDetail(nextDetail);
        setDetailLoading(false);
      })
      .catch((caught: unknown) => {
        if (cancelled) return;
        setDetail(null);
        setDetailLoading(false);
        setDetailError(caught instanceof Error ? caught.message : String(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [activeFlowId]);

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
    for (const list of map.values()) list.sort();
    return map;
  }, [flows]);

  const actionsList = actions?.actions || [];
  const available = executions ? Boolean(executions.available) : true;
  const busy = Boolean(executions?.active);

  const tagCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const flow of flows) {
      for (const tag of flow.tags || []) counts.set(tag, (counts.get(tag) || 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [flows]);

  const collectionCounts = useMemo(() => {
    const map = new Map<string, number>();
    for (const collection of collections) {
      map.set(collection.key, collection.flow_count ?? (collection.flows || []).length);
    }
    let unclassified = 0;
    for (const flow of flows) {
      if (!(collectionsByFlow.get(flow.id) || []).length) unclassified += 1;
    }
    return { map, unclassified };
  }, [collections, collectionsByFlow, flows]);

  const visibleFlows = useMemo(() => {
    const search = filter.trim().toLowerCase();
    return flows.filter((flow) => {
      const tags = Array.isArray(flow.tags) ? flow.tags : [];
      for (const tag of tagFilter) if (!tags.includes(tag)) return false;
      if (runnableOnly && !flow.runnable) return false;
      if (showSelectedOnly && !selectedFlows.has(flow.id)) return false;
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
  }, [filter, tagFilter, runnableOnly, showSelectedOnly, selectedFlows, collectionFilter, collectionsByFlow, flows]);

  const selectedRunnerCount = flows.filter(
    (flow) => selectedFlows.has(flow.id) && flow.runnable && flowHasProvider(flow),
  ).length;

  const selectableVisible = visibleFlows.filter((flow) => runnerFlowSelectable(flow, available));
  const gaps = useMemo(() => {
    const result: Array<[string, string[], string]> = [];
    if (!overview) return result;
    if (overview.flows.unreachable?.length) result.push(["Unreachable Flows", overview.flows.unreachable, ""]);
    if (overview.flows.duplicates?.length) result.push(["Duplicate ids", overview.flows.duplicates, ""]);
    if (overview.flows.cycles?.length) result.push(["Cycles", overview.flows.cycles, "danger"]);
    if (overview.actions.required_uncovered?.length) {
      result.push(["Required, uncovered Actions", overview.actions.required_uncovered, "action"]);
    }
    if (overview.actions.expired_waivers?.length) {
      result.push([
        "Expired coverage waivers",
        overview.actions.expired_waivers.map((item) => `${item.action} (${item.expires})`),
        "danger",
      ]);
    }
    if (overview.actions.unmatched_required?.length) {
      result.push(["Required patterns matching no Action", overview.actions.unmatched_required, "danger"]);
    }
    return result;
  }, [overview]);

  async function startFlow(flowId: string) {
    setActionError(null);
    const flow = flows.find((item) => item.id === flowId);
    const destructive = flowDestructiveActions(flow, actionsList);
    if (
      destructive.length > 0 &&
      !window.confirm(t("Approve destructive Actions: {list}?", { list: destructive.join(", ") }))
    ) {
      return;
    }
    if (executions?.active) {
      onNavigate("run");
      return;
    }
    try {
      await postJson("/api/executions", { flows: [flowId], approvals: destructive });
      onNavigate("run");
    } catch (caught) {
      setActionError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  if (loadError) {
    return <div className="error-box fatal-error">{t("Console UI error: {message}", { message: loadError })}</div>;
  }
  if (!overview) {
    return <div className="empty">{t("Loading the workspace…")}</div>;
  }

  const activeFlow = flows.find((flow) => flow.id === activeFlowId) || null;
  const activeCallers = activeFlowId ? callersByFlow.get(activeFlowId) || [] : [];
  const planText = t(collections.length === 1 ? "1 test plan" : "{count} test plans", { count: collections.length });

  return (
    <>
      <PageHead
        title="Explore flows"
        sub="See how many Flows exist, group them by namespace, tag or test plan, then preview a Flow's design."
        badges={
          <button type="button" className="pill blue" onClick={() => void loadData()}>
            {t("Refresh")}
          </button>
        }
      />
      <div className="stat-grid">
        <Stat
          label="Flows"
          value={overview.flows.total}
          note={t("{runnable} runnable · {reusable} reusable", {
            runnable: overview.flows.runnable,
            reusable: overview.flows.reusable,
          })}
        />
        <Stat label="Test plans" value={collections.length} note={planText} />
        <Stat label="Tags" value={tagCounts.length} note="available as tree groups and filters" />
        <Stat
          label="Runs"
          value={overview.runs.total}
          note={Object.entries(overview.runs.by_status || {})
            .filter(([, count]) => count)
            .map(([status, count]) => `${count} ${t(status)}`)
            .join(" · ") || t("none")}
        />
      </div>

      <div className="explore-layout">
        <section className="panel tree-pane">
          <div className="panel-head">
            <h2>{t("Flow tree")}</h2>
            <span className="hint">{t("Group by namespace, tag or collection")}</span>
          </div>
          <div className="panel-body">
            <div className="search-box">
              <input
                type="search"
                id="explore-search"
                data-flow-search="true"
                placeholder={t("Filter by id, title, tag or path")}
                autoComplete="off"
                spellCheck={false}
                aria-label={t("Filter flows")}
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

              {collections.length > 0 || collectionCounts.unclassified > 0 ? (
                <div className="filter-group">
                  <div className="filter-label-col">
                    <label className="filter-label" htmlFor="collection-filter">
                      {t("Collection")}
                    </label>
                  </div>
                  <select
                    id="collection-filter"
                    className="filter-select"
                    data-filter-key="collection"
                    aria-label={t("Filter by collection")}
                    value={collectionFilter ?? ""}
                    onChange={(event) => setCollectionFilter(event.target.value || null)}
                  >
                    <option value="">{t("All flows ({count})", { count: flows.length })}</option>
                    {collections.map((collection) => {
                      const suffix = collection.legacy_matrix ? ` (${t("legacy matrix")})` : "";
                      return (
                        <option key={collection.key} value={collection.key}>
                          {`${t("Test plan")} · ${collection.id}${suffix} (${collectionCounts.map.get(collection.key) ?? 0})`}
                        </option>
                      );
                    })}
                    {collectionCounts.unclassified > 0 ? (
                      <option value="unclassified">
                        {`${t("Unclassified")} (${collectionCounts.unclassified})`}
                      </option>
                    ) : null}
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
                  ] as Array<[GroupBy, string]>).map(([value, label]) => (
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

              <div className="filter-options">
                <label className="check-label">
                  <input
                    type="checkbox"
                    data-filter-key="option:runnable"
                    checked={runnableOnly}
                    onChange={(event) => setRunnableOnly(event.target.checked)}
                  />
                  <span>{t("Runnable only")}</span>
                </label>
                <label className="check-label">
                  <input
                    type="checkbox"
                    data-filter-key="option:selected"
                    checked={showSelectedOnly}
                    onChange={(event) => setShowSelectedOnly(event.target.checked)}
                  />
                  <span>{t("Selected only")}</span>
                </label>
              </div>
            </div>

            <div className="toolbar tree-toolbar">
              <div className="toolbar-left">
                <button
                  type="button"
                  className="pill"
                  disabled={busy || !available}
                  onClick={() => addFlows(selectableVisible.map((flow) => flow.id))}
                >
                  {t("Select shown")}
                </button>
                <button
                  type="button"
                  className="pill"
                  disabled={busy || !available}
                  onClick={() => invertFlows(selectableVisible.map((flow) => flow.id))}
                >
                  {t("Invert shown")}
                </button>
                <button
                  type="button"
                  className="pill"
                  disabled={busy || !available || selectedFlows.size === 0}
                  onClick={clearSelection}
                >
                  {t("Clear")}
                </button>
              </div>
              <div className="toolbar-left">
                <span className="selected-count">
                  {t("{selected} selected · {shown} of {total} shown", {
                    selected: selectedRunnerCount,
                    shown: visibleFlows.length,
                    total: flows.length,
                  })}
                </span>
                <button
                  type="button"
                  className="pill blue"
                  disabled={busy || !available || selectedRunnerCount === 0}
                  onClick={() => onNavigate("run")}
                >
                  {t("Review in Run")}
                </button>
              </div>
            </div>

            <div className="tree-scroll">
              <div id="explore-tree" className="flow-tree">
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
                    busy={busy}
                    activeFlowId={activeFlowId}
                    selectedFlows={selectedFlows}
                    collapsedTree={collapsedTree}
                    setCollapsedTree={setCollapsedTree}
                    onSelectFlow={setActiveFlowId}
                    setFlowSelected={setFlowSelected}
                    addFlows={addFlows}
                    invertFlows={invertFlows}
                  />
                )}
              </div>
            </div>
          </div>
        </section>

        <div id="flow-preview" className="preview-pane">
          {actionError ? <div className="error-box">{actionError}</div> : null}
          {!activeFlowId ? (
            <section className="panel preview-empty">
              <strong>{t("Select a Flow to preview")}</strong>
              <span>{t("Its graph, steps, tags and collection membership will appear here.")}</span>
            </section>
          ) : detailError ? (
            <div className="error-box">{detailError}</div>
          ) : detailLoading || !detail || detail.flow.id !== activeFlowId ? (
            <section className="panel preview-empty">
              <strong>{t("Loading Flow preview…")}</strong>
              <span className="mono">{activeFlowId}</span>
            </section>
          ) : (
            <FlowPreview
              detail={detail}
              callers={activeCallers}
              actions={actionsList}
              collections={collectionsByFlow.get(activeFlowId) || []}
              selected={selectedFlows.has(activeFlowId)}
              setSelected={(selected) => setFlowSelected(activeFlowId, selected)}
              busy={busy}
              available={available}
              onRunFlow={() => void startFlow(activeFlowId)}
            />
          )}
        </div>
      </div>

      <details className="panel coverage-details">
        <summary>
          {gaps.length
            ? t("Coverage and declaration checks · {count} item(s) need attention", { count: gaps.length })
            : t("Coverage and declaration checks · all clear")}
        </summary>
        <div className="panel-body">
          {gaps.length ? (
            <dl className="kv">
              {gaps.map(([label, values, className]) => (
                <div key={label} style={{ display: "contents" }}>
                  <dt>{t(label)}</dt>
                  <dd>
                    <ChipList values={values} className={className} />
                  </dd>
                </div>
              ))}
            </dl>
          ) : (
            <div className="empty">{t("No coverage or declaration gaps detected.")}</div>
          )}
        </div>
      </details>
    </>
  );
}
