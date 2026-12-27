import type { ActionInfo, FlowRow, GraphNode } from "../../api/types";
import { localizeText, type Language } from "../../i18n";

export function flowHasProvider(flow: FlowRow | null | undefined): boolean {
  return Boolean(flow?.provider) || Boolean(flow?.contexts && flow.contexts.length > 0);
}

export function flowDestructiveActions(flow: FlowRow | null | undefined, actions: ActionInfo[]): string[] {
  const byName = new Map(actions.map((action) => [action.name, action]));
  return (flow?.danger || []).filter((name) => byName.get(name)?.danger === "destructive");
}

export function runnerFlowSelectable(flow: FlowRow, available: boolean): boolean {
  return Boolean(available && flow.runnable && flowHasProvider(flow));
}

export function truncate(value: string, length: number): string {
  if (value.length <= length) return value;
  return `${value.slice(0, Math.max(0, length - 1))}…`;
}

export function summarizeArgValue(value: unknown, t: (text: string, vars?: Record<string, string | number>) => string): string {
  if (Array.isArray(value)) {
    if (value.length === 0) return "[]";
    const simple = value.every((item) => ["string", "number", "boolean"].includes(typeof item));
    if (simple && value.length <= 3) return `[${value.map(String).join(", ")}]`;
    return t("[{count} items]", { count: value.length });
  }
  if (value && typeof value === "object") {
    const keys = Object.keys(value as Record<string, unknown>);
    const json = JSON.stringify(value);
    if (keys.length <= 2 && json.length <= 28) return json;
    return `{${t("{count} keys", { count: keys.length })}}`;
  }
  if (typeof value === "string") return value.length > 24 ? `${value.slice(0, 22)}…` : value;
  return String(value);
}

export function argsSignature(args: Record<string, unknown> | undefined, t: (text: string, vars?: Record<string, string | number>) => string): string {
  if (!args || typeof args !== "object") return "";
  const entries = Object.entries(args);
  if (!entries.length) return "";
  const parts = entries.slice(0, 3).map(([key, value]) => `${key}=${summarizeArgValue(value, t)}`);
  if (entries.length > 3) parts.push(t("+{count} more", { count: entries.length - 3 }));
  return parts.join(", ");
}

export function nodeCallText(node: GraphNode, t: (text: string, vars?: Record<string, string | number>) => string): string {
  if (node.id === "$") return node.flow ? t("flow {id}", { id: node.flow }) : "flow";
  if (node.action) {
    return `${node.action}(${argsSignature(node.args, t)})`;
  }
  if (node.flow) {
    return node.kind === "call_flow"
      ? t("call_flow {id}", { id: node.flow })
      : t("flow {id}", { id: node.flow });
  }
  return t(node.kind);
}

export function nodeHeadline(node: GraphNode, lang: Language, t: (text: string, vars?: Record<string, string | number>) => string): string {
  if (node.id === "$") return t("Flow start");
  const description = localizeText(lang, node.description);
  if (description) return description;
  if (node.assert_message) return node.assert_message;
  if (node.action) return node.action;
  if (node.flow) {
    return node.kind === "call_flow"
      ? t("Call flow {id}", { id: node.flow })
      : t("Flow {id}", { id: node.flow });
  }
  return t(node.kind);
}

export function nodePointerText(node: GraphNode, t: (text: string, vars?: Record<string, string | number>) => string): string {
  if (node.id === "$") return t("entry point");
  const context = node.context ? ` · ${t("context {name}", { name: node.context })}` : "";
  return `${node.id}${node.bind ? ` · ${t("bind {name}", { name: node.bind })}` : ""}${context}`;
}
