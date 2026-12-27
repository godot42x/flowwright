export interface TraceEventNode {
  name: string;
  timeNs: number;
  detail: Record<string, unknown>;
}

export interface TraceTreeNode {
  index: number;
  spanId: string;
  parentId: string | null;
  kind: string;
  label: string;
  name: string;
  status: "ok" | "error" | "unset";
  startNs: number;
  endNs: number;
  durationMs: number;
  pointer: string;
  action: string;
  flowId: string;
  events: TraceEventNode[];
  children: TraceTreeNode[];
  parent: TraceTreeNode | null;
}

export function otelAttributes(attributes: unknown): Record<string, any> {
  const out: Record<string, any> = {};
  for (const attribute of (attributes as any[]) || []) {
    if (!attribute || typeof attribute !== "object") continue;
    const key = String(attribute.key || "");
    if (!key) continue;
    const value = attribute.value || {};
    let raw: any;
    if (Object.prototype.hasOwnProperty.call(value, "stringValue")) raw = value.stringValue;
    else if (Object.prototype.hasOwnProperty.call(value, "intValue")) raw = Number(value.intValue);
    else if (Object.prototype.hasOwnProperty.call(value, "doubleValue")) raw = Number(value.doubleValue);
    else if (Object.prototype.hasOwnProperty.call(value, "boolValue")) raw = Boolean(value.boolValue);
    else raw = "";
    out[key] = raw;
  }
  return out;
}

export function parseMaybeJson(value: unknown): unknown {
  if (typeof value !== "string") return value;
  const text = value.trim();
  if (!text || (text[0] !== "{" && text[0] !== "[")) return value;
  try {
    return JSON.parse(text);
  } catch {
    return value;
  }
}

function otelEventDetail(event: any): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(otelAttributes(event && event.attributes))) {
    out[key] = parseMaybeJson(value);
  }
  return out;
}

function traceNodeIsAncestor(candidate: TraceTreeNode, node: TraceTreeNode): boolean {
  let current = node.parent;
  while (current) {
    if (current === candidate) return true;
    current = current.parent;
  }
  return false;
}

function traceSortNodes(nodes: TraceTreeNode[]): void {
  nodes.sort((left, right) => left.startNs - right.startNs || left.index - right.index);
  for (const node of nodes) traceSortNodes(node.children);
}

export function buildTraceTree(document: any): TraceTreeNode[] {
  const spans: any[] = [];
  for (const resource of (document && document.resourceSpans) || []) {
    if (!resource || typeof resource !== "object") continue;
    for (const scope of resource.scopeSpans || []) {
      if (!scope || typeof scope !== "object") continue;
      for (const span of scope.spans || []) {
        if (span && typeof span === "object") spans.push(span);
      }
    }
  }
  const nodes: TraceTreeNode[] = [];
  const byId = new Map<string, TraceTreeNode>();
  spans.forEach((span, index) => {
    const rawName = String(span.name || "");
    const split = rawName.indexOf(" ");
    const kind = split > 0 ? rawName.slice(0, split) : "span";
    const label = split > 0 ? rawName.slice(split + 1) : rawName || "span";
    const attributes = otelAttributes(span.attributes);
    const startNs = Number(span.startTimeUnixNano) || 0;
    const parsedEnd = Number(span.endTimeUnixNano);
    const endNs = Number.isFinite(parsedEnd) ? Math.max(startNs, parsedEnd) : startNs;
    const code = span.status && typeof span.status === "object" ? Number(span.status.code) || 0 : 0;
    const node: TraceTreeNode = {
      index,
      spanId: String(span.spanId || `span-${index}`),
      parentId: span.parentSpanId ? String(span.parentSpanId) : null,
      kind,
      label: label || "span",
      name: rawName || "span",
      status: code === 1 ? "ok" : code === 2 ? "error" : "unset",
      startNs,
      endNs,
      durationMs: Math.max(0, endNs - startNs) / 1e6,
      pointer: String(attributes["flow.step.pointer"] || (kind === "step" ? label : "") || ""),
      action: String(attributes["flow.action.name"] || (kind === "action" ? label : "") || ""),
      flowId: String(attributes["flow.id"] || ""),
      events: (span.events || [])
        .filter((event: any) => event && typeof event === "object")
        .map((event: any, eventIndex: number) => ({
          name: String(event.name || `event-${eventIndex + 1}`),
          timeNs: Number(event.timeUnixNano) || startNs,
          detail: otelEventDetail(event),
        })),
      children: [],
      parent: null,
    };
    nodes.push(node);
    if (!byId.has(node.spanId)) byId.set(node.spanId, node);
  });
  const roots: TraceTreeNode[] = [];
  for (const node of nodes) {
    const parent = node.parentId ? byId.get(node.parentId) : null;
    if (parent && parent !== node) {
      node.parent = parent;
      parent.children.push(node);
    } else {
      roots.push(node);
    }
  }
  const callFlows = nodes
    .filter((node) => node.kind === "call_flow" && node.label)
    .sort((left, right) => left.endNs - left.startNs - (right.endNs - right.startNs));
  for (const callFlow of callFlows) {
    const target = callFlow.label;
    const candidates = nodes.filter(
      (node) =>
        node !== callFlow &&
        node.flowId === target &&
        node.startNs >= callFlow.startNs &&
        node.endNs <= callFlow.endNs &&
        !traceNodeIsAncestor(node, callFlow) &&
        !traceNodeIsAncestor(callFlow, node),
    );
    for (const node of candidates) {
      if (node.parent === callFlow) continue;
      if (node.parent) {
        const siblings = node.parent.children;
        const index = siblings.indexOf(node);
        if (index >= 0) siblings.splice(index, 1);
      } else {
        const index = roots.indexOf(node);
        if (index >= 0) roots.splice(index, 1);
      }
      node.parent = callFlow;
      callFlow.children.push(node);
    }
  }
  traceSortNodes(roots);
  return roots;
}

function collectTraceStepPointers(nodes: TraceTreeNode[], pointers: string[]): string[] {
  for (const node of nodes) {
    if (node.kind === "step" && node.pointer) pointers.push(node.pointer);
    if (node.children.length) collectTraceStepPointers(node.children, pointers);
  }
  return pointers;
}

export function groupTraceScreenshotsByStep(
  nodes: TraceTreeNode[],
  screenshots: Array<Record<string, any>> | undefined,
): Map<string, Array<Record<string, any>>> {
  const grouped = new Map<string, Array<Record<string, any>>>();
  if (!Array.isArray(screenshots) || !screenshots.length) return grouped;
  const pointers = collectTraceStepPointers(nodes, []).sort((left, right) => right.length - left.length);
  for (const shot of screenshots) {
    const shotPointer = String((shot && shot.pointer) || "");
    if (!shotPointer) continue;
    const owner = pointers.find((pointer) => shotPointer === pointer || shotPointer.startsWith(`${pointer}/`));
    if (!owner) continue;
    const rows = grouped.get(owner) || [];
    rows.push(shot);
    grouped.set(owner, rows);
  }
  return grouped;
}

export function traceStepPointerCounts(
  nodes: TraceTreeNode[],
  counts: Map<string, number> = new Map(),
): Map<string, number> {
  for (const node of nodes) {
    if (node.kind === "step" && node.pointer) {
      counts.set(node.pointer, (counts.get(node.pointer) || 0) + 1);
    }
    if (node.children.length) traceStepPointerCounts(node.children, counts);
  }
  return counts;
}

export function traceDurationSeconds(trace: any[] | undefined): number | null {
  if (!Array.isArray(trace) || !trace.length) return null;
  let started: number | null = null;
  let finished: number | null = null;
  let minimum: number | null = null;
  let maximum: number | null = null;
  for (const event of trace) {
    if (!event || typeof event !== "object") continue;
    const time = Number(event.time_unix_nano);
    if (!Number.isFinite(time) || time <= 0) continue;
    if (minimum == null || time < minimum) minimum = time;
    if (maximum == null || time > maximum) maximum = time;
    if (event.kind === "flow.start" && started == null) started = time;
    if (event.kind === "flow.end") finished = time;
  }
  if (started != null && finished != null && finished >= started) return (finished - started) / 1e9;
  if (finished != null && minimum != null && finished >= minimum) return (finished - minimum) / 1e9;
  if (minimum != null && maximum != null && maximum > minimum) return (maximum - minimum) / 1e9;
  return null;
}

export function formatDurationMs(ms: number | null | undefined): string {
  if (ms == null) return "—";
  const value = Number(ms);
  if (!Number.isFinite(value)) return "—";
  if (value >= 60000) return `${(value / 1000 / 60).toFixed(1)}m`;
  if (value >= 1000) return `${(value / 1000).toFixed(2)} s`;
  return `${value.toFixed(value < 10 ? 2 : 1)} ms`;
}
