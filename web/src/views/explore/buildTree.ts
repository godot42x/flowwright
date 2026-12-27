import type { CollectionRow, FlowRow } from "../../api/types";

export type FlowKind = "runnable" | "reusable";

export interface TreeNode {
  path: string;
  label: string;
  title?: string;
  children: TreeNode[];
  flows: FlowRow[];
  section?: FlowKind;
}

type GroupBy = "namespace" | "tag" | "collection";
type Translate = (text: string, vars?: Record<string, string | number>) => string;

function makeNode(path: string, label: string, section: FlowKind, title?: string): TreeNode {
  return { path, label, title, children: [], flows: [], section };
}

function groupFlows(
  flows: FlowRow[],
  prefix: string,
  groupBy: GroupBy,
  collectionsByFlow: Map<string, CollectionRow[]>,
  t: Translate,
  section: FlowKind,
): TreeNode {
  const root = makeNode(`${prefix}:root`, t("All matching flows"), section);
  if (groupBy === "tag") {
    for (const flow of flows) {
      const tags = (flow.tags || []).filter(Boolean);
      if (!tags.length) {
        let node = root.children.find((item) => item.path === `${prefix}:tag:__untagged`);
        if (!node) {
          node = makeNode(`${prefix}:tag:__untagged`, t("Untagged"), section);
          root.children.push(node);
        }
        node.flows.push(flow);
        continue;
      }
      for (const tag of tags) {
        const path = `${prefix}:tag:${tag}`;
        let node = root.children.find((item) => item.path === path);
        if (!node) {
          node = makeNode(path, tag, section);
          root.children.push(node);
        }
        node.flows.push(flow);
      }
    }
    return root;
  }
  if (groupBy === "collection") {
    for (const flow of flows) {
      const collections = collectionsByFlow.get(flow.id) || [];
      if (!collections.length) {
        let node = root.children.find((item) => item.path === `${prefix}:collection:__unclassified`);
        if (!node) {
          node = makeNode(
            `${prefix}:collection:__unclassified`,
            t("Unclassified"),
            section,
            t("Flows that belong to no matrix or suite"),
          );
          root.children.push(node);
        }
        node.flows.push(flow);
      }
      for (const collection of collections) {
        const path = `${prefix}:collection:${collection.key}`;
        let node = root.children.find((item) => item.path === path);
        if (!node) {
          const suffix = collection.legacy_matrix ? ` (${t("legacy matrix")})` : "";
          node = makeNode(
            path,
            `${t("Test plan")} · ${collection.id}${suffix}`,
            section,
            collection.path || collection.id,
          );
          root.children.push(node);
        }
        node.flows.push(flow);
      }
    }
    return root;
  }
  for (const flow of flows) {
    const parts = String(flow.id).split(".").filter(Boolean);
    let node = root;
    let prefixParts = "";
    for (let index = 0; index < parts.length - 1; index += 1) {
      const segment = parts[index];
      prefixParts = prefixParts ? `${prefixParts}.${segment}` : segment;
      const path = `${prefix}:ns:${prefixParts}`;
      let child = node.children.find((item) => item.path === path);
      if (!child) {
        child = makeNode(path, segment, section);
        node.children.push(child);
      }
      node = child;
    }
    node.flows.push(flow);
  }
  return root;
}

export function buildFlowTree(
  flows: FlowRow[],
  groupBy: GroupBy,
  collectionsByFlow: Map<string, CollectionRow[]>,
  t: Translate,
): TreeNode {
  const root = makeNode("root", t("All matching flows"), "runnable");
  delete root.section;
  const sections: Array<{ kind: FlowKind; label: string; title: string }> = [
    {
      kind: "runnable",
      label: t("Runnable flows"),
      title: t("Flows with a run block that can be started from Run"),
    },
    {
      kind: "reusable",
      label: t("Reusable flows (not directly runnable)"),
      title: t("Flows without run, reused through call_flow"),
    },
  ];
  for (const section of sections) {
    const subset = flows.filter((flow) => (section.kind === "runnable" ? flow.runnable : !flow.runnable));
    if (!subset.length) continue;
    const inner = groupFlows(subset, section.kind, groupBy, collectionsByFlow, t, section.kind);
    root.children.push({
      path: `section:${section.kind}`,
      label: section.label,
      title: section.title,
      children: inner.children,
      flows: inner.flows,
      section: section.kind,
    });
  }
  return root;
}

export function allFlowsInNode(node: TreeNode, seen = new Set<string>(), output: FlowRow[] = []): FlowRow[] {
  for (const flow of node.flows) {
    if (!seen.has(flow.id)) {
      seen.add(flow.id);
      output.push(flow);
    }
  }
  for (const child of node.children) allFlowsInNode(child, seen, output);
  return output;
}

export function selectableFlowsInNode(
  node: TreeNode,
  available: boolean,
  isSelectable: (flow: FlowRow, available: boolean) => boolean,
  seen = new Set<string>(),
  output: FlowRow[] = [],
): FlowRow[] {
  for (const flow of node.flows) {
    if (isSelectable(flow, available) && !seen.has(flow.id)) {
      seen.add(flow.id);
      output.push(flow);
    }
  }
  for (const child of node.children) selectableFlowsInNode(child, available, isSelectable, seen, output);
  return output;
}
