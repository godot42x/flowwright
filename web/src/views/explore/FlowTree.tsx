import type { Dispatch, SetStateAction } from "react";
import type { ActionInfo, FlowRow } from "../../api/types";
import { Chip, Pill } from "../../components/Primitives";
import { useI18n } from "../../i18n/I18nContext";
import { flowDestructiveActions, runnerFlowSelectable } from "./helpers";
import { allFlowsInNode, buildFlowTree, selectableFlowsInNode, type TreeNode } from "./buildTree";
import type { CollectionRow } from "../../api/types";

interface FlowTreeProps {
  flows: FlowRow[];
  groupBy: "namespace" | "tag" | "collection";
  collectionsByFlow: Map<string, CollectionRow[]>;
  callersByFlow: Map<string, string[]>;
  actions: ActionInfo[];
  available: boolean;
  busy: boolean;
  activeFlowId: string | null;
  selectedFlows: Set<string>;
  collapsedTree: Set<string>;
  setCollapsedTree: Dispatch<SetStateAction<Set<string>>>;
  onSelectFlow: (flowId: string) => void;
  setFlowSelected: (flowId: string, selected: boolean) => void;
  addFlows: (ids: Iterable<string>) => void;
  invertFlows: (ids: Iterable<string>) => void;
}

export function FlowTree({
  flows,
  groupBy,
  collectionsByFlow,
  callersByFlow,
  actions,
  available,
  busy,
  activeFlowId,
  selectedFlows,
  collapsedTree,
  setCollapsedTree,
  onSelectFlow,
  setFlowSelected,
  addFlows,
  invertFlows,
}: FlowTreeProps) {
  const { t, localize } = useI18n();
  const tree = buildFlowTree(flows, groupBy, collectionsByFlow, t);

  function toggleCollapsed(path: string) {
    setCollapsedTree((current) => {
      const next = new Set(current);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }

  function setSelected(checked: boolean, selectable: FlowRow[]) {
    if (checked) addFlows(selectable.map((flow) => flow.id));
    else invertFlows(selectable.filter((flow) => selectedFlows.has(flow.id)).map((flow) => flow.id));
  }

  function renderLeaf(flow: FlowRow, depth: number, parentPath: string) {
    const isReusable = !flow.runnable;
    const enabled = runnerFlowSelectable(flow, available);
    const title = localize(flow.title);
    const visibleTags = (flow.tags || []).slice(0, 1);
    const hiddenTags = (flow.tags || []).length - visibleTags.length;
    const danger = flowDestructiveActions(flow, actions);
    const callers = callersByFlow.get(flow.id) || [];
    const callerText = callers.length
      ? t("Called by: {list}", { list: callers.join(", ") })
      : t("not called");

    const titleLink = (
      <a
        href="#"
        className="flow-link flow-title"
        title={flow.id}
        onClick={(event) => {
          event.preventDefault();
          onSelectFlow(flow.id);
        }}
      >
        {title || flow.id}
      </a>
    );
    const idNode =
      !title || title === flow.id ? <span className="flow-id">{flow.id}</span> : null;

    return (
      <div
        key={`${parentPath}:${flow.id}`}
        className={`tree-row leaf${flow.id === activeFlowId ? " active" : ""}${isReusable ? " subflow" : ""}`}
        data-flow-id={flow.id}
        style={{ paddingLeft: `${2 + depth * 8}px` }}
      >
        <span className="tree-spacer" />
        {isReusable ? (
          <span className="tree-check placeholder" aria-hidden="true" />
        ) : (
          <label className="tree-check" title={t("Select {id}", { id: flow.id })}>
            <input
              type="checkbox"
              data-flow-id={flow.id}
              aria-label={t("Select {id}", { id: flow.id })}
              checked={selectedFlows.has(flow.id)}
              disabled={busy || !enabled}
              onChange={(event) => setFlowSelected(flow.id, event.target.checked)}
            />
          </label>
        )}
        {isReusable ? (
          <div className="tree-flow tree-flow-subflow">
            <div className="tree-flow-line">
              {titleLink}
              {idNode}
            </div>
            <div className="tree-called-by" title={callers.join(", ") || t("not called")}>
              {callerText}
            </div>
          </div>
        ) : (
          <div className="tree-flow">
            {titleLink}
            {idNode}
          </div>
        )}
        <div className="tree-meta">
          {isReusable ? <Pill text="reusable" tone="purple" /> : !flowHasProvider(flow) ? <Pill text="no provider" tone="yellow" /> : null}
          {visibleTags.length ? (
            <div className="chips">
              {visibleTags.map((tag) => (
                <Chip key={tag} text={tag} />
              ))}
              {hiddenTags > 0 ? <Chip text={`+${hiddenTags}`} /> : null}
            </div>
          ) : null}
          {danger.map((name) => (
            <Chip key={name} text={name} className="danger" />
          ))}
        </div>
      </div>
    );
  }

  function renderGroup(node: TreeNode, depth: number) {
    const isReusable = node.section === "reusable";
    const collapsed = collapsedTree.has(node.path);
    const selectable = isReusable
      ? []
      : selectableFlowsInNode(node, available, runnerFlowSelectable);
    const total = isReusable ? allFlowsInNode(node).length : selectable.length;
    const selected = selectable.filter((flow) => selectedFlows.has(flow.id)).length;
    const hasChildren = node.children.length > 0 || node.flows.length > 0;
    const toggle = hasChildren ? (
      <button
        type="button"
        className="tree-toggle"
        aria-label={collapsed ? t("Expand {label}", { label: node.label }) : t("Collapse {label}", { label: node.label })}
        aria-expanded={collapsed ? "false" : "true"}
        onClick={() => toggleCollapsed(node.path)}
      >
        {collapsed ? "▸" : "▾"}
      </button>
    ) : (
      <span className="tree-spacer" />
    );
    const checkCell = isReusable ? (
      <span className="tree-check placeholder" aria-hidden="true" />
    ) : (
      <label className="tree-check" title={t("Select group {label}", { label: node.label })}>
        <input
          type="checkbox"
          aria-label={node.path === "root" ? t("Select all shown Flows") : t("Select group {label}", { label: node.label })}
          checked={total > 0 && selected === total}
          disabled={busy || total === 0}
          ref={(element) => {
            if (element) element.indeterminate = selected > 0 && selected < total;
          }}
          onChange={(event) => setSelected(event.target.checked, selectable)}
        />
      </label>
    );
    const rows = [
      <div
        key={node.path}
        className={`tree-row group${node.path === "root" ? " root" : ""}${isReusable ? " reusable" : ""}`}
        data-tree-path={node.path}
        style={{ paddingLeft: `${2 + depth * 8}px` }}
      >
        {toggle}
        {checkCell}
        <span className="tree-label" title={node.title || node.label}>
          {node.label}
        </span>
        <span className="tree-count">{isReusable ? `${total}` : `${selected}/${total}`}</span>
      </div>,
    ];
    if (collapsed || !hasChildren) return rows;
    const childNodes = [...node.children].sort((a, b) => {
      if (a.path.startsWith("section:") && b.path.startsWith("section:")) {
        const rank = (value: TreeNode) => (value.section === "runnable" ? 0 : 1);
        return rank(a) - rank(b);
      }
      return a.label.localeCompare(b.label);
    });
    for (const flow of [...node.flows].sort((a, b) => a.id.localeCompare(b.id))) {
      rows.push(renderLeaf(flow, depth + 1, node.path));
    }
    for (const child of childNodes) rows.push(...renderGroup(child, depth + 1));
    return rows;
  }

  return <>{renderGroup(tree, 0)}</>;
}

function flowHasProvider(flow: FlowRow): boolean {
  return Boolean(flow.provider) || Boolean(flow.contexts && flow.contexts.length > 0);
}
