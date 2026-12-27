import type { GraphDocument, GraphNode } from "../api/types";
import { useI18n } from "../i18n/I18nContext";
import {
  argsSignature,
  nodeCallText,
  nodeHeadline,
  nodePointerText,
  truncate,
} from "../views/explore/helpers";

export function FlowGraph({ graph }: { graph: GraphDocument }) {
  const { t, lang, localize } = useI18n();
  const nodeIds = new Set(graph.nodes.map((node) => node.id));
  const depth = new Map<string, number>([["$", 0]]);
  for (let pass = 0; pass < graph.nodes.length + 1; pass += 1) {
    let changed = false;
    for (const edge of graph.edges) {
      if (!depth.has(edge.from) || !nodeIds.has(edge.to)) continue;
      const next = (depth.get(edge.from) ?? 0) + 1;
      if ((depth.get(edge.to) ?? -1) < next && next <= graph.nodes.length) {
        depth.set(edge.to, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  for (const node of graph.nodes) if (!depth.has(node.id)) depth.set(node.id, 0);

  const groups = new Map<number, GraphNode[]>();
  for (const node of graph.nodes) {
    const level = depth.get(node.id) ?? 0;
    if (!groups.has(level)) groups.set(level, []);
    groups.get(level)!.push(node);
  }
  const nodeWidth = 372;
  const nodeHeight = 60;
  const gapX = 26;
  const gapY = 24;
  const pad = 22;
  let maxCols = 1;
  let maxLevel = 0;
  for (const [level, nodes] of groups) {
    maxCols = Math.max(maxCols, nodes.length);
    maxLevel = Math.max(maxLevel, level);
  }
  const width = Math.max(320, pad * 2 + maxCols * (nodeWidth + gapX) - gapX);
  const height = Math.max(104, pad * 2 + (maxLevel + 1) * (nodeHeight + gapY) - gapY);
  const positions = new Map<string, { x: number; y: number }>();
  for (const [level, nodes] of groups) {
    const rowWidth = nodes.length * (nodeWidth + gapX) - gapX;
    const startX = (width - rowWidth) / 2;
    nodes.forEach((node, index) => {
      positions.set(node.id, {
        x: startX + index * (nodeWidth + gapX),
        y: pad + level * (nodeHeight + gapY),
      });
    });
  }

  const edges = graph.edges.flatMap((edge, index) => {
    const from = positions.get(edge.from);
    const to = positions.get(edge.to);
    if (!from || !to || edge.from === edge.to) return [];
    let d: string;
    if (to.y > from.y) {
      const x1 = from.x + nodeWidth / 2;
      const y1 = from.y + nodeHeight;
      const x2 = to.x + nodeWidth / 2;
      const y2 = to.y - 3;
      const bend = Math.max(18, (y2 - y1) / 2);
      d = `M ${x1} ${y1} C ${x1} ${y1 + bend}, ${x2} ${y2 - bend}, ${x2} ${y2}`;
    } else {
      const x1 = from.x + nodeWidth / 2;
      const y1 = from.y + nodeHeight / 2;
      const x2 = to.x + nodeWidth / 2;
      const y2 = to.y + nodeHeight / 2;
      d = `M ${x1} ${y1} C ${x1 + 42} ${y1}, ${x2 - 42} ${y2}, ${x2} ${y2}`;
    }
    const kind = edge.kind || "next";
    const marker = kind === "next" ? "graph-arrow" : `graph-arrow-${kind}`;
    return [
      <path
        key={`${edge.from}-${edge.to}-${index}`}
        className={`graph-edge ${kind}`}
        d={d}
        markerEnd={`url(#${marker})`}
      />,
    ];
  });

  return (
    <div className="graph-wrap">
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={t("Flow graph")}>
        <defs>
          {["next", "call_flow", "finally", "branch"].map((kind) => {
            const id = kind === "next" ? "graph-arrow" : `graph-arrow-${kind}`;
            const cls = kind === "next" ? "graph-arrow" : `graph-arrow ${kind}`;
            return (
              <marker
                key={id}
                id={id}
                viewBox="0 0 10 10"
                refX={8}
                refY={5}
                markerWidth={7}
                markerHeight={7}
                orient="auto-start-reverse"
              >
                <path className={cls} d="M 0 1 L 9 5 L 0 9 Z" />
              </marker>
            );
          })}
        </defs>
        {edges}
        {graph.nodes.map((node) => {
          const position = positions.get(node.id);
          if (!position) return null;
          const headline = nodeHeadline(node, lang, t);
          const call = nodeCallText(node, t);
          const pointer = nodePointerText(node, t);
          const title = [
            node.id,
            node.kind,
            localize(node.description),
            node.assert_message,
            node.action ? `${node.action}(${argsSignature(node.args, t)})` : null,
            node.flow ? t("flow {id}", { id: node.flow }) : null,
            node.context ? t("context {name}", { name: node.context }) : null,
            node.bind ? t("bind {name}", { name: node.bind }) : null,
          ]
            .filter(Boolean)
            .join("\n");
          return (
            <g key={node.id} className={`graph-node ${node.kind}`}>
              <title>{title}</title>
              <rect x={position.x} y={position.y} width={nodeWidth} height={nodeHeight} rx={8} />
              <text className="label" x={position.x + 12} y={position.y + 18}>
                {truncate(headline, 56)}
              </text>
              <text className="call" x={position.x + 12} y={position.y + 34}>
                {truncate(call, 56)}
              </text>
              <text className="kind" x={position.x + 12} y={position.y + 49}>
                {truncate(pointer, 58)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
