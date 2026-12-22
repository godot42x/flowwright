"use strict";

const state = {
  overview: null,
  flows: [],
  actions: null,
  runs: [],
  filter: "",
  activeFlow: null,
  activeRun: null,
  view: "overview",
  executions: null,
  activeExecution: null,
  selectedFlows: new Set(),
  tagFilter: new Set(),
  collapsedTree: new Set(),
  runnerTimer: null,
  runnerSync: null,
  runnerRenderTree: null,
};

const NS = "http://www.w3.org/2000/svg";

function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === "class") node.className = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) node.setAttribute(key, "");
    else if (value !== false && value != null) node.setAttribute(key, String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function svg(tag, attrs, ...children) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value != null) node.setAttribute(key, String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child != null) node.append(child);
  }
  return node;
}

function $(selector) {
  return document.querySelector(selector);
}

async function api(path, options) {
  const request = Object.assign({}, options || {});
  request.headers = Object.assign({ Accept: "application/json" }, request.headers || {});
  const response = await fetch(path, request);
  const text = await response.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error(`${path}: ${response.status} ${text.slice(0, 200)}`);
  }
  if (!response.ok) throw new Error(data.error || `${path}: ${response.status}`);
  return data;
}

function postJson(path, body) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function viewRoot() {
  return $("#view");
}

function pageHead(title, sub, ...badges) {
  return h(
    "div",
    { class: "page-head" },
    h("div", {}, h("h1", {}, title), sub ? h("div", { class: "sub" }, sub) : null),
    h("div", { class: "badges" }, ...badges)
  );
}

function pill(text, tone, extra) {
  return h("span", { class: `pill ${tone || ""} ${extra || ""}`.trim() }, text);
}

function statusTone(status) {
  if (status === "passed" || status === "completed") return "green";
  if (status === "failed" || status === "xpassed") return "red";
  if (status === "error") return "yellow";
  if (status === "running") return "blue";
  if (status === "skipped" || status === "xfailed" || status === "quarantined" || status === "cancelled") return "purple";
  return "";
}

function statusPill(status) {
  return pill(status || "unknown", statusTone(status));
}

function durationText(seconds) {
  if (seconds == null) return "—";
  const value = Number(seconds);
  if (!Number.isFinite(value)) return "—";
  if (value < 1) return `${Math.round(value * 1000)} ms`;
  return `${value.toFixed(2)} s`;
}

function totalsText(totals) {
  if (!totals) return "";
  return Object.entries(totals)
    .filter(([, count]) => count)
    .map(([key, count]) => `${count} ${key}`)
    .join(" · ") || "empty";
}

function stat(label, value, note) {
  return h(
    "div",
    { class: "stat" },
    h("div", { class: "label" }, label),
    h("div", { class: "value" }, value),
    note ? h("div", { class: "note", title: note }, note) : null
  );
}

function panel(title, hint, body, flush) {
  return h(
    "section",
    { class: "panel" },
    h("div", { class: "panel-head" }, h("h2", {}, title), hint ? h("span", { class: "hint" }, hint) : null),
    h("div", { class: `panel-body ${flush ? "flush" : ""}`.trim() }, body)
  );
}

function chip(text, className) {
  return h("span", { class: `chip ${className || ""}`.trim() }, text);
}

function chipList(values, className) {
  if (!values || values.length === 0) return chip("none", "blank");
  return h("div", { class: "chips" }, values.map((value) => chip(value, className)));
}

function kv(rows) {
  const list = h("dl", { class: "kv" });
  for (const [key, value] of rows) {
    if (value == null) continue;
    list.append(h("dt", {}, key), h("dd", {}, value));
  }
  return list;
}

function shortHash(value) {
  return value ? String(value).slice(0, 12) : "—";
}

function formatBytes(size) {
  if (size == null) return "—";
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTime(seconds) {
  if (!seconds) return "—";
  return new Date(seconds * 1000).toLocaleString();
}

function fileUrl(runName, path) {
  const encoded = path.split("/").map(encodeURIComponent).join("/");
  return `/api/runs/${encodeURIComponent(runName)}/file/${encoded}`;
}

function isImage(path) {
  return /\.(png|bmp|jpe?g|webp)$/i.test(path);
}

function setNav(view) {
  state.view = view;
  if (view !== "run") stopExecutionPolling();
  document.querySelectorAll("#nav button").forEach((button) => {
    button.classList.toggle("active", button.dataset.view === view);
  });
}

function stopExecutionPolling() {
  if (state.runnerTimer != null) {
    clearInterval(state.runnerTimer);
    state.runnerTimer = null;
  }
}

function startExecutionPolling() {
  stopExecutionPolling();
  state.runnerTimer = setInterval(refreshRunnerExecutions, 600);
}

function renderWorkspace() {
  const workspace = state.overview.workspace;
  $("#workspace").textContent = workspace.root;
  $("#artifact-root").textContent = workspace.artifact_root
    ? `evidence · ${workspace.artifact_root}`
    : "no artifact_root configured";
}

function renderFlowList() {
  const list = $("#flow-list");
  list.replaceChildren();
  const filter = state.filter.trim().toLowerCase();
  const flows = state.flows.filter((flow) => {
    if (!filter) return true;
    const searchable = [
      flow.id,
      flow.title || "",
      flow.path || "",
      flow.suite || "",
      ...(flow.tags || []),
      ...(flow.requirements || []),
    ].join(" ");
    return searchable.toLowerCase().includes(filter);
  });
  $("#flow-count").textContent = String(flows.length);
  if (flows.length === 0) {
    list.append(h("div", { class: "empty" }, "No Flows match."));
    return;
  }
  for (const flow of flows) {
    const active = flow.id === state.activeFlow ? " active" : "";
    list.append(
      h(
        "button",
        {
          class: `flow-item${active}`,
          type: "button",
          title: flow.path || flow.id,
          onclick: () => selectFlow(flow.id),
        },
        h("span", { class: `dot${flow.runnable ? " runnable" : ""}` }),
        h(
          "span",
          { class: "body" },
          h("span", { class: "title" }, flow.title || flow.id),
          h("span", { class: "id" }, flow.id, flow.runnable ? "" : " · reusable")
        )
      )
    );
  }
}

function selectFlow(flowId) {
  state.activeFlow = flowId;
  state.activeRun = null;
  setNav("");
  renderFlowList();
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, `Loading ${flowId}…`));
  api(`/api/flows/${encodeURIComponent(flowId)}`)
    .then(showFlow)
    .catch(renderError);
}

function showOverview() {
  state.activeFlow = null;
  state.activeRun = null;
  setNav("overview");
  renderFlowList();
  const overview = state.overview;
  const root = viewRoot();
  root.replaceChildren();
  root.append(
    pageHead(
      "Overview",
      overview.workspace.root,
      pill(`registry ${overview.workspace.registry_version || "—"}`, "mono"),
      h("button", { class: "pill blue", type: "button", onclick: refreshAll }, "Refresh")
    )
  );
  root.append(
    h(
      "div",
      { class: "grid-cards" },
      stat("Flows", overview.flows.total, `${overview.flows.runnable} runnable · ${overview.flows.reusable} reusable`),
      stat("Actions", overview.actions.total, `${overview.actions.required_uncovered.length} required uncovered · ${(overview.actions.waived || []).length} waived`),
      stat("Suites", (overview.suites || {}).total || 0, ((overview.suites || {}).ids || []).join(", ") || "none"),
      stat("Runs", overview.runs.total, statusSummary(overview.runs.by_status)),
      stat("Roots", overview.workspace.roots.length, overview.workspace.artifact_root || "no artifact root")
    )
  );

  const gaps = [];
  if (overview.flows.unreachable.length) gaps.push(["Unreachable Flows", overview.flows.unreachable, ""]);
  if (overview.flows.duplicates.length) gaps.push(["Duplicate ids", overview.flows.duplicates, ""]);
  if (overview.flows.cycles.length) gaps.push(["Cycles", overview.flows.cycles, "danger"]);
  if (overview.actions.required_uncovered.length) {
    gaps.push(["Required, uncovered Actions", overview.actions.required_uncovered, "action"]);
  }
  if ((overview.actions.expired_waivers || []).length) {
    gaps.push([
      "Expired coverage waivers",
      overview.actions.expired_waivers.map((item) => `${item.action} (${item.expires})`),
      "danger",
    ]);
  }
  if ((overview.actions.unmatched_required || []).length) {
    gaps.push(["Required patterns matching no Action", overview.actions.unmatched_required, "danger"]);
  }
  const gapBody = gaps.length
    ? h(
        "div",
        { class: "kv" },
        ...gaps.flatMap(([label, values, className]) => [
          h("dt", {}, label),
          h("dd", {}, chipList(values, className)),
        ])
      )
    : h("div", { class: "empty" }, "No coverage gaps.");

  root.append(panel("Coverage gaps", "derived from the workspace index", gapBody));
  const suites = (overview.suites || {}).items || [];
  if (suites.length) {
    root.append(panel("Suites", `${suites.length} declared`, suitesTable(suites), true));
  }
  const matrices = (overview.matrices || {}).items || [];
  if (matrices.length) {
    root.append(panel("Matrices", `${overview.matrices.total} result(s)`, matricesTable(matrices), true));
  }
  const suiteResults = (overview.suite_results || {}).items || [];
  if (suiteResults.length) {
    root.append(panel("Suite runs", `${overview.suite_results.total} result(s)`, suiteResultsTable(suiteResults), true));
  }
  root.append(panel("Recent runs", "newest evidence directories", runsTable(overview.runs.recent), true));
}

function suitesTable(rows) {
  const body = h("tbody");
  for (const suite of rows) {
    const modifiers = Object.entries(suite.modifiers || {})
      .map(([flowId, kind]) => `${kind}: ${flowId}`)
      .join(", ");
    const lifecycle = [
      (suite.setup || []).length ? `setup: ${suite.setup.join(", ")}` : "",
      (suite.teardown || []).length ? `teardown: ${suite.teardown.join(", ")}` : "",
      modifiers,
    ].filter(Boolean).join(" · ") || "none";
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "mono" }, suite.id),
        h("td", {}, chipList(suite.tags || [], "mono")),
        h("td", {}, chipList(suite.flows || [], "action")),
        h("td", { class: "muted" }, lifecycle),
        h("td", { class: "mono" }, suite.path || "—")
      )
    );
  }
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h("tr", {}, h("th", {}, "Suite"), h("th", {}, "Tags"), h("th", {}, "Flows"), h("th", {}, "Lifecycle"), h("th", {}, "Path"))
    ),
    body
  );
}

function statusSummary(byStatus) {
  const parts = Object.entries(byStatus || {});
  if (!parts.length) return "no evidence yet";
  return parts.map(([status, count]) => `${count} ${status}`).join(" · ");
}

function runsTable(rows) {
  if (!rows || rows.length === 0) {
    return h("div", { class: "empty" }, "No runs under artifact_root.");
  }
  const body = h("tbody");
  for (const run of rows) {
    body.append(
      h(
        "tr",
        { class: "clickable", onclick: () => showRun(run.name) },
        h("td", {}, statusPill(run.status)),
        h("td", { class: "mono" }, run.flow_id || "—"),
        h("td", { class: "mono" }, run.name),
        h("td", { class: "num" }, run.exit_code ?? "—"),
        h("td", { class: "mono" }, shortHash(run.flow_hash)),
        h("td", { class: "muted" }, formatTime(run.modified))
      )
    );
  }
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h(
        "tr",
        {},
        h("th", {}, "Status"),
        h("th", {}, "Flow"),
        h("th", {}, "Evidence"),
        h("th", {}, "Exit"),
        h("th", {}, "Flow hash"),
        h("th", {}, "Time")
      )
    ),
    body
  );
}

function matricesTable(rows) {
  if (!rows || rows.length === 0) {
    return h("div", { class: "empty" }, "No matrix summaries under artifact_root.");
  }
  const body = h("tbody");
  for (const row of rows) {
    const shard = row.shard ? `${row.shard.index}/${row.shard.count}` : "all";
    body.append(
      h(
        "tr",
        { class: "clickable", onclick: () => showMatrix(row.name) },
        h("td", {}, pill(`exit ${row.exit_code ?? "—"}`, row.exit_code === 0 ? "green" : row.exit_code === 1 ? "red" : "yellow")),
        h("td", { class: "mono" }, row.name),
        h("td", { class: "mono" }, shortHash(row.matrix_id)),
        h("td", { class: "num" }, row.cell_count ?? 0),
        h("td", {}, totalsText(row.totals)),
        h("td", { class: "mono" }, shard),
        h("td", { class: "muted" }, formatTime(row.modified))
      )
    );
  }
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h("tr", {}, h("th", {}, "Exit"), h("th", {}, "Result"), h("th", {}, "Matrix"), h("th", {}, "Cells"), h("th", {}, "Totals"), h("th", {}, "Shard"), h("th", {}, "Time"))
    ),
    body
  );
}

function suiteResultsTable(rows) {
  if (!rows || rows.length === 0) {
    return h("div", { class: "empty" }, "No suite results under artifact_root.");
  }
  const body = h("tbody");
  for (const row of rows) {
    body.append(
      h(
        "tr",
        { class: "clickable", onclick: () => showSuiteResult(row.name) },
        h("td", {}, pill(`exit ${row.exit_code ?? "—"}`, row.exit_code === 0 ? "green" : row.exit_code === 1 ? "red" : "yellow")),
        h("td", { class: "mono" }, row.id || "—"),
        h("td", {}, row.title || "—"),
        h("td", {}, chipList(row.tags || [], "mono")),
        h("td", { class: "num" }, row.entry_count ?? 0),
        h("td", {}, totalsText(row.totals)),
        h("td", { class: "mono" }, row.name),
        h("td", { class: "muted" }, formatTime(row.modified))
      )
    );
  }
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h("tr", {}, h("th", {}, "Exit"), h("th", {}, "Suite"), h("th", {}, "Title"), h("th", {}, "Tags"), h("th", {}, "Entries"), h("th", {}, "Totals"), h("th", {}, "Evidence"), h("th", {}, "Time"))
    ),
    body
  );
}

function showFlow(detail) {
  const flow = detail.flow;
  const inventory = detail.inventory;
  const run = flow.run || {};
  const root = viewRoot();
  root.replaceChildren();
  const title = flow.title || flow.id;
  root.append(
    pageHead(
      title,
      flow.description || null,
      pill(inventory.runnable ? "runnable" : "reusable", inventory.runnable ? "green" : "purple"),
      run.provider ? pill(`provider ${run.provider}`, "blue") : null,
      inventory.runnable && run.provider
        ? h("button", { class: "pill blue", type: "button", onclick: () => startFlow(flow.id) }, "Run Flow")
        : null,
      flow.suite ? pill(`suite ${flow.suite}`, "mono") : null,
      ...(inventory.tags || []).map((tag) => pill(`tag ${tag}`, "mono")),
      ...(inventory.requirements || []).map((name) => pill(`requires ${name}`, "blue"))
    )
  );
  root.append(
    h(
      "div",
      { class: "grid-cards" },
      stat("Steps", detail.graph.nodes.length - 1, `${detail.graph.actions.length} Actions`),
      stat("Actions", inventory.actions.length, inventory.actions.join(", ") || "none"),
      stat("Calls", inventory.calls.length, inventory.calls.join(", ") || "none"),
      stat("Covers", (inventory.covers || []).length, (inventory.covers || []).join(", ") || "none")
    )
  );

  root.append(
    panel(
      "Identity",
      null,
      kv([
        ["Flow id", h("span", { class: "mono" }, flow.id)],
        ["Path", h("span", { class: "mono" }, detail.path)],
        ["Provider", run.provider || "—"],
        ["Suite", inventory.suite || "—"],
        ["Tags", chipList(inventory.tags || [])],
        ["Requirements", chipList(inventory.requirements || [])],
        ["Covers", chipList(inventory.covers || [])],
        ["Danger closure", chipList(inventory.danger || [], "danger")],
      ])
    )
  );

  root.append(panel("Graph", `${detail.graph.nodes.length - 1} step node(s)`, graphView(detail.graph)));
  root.append(panel("Steps", "pointer order", stepList(detail.graph), true));

  const raw = h("details", { class: "raw" }, h("summary", {}, "Flow document"));
  raw.append(h("pre", { class: "json" }, JSON.stringify(flow, null, 2)));
  root.append(h("section", { class: "panel" }, raw));
}

function graphView(graph) {
  const depth = new Map([["$", 0]]);
  for (let pass = 0; pass < graph.nodes.length; pass += 1) {
    let changed = false;
    for (const edge of graph.edges) {
      if (!depth.has(edge.from)) continue;
      const next = depth.get(edge.from) + 1;
      if ((depth.get(edge.to) ?? -1) < next) {
        depth.set(edge.to, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  for (const node of graph.nodes) if (!depth.has(node.id)) depth.set(node.id, 0);

  const groups = new Map();
  for (const node of graph.nodes) {
    const level = depth.get(node.id);
    if (!groups.has(level)) groups.set(level, []);
    groups.get(level).push(node);
  }

  const nodeWidth = 190;
  const nodeHeight = 32;
  const gapX = 72;
  const gapY = 14;
  const pad = 18;
  const positions = new Map();
  let rows = 0;
  let levels = 0;
  for (const [level, nodes] of groups) {
    levels = Math.max(levels, level + 1);
    rows = Math.max(rows, nodes.length);
    nodes.forEach((node, index) => {
      positions.set(node.id, { x: pad + level * (nodeWidth + gapX), y: pad + index * (nodeHeight + gapY) });
    });
  }
  const width = pad * 2 + levels * (nodeWidth + gapX) - gapX;
  const height = pad * 2 + Math.max(rows, 1) * (nodeHeight + gapY) - gapY;
  const picture = svg("svg", { width: Math.max(width, 240), height: Math.max(height, 80), viewBox: `0 0 ${Math.max(width, 240)} ${Math.max(height, 80)}` });

  for (const edge of graph.edges) {
    const from = positions.get(edge.from);
    const to = positions.get(edge.to);
    if (!from || !to) continue;
    const x1 = from.x + nodeWidth;
    const y1 = from.y + nodeHeight / 2;
    const x2 = to.x;
    const y2 = to.y + nodeHeight / 2;
    const bend = Math.max(24, (x2 - x1) / 2);
    picture.append(
      svg("path", {
        class: `graph-edge ${edge.kind}`,
        d: `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`,
      })
    );
  }

  for (const node of graph.nodes) {
    const position = positions.get(node.id);
    const label = node.action || node.flow || (node.kind === "flow" ? node.flow || "flow" : node.kind);
    const title = `${node.id} · ${node.kind}${node.action ? ` · ${node.action}` : ""}`;
    const group = svg(
      "g",
      { class: `graph-node ${node.kind}` },
      svg("title", {}, title),
      svg("rect", { x: position.x, y: position.y, width: nodeWidth, height: nodeHeight, rx: 7 }),
      svg("text", { class: "label", x: position.x + 10, y: position.y + 13 }, truncate(label, 25)),
      svg("text", { class: "kind", x: position.x + 10, y: position.y + 26 }, truncate(node.id === "$" ? "flow root" : node.id, 30))
    );
    picture.append(group);
  }

  return h("div", { class: "graph-wrap" }, picture);
}

function truncate(value, length) {
  const text = String(value);
  return text.length > length ? `${text.slice(0, length - 1)}…` : text;
}

function stepList(graph) {
  const list = h("div", { class: "step-list" });
  for (const node of graph.nodes) {
    if (node.id === "$") continue;
    const indent = Math.max(0, node.id.split("/").length - 2);
    const meta = h("div", { class: "step-meta" });
    if (node.danger && node.danger !== "none") meta.append(pill(node.danger, "red"));
    for (const effect of node.effects || []) meta.append(pill(effect, "mono"));
    list.append(
      h(
        "div",
        { class: "step-row" },
        h(
          "div",
          { class: "step-main", style: `padding-left:${indent * 18}px` },
          h("span", { class: "step-kind" }, node.kind),
          h("span", { class: "step-name" }, node.action || node.flow || node.id),
          node.description ? h("span", { class: "step-desc" }, node.description) : null
        ),
        meta
      )
    );
  }
  return list;
}

function showActions() {
  state.activeFlow = null;
  state.activeRun = null;
  setNav("actions");
  renderFlowList();
  const actions = (state.actions && state.actions.actions) || [];
  const root = viewRoot();
  root.replaceChildren();
  root.append(
    pageHead(
      "Actions",
      "the committed manifest snapshot; lint consumes the same surface",
      pill(`${actions.length} registered`, "blue")
    )
  );
  if (actions.length === 0) {
    root.append(h("div", { class: "empty" }, "This workspace has no Action manifest."));
    return;
  }
  const body = h("tbody");
  for (const action of actions) {
    const args = action.args && action.args.properties ? Object.keys(action.args.properties) : [];
    const required = new Set((action.args && action.args.required) || []);
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "mono" }, action.name),
        h("td", {}, chipList(action.effects || [], action.effects?.includes("mutate") ? "danger" : "")),
        h("td", {}, action.danger && action.danger !== "none" ? pill(action.danger, "red") : h("span", { class: "faint" }, "none")),
        h("td", {}, chipList(args, "action")),
        h("td", { class: "muted" }, args.filter((key) => required.has(key)).join(", ") || "—"),
        h("td", {}, chipList(action.providers || []))
      )
    );
  }
  const table = h(
    "table",
    {},
    h(
      "thead",
      {},
      h(
        "tr",
        {},
        h("th", {}, "Action"),
        h("th", {}, "Effects"),
        h("th", {}, "Danger"),
        h("th", {}, "Arguments"),
        h("th", {}, "Required"),
        h("th", {}, "Providers")
      )
    ),
    body
  );
  root.append(panel("Registry", `version ${state.actions.registry_version || "—"}`, table, true));
}

function showMatrices() {
  state.activeFlow = null;
  state.activeRun = null;
  setNav("matrices");
  renderFlowList();
  api("/api/matrices")
    .then((data) => {
      const root = viewRoot();
      root.replaceChildren();
      root.append(
        pageHead(
          "Matrices",
          "matrix summaries under artifact_root",
          pill(`${data.matrices.length} result(s)`, "blue"),
          h("button", { class: "pill blue", type: "button", onclick: showMatrices }, "Refresh")
        )
      );
      root.append(panel("Matrix results", "newest first", matricesTable(data.matrices), true));
    })
    .catch(renderError);
}

function showMatrix(name) {
  state.activeRun = null;
  state.activeFlow = null;
  setNav("matrices");
  renderFlowList();
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, `Loading ${name}…`));
  api(`/api/matrices/${encodeURIComponent(name)}`)
    .then((detail) => {
      const summary = detail.summary || {};
      const cells = summary.cells || [];
      const root = viewRoot();
      root.replaceChildren();
      root.append(
        pageHead(
          "Matrix result",
          detail.name,
          pill(`exit ${summary.exit_code ?? "—"}`, summary.exit_code === 0 ? "green" : "red"),
          pill(`matrix ${shortHash(summary.matrix_id)}`, "mono"),
          summary.shard ? pill(`shard ${summary.shard.index}/${summary.shard.count}`, "mono") : null,
          h("button", { class: "pill blue", type: "button", onclick: () => showMatrix(detail.name) }, "Reload"),
          h("button", { class: "pill", type: "button", onclick: showMatrices }, "Back")
        )
      );
      root.append(
        h(
          "div",
          { class: "grid-cards" },
          stat("Cells", cells.length, totalsText(summary.totals)),
          stat("Flows", ((summary.matrix || {}).flows || []).length, ((summary.matrix || {}).flows || []).join(", ") || "none"),
          stat("Flake rate", summary.flake_rate == null ? "—" : `${(summary.flake_rate * 100).toFixed(1)}%`, `budget ${summary.flake_budget ?? 0}`),
          stat("Shard", summary.shard ? `${summary.shard.index}/${summary.shard.count}` : "all", null)
        )
      );
      const body = h("tbody");
      for (const cell of cells) {
        const attempts = cell.attempts || [];
        const inputs = cell.inputs && Object.keys(cell.inputs).length
          ? JSON.stringify(cell.inputs)
          : "";
        body.append(
          h(
            "tr",
            { class: cell.artifacts ? "clickable" : "", onclick: cell.artifacts ? () => showRun(PathName(cell.artifacts)) : undefined },
            h("td", {}, statusPill(cell.status)),
            h("td", { class: "mono" }, cell.id || "—"),
            h("td", { class: "mono" }, cell.error_category || "—"),
            h("td", { class: "mono" }, inputs || "—"),
            h("td", { class: "num" }, durationText(cell.duration_s)),
            h("td", { class: "num" }, attempts.length || "—"),
            h("td", {}, cell.error ? h("span", { class: "muted" }, cell.error) : cell.flaky ? pill("flaky", "yellow") : "")
          )
        );
      }
      root.append(panel("Cells", `${cells.length} cell(s)`, h(
        "table",
        {},
        h("thead", {}, h("tr", {}, h("th", {}, "Status"), h("th", {}, "Cell"), h("th", {}, "Category"), h("th", {}, "Inputs"), h("th", {}, "Time"), h("th", {}, "Attempts"), h("th", {}, "Detail"))),
        body
      ), true));
      const raw = h("details", { class: "raw" }, h("summary", {}, "Matrix summary JSON"));
      raw.append(h("pre", { class: "json" }, JSON.stringify(summary, null, 2)));
      root.append(h("section", { class: "panel" }, raw));
    })
    .catch(renderError);
}

function PathName(value) {
  const text = String(value || "");
  const parts = text.replace(/\\/g, "/").split("/").filter(Boolean);
  return parts.length ? parts[parts.length - 1] : text;
}

function showSuiteResults() {
  state.activeFlow = null;
  state.activeRun = null;
  setNav("suite-results");
  renderFlowList();
  api("/api/suite-results")
    .then((data) => {
      const root = viewRoot();
      root.replaceChildren();
      root.append(
        pageHead(
          "Suite runs",
          "suite summaries under artifact_root",
          pill(`${data.suites.length} result(s)`, "blue"),
          h("button", { class: "pill blue", type: "button", onclick: showSuiteResults }, "Refresh")
        )
      );
      root.append(panel("Suite results", "newest first", suiteResultsTable(data.suites), true));
    })
    .catch(renderError);
}

function showSuiteResult(name) {
  state.activeRun = null;
  state.activeFlow = null;
  setNav("suite-results");
  renderFlowList();
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, `Loading ${name}…`));
  api(`/api/suite-results/${encodeURIComponent(name)}`)
    .then((detail) => {
      const summary = detail.summary || {};
      const suite = summary.suite || {};
      const entries = summary.entries || [];
      const root = viewRoot();
      root.replaceChildren();
      root.append(
        pageHead(
          "Suite result",
          detail.name,
          pill(`exit ${summary.exit_code ?? "—"}`, summary.exit_code === 0 ? "green" : "red"),
          suite.id ? pill(`suite ${suite.id}`, "mono") : null,
          h("button", { class: "pill blue", type: "button", onclick: () => showSuiteResult(detail.name) }, "Reload"),
          h("button", { class: "pill", type: "button", onclick: showSuiteResults }, "Back")
        )
      );
      root.append(
        h(
          "div",
          { class: "grid-cards" },
          stat("Entries", entries.length, totalsText(summary.totals)),
          stat("Flows", (summary.flows || []).length, (summary.flows || []).join(", ") || "none"),
          stat("Setup / Teardown", `${(summary.setup || []).length} / ${(summary.teardown || []).length}`, [...(summary.setup || []), ...(summary.teardown || [])].join(", ") || "none"),
          stat("Env keys", (summary.environment_keys || []).length, (summary.environment_keys || []).join(", ") || "none")
        )
      );
      const body = h("tbody");
      for (const entry of entries) {
        body.append(
          h(
            "tr",
            { class: entry.artifacts ? "clickable" : "", onclick: entry.artifacts ? () => showRun(PathName(entry.artifacts)) : undefined },
            h("td", {}, statusPill(entry.status)),
            h("td", { class: "mono" }, entry.role || "—"),
            h("td", { class: "mono" }, entry.id || entry.flow_id || "—"),
            h("td", { class: "mono" }, entry.error_category || "—"),
            h("td", { class: "mono" }, entry.modifier || "—"),
            h("td", { class: "num" }, durationText(entry.duration_s)),
            h("td", {}, entry.error || entry.reason || ((entry.soft_failures || []).length ? `${entry.soft_failures.length} soft failure(s)` : ""))
          )
        );
      }
      root.append(panel("Entries", `${entries.length} entr${entries.length === 1 ? "y" : "ies"}`, h(
        "table",
        {},
        h("thead", {}, h("tr", {}, h("th", {}, "Status"), h("th", {}, "Role"), h("th", {}, "Flow"), h("th", {}, "Category"), h("th", {}, "Modifier"), h("th", {}, "Time"), h("th", {}, "Detail"))),
        body
      ), true));
      const raw = h("details", { class: "raw" }, h("summary", {}, "Suite summary JSON"));
      raw.append(h("pre", { class: "json" }, JSON.stringify(summary, null, 2)));
      root.append(h("section", { class: "panel" }, raw));
    })
    .catch(renderError);
}

function flowDestructiveActions(flow) {
  const actions = (state.actions && state.actions.actions) || [];
  const byName = new Map(actions.map((action) => [action.name, action]));
  return (flow.danger || []).filter((name) => {
    const action = byName.get(name);
    return action && action.danger === "destructive";
  });
}

function runnerVisibleFlows() {
  const filter = state.filter.trim().toLowerCase();
  return state.flows.filter((flow) => {
    const tags = Array.isArray(flow.tags) ? flow.tags : [];
    for (const tag of state.tagFilter) {
      if (!tags.includes(tag)) return false;
    }
    if (!filter) return true;
    const searchable = [
      flow.id,
      flow.title || "",
      flow.path || "",
      flow.suite || "",
      ...tags,
      ...(flow.requirements || []),
    ].join(" ");
    return searchable.toLowerCase().includes(filter);
  });
}

function runnerTagCounts() {
  const counts = new Map();
  for (const flow of state.flows) {
    for (const tag of flow.tags || []) {
      counts.set(tag, (counts.get(tag) || 0) + 1);
    }
  }
  return [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0]));
}

function buildFlowTree(flows) {
  const root = { name: "all", path: "", children: new Map(), flows: [] };
  for (const flow of flows) {
    const parts = String(flow.id).split(".").filter(Boolean);
    let node = root;
    for (let index = 0; index < parts.length - 1; index += 1) {
      const segment = parts[index];
      const path = node.path ? `${node.path}.${segment}` : segment;
      if (!node.children.has(segment)) {
        node.children.set(segment, {
          name: segment,
          path,
          children: new Map(),
          flows: [],
        });
      }
      node = node.children.get(segment);
    }
    node.flows.push(flow);
  }
  return root;
}

function runnerFlowSelectable(flow, available) {
  return Boolean(available && flow.runnable && flow.provider);
}

function selectableFlowsInNode(node, available, output = []) {
  for (const flow of node.flows) {
    if (runnerFlowSelectable(flow, available)) output.push(flow);
  }
  for (const child of node.children.values()) {
    selectableFlowsInNode(child, available, output);
  }
  return output;
}

function selectedRunnerFlows() {
  return state.flows.filter(
    (flow) => state.selectedFlows.has(flow.id) && flow.runnable && flow.provider
  );
}

function selectedDestructiveActions() {
  const names = [];
  for (const flow of selectedRunnerFlows()) {
    for (const name of flowDestructiveActions(flow)) {
      if (!names.includes(name)) names.push(name);
    }
  }
  return names;
}

function setRunnerMessage(message) {
  const node = $("#runner-message");
  if (!node) return;
  node.textContent = message || "";
  node.style.display = message ? "block" : "none";
}

function renderExecutionPanel() {
  const host = $("#execution-panel");
  if (!host) return;
  host.replaceChildren();
  const data = state.executions || {};
  const job = data.active || (data.recent && data.recent[0]);
  if (!job) {
    host.append(
      panel(
        "Execution",
        "serial queue",
        h("div", { class: "empty" }, "No execution has been started in this console session.")
      )
    );
    return;
  }
  const running = data.active != null;
  const totals = job.totals || {};
  const finished =
    (totals.passed || 0) +
    (totals.failed || 0) +
    (totals.error || 0) +
    (totals.cancelled || 0);
  const total = (job.flows || []).length;
  const failed = (totals.failed || 0) + (totals.error || 0);
  const jobTone = job.status === "completed"
    ? (failed ? "yellow" : "green")
    : job.status === "cancelled" ? "purple" : "blue";
  const badges = h(
    "div",
    { class: "badges" },
    pill(job.status, jobTone),
    pill(`${finished}/${total} finished`, "mono"),
    pill(durationText(job.duration_s), "mono"),
    (totals.failed || 0) ? pill(`${totals.failed} failed`, "red") : null,
    (totals.error || 0) ? pill(`${totals.error} error`, "yellow") : null,
    (totals.cancelled || 0) ? pill(`${totals.cancelled} cancelled`, "purple") : null,
    running ? h("button", { class: "pill red", type: "button", onclick: cancelExecution }, "Stop") : null
  );
  const body = h("tbody");
  (job.items || []).forEach((item, index) => {
    const evidence = item.run_name
      ? h("button", { class: "pill blue", type: "button", onclick: () => showRun(item.run_name) }, "View run")
      : h("span", { class: "faint" }, "—");
    const detail = item.error
      ? h("span", { class: "muted", title: item.error }, truncate(item.error, 120))
      : h("span", { class: "faint" }, "—");
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "num" }, index + 1),
        h(
          "td",
          {},
          h(
            "a",
            {
              href: "#",
              class: "flow-link",
              onclick: (event) => {
                event.preventDefault();
                selectFlow(item.flow_id);
              },
            },
            item.flow_id
          )
        ),
        h("td", {}, statusPill(item.status)),
        h("td", { class: "num" }, item.exit_code ?? "—"),
        h("td", { class: "num" }, durationText(item.duration_s)),
        h("td", {}, evidence),
        h("td", {}, detail)
      )
    );
  });
  const table = h(
    "table",
    {},
    h(
      "thead",
      {},
      h(
        "tr",
        {},
        h("th", {}, "#"),
        h("th", {}, "Flow"),
        h("th", {}, "Status"),
        h("th", {}, "Exit"),
        h("th", {}, "Time"),
        h("th", {}, "Evidence"),
        h("th", {}, "Detail")
      )
    ),
    body
  );
  const head = h(
    "div",
    { class: "panel-head" },
    h("h2", {}, "Execution ", h("span", { class: "mono" }, job.id)),
    badges
  );
  const info = h(
    "div",
    { class: "panel-body muted" },
    (job.approvals || []).length
      ? `serial queue · approved: ${job.approvals.join(", ")}`
      : "serial queue · no destructive approvals"
  );
  host.append(h("section", { class: "panel" }, head, info, h("div", { class: "panel-body flush" }, table)));
}

async function cancelExecution() {
  const active = state.executions && state.executions.active;
  if (!active) return;
  try {
    await postJson(`/api/executions/${encodeURIComponent(active.id)}/cancel`, {});
    await refreshRunnerExecutions();
  } catch (error) {
    setRunnerMessage(String(error.message || error));
  }
}

async function refreshRunnerExecutions() {
  if (state.view !== "run") {
    stopExecutionPolling();
    return;
  }
  try {
    const data = await api("/api/executions");
    if (state.view !== "run") return;
    const hadActive = state.activeExecution != null;
    state.executions = data;
    state.activeExecution = data.active;
    renderExecutionPanel();
    if (typeof state.runnerRenderTree === "function") state.runnerRenderTree();
    if (typeof state.runnerSync === "function") state.runnerSync();
    if (!data.active) {
      stopExecutionPolling();
      if (hadActive) {
        api("/api/runs")
          .then((runs) => {
            state.runs = runs.runs;
          })
          .catch(() => {});
      }
    }
  } catch (error) {
    stopExecutionPolling();
    setRunnerMessage(String(error.message || error));
  }
}

async function submitExecution(flowIds, approvals) {
  try {
    const data = await postJson("/api/executions", { flows: flowIds, approvals: approvals || [] });
    const previous = state.executions || { schema: "flowwright.console.executions/v1", recent: [], available: true };
    state.executions = Object.assign({}, previous, { active: data.execution });
    state.activeExecution = data.execution;
    renderExecutionPanel();
    if (typeof state.runnerRenderTree === "function") state.runnerRenderTree();
    if (typeof state.runnerSync === "function") state.runnerSync();
    startExecutionPolling();
    return true;
  } catch (error) {
    setRunnerMessage(String(error.message || error));
    return false;
  }
}

async function startFlow(flowId) {
  const flow = state.flows.find((item) => item.id === flowId);
  const destructive = flow ? flowDestructiveActions(flow) : [];
  if (
    destructive.length > 0 &&
    !window.confirm(`Approve destructive Actions: ${destructive.join(", ")}?`)
  ) {
    return;
  }
  const ok = await submitExecution([flowId], destructive);
  if (ok) showRunner();
}

async function startSelectedExecution() {
  const flows = selectedRunnerFlows().map((flow) => flow.id);
  if (flows.length === 0) {
    setRunnerMessage("Select at least one runnable Flow.");
    return;
  }
  const destructive = selectedDestructiveActions();
  const approve = $("#runner-approve");
  if (destructive.length > 0 && !(approve && approve.checked)) {
    setRunnerMessage(
      `Check "Approve destructive Actions" before running: ${destructive.join(", ")}`
    );
    return;
  }
  setRunnerMessage("");
  await submitExecution(flows, destructive.length > 0 ? destructive : []);
}

function showRunner() {
  stopExecutionPolling();
  state.activeFlow = null;
  state.activeRun = null;
  setNav("run");
  renderFlowList();
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, "Loading executions…"));
  api("/api/executions")
    .then((data) => {
      if (state.view !== "run") return;
      state.executions = data;
      state.activeExecution = data.active;
      renderRunnerView();
      if (data.active) startExecutionPolling();
    })
    .catch(renderError);
}

function renderRunnerView() {
  const root = viewRoot();
  root.replaceChildren();
  const data = state.executions || { available: false, active: null, recent: [], reason: "unavailable" };
  const flows = runnerVisibleFlows();
  const selectable = flows.filter((flow) => flow.runnable && flow.provider);
  root.append(
    pageHead(
      "Run Flows",
      "preview and filter every Flow by namespace and tag, then run a serial batch by hand",
      pill(`${state.flows.filter((flow) => flow.runnable).length} runnable`, "green"),
      h("button", { class: "pill blue", type: "button", onclick: () => showRunner() }, "Refresh")
    )
  );
  if (!data.available) {
    root.append(
      h("div", { class: "error-box" }, `Execution unavailable: ${data.reason || "unknown reason"}`)
    );
  }
  root.append(h("div", { id: "runner-message", class: "error-box", style: "display:none" }));

  const tagCounts = runnerTagCounts();
  const tagRow = h("div", { class: "tag-filter" });
  if (tagCounts.length === 0) {
    tagRow.append(h("span", { class: "faint" }, "No Flow tags in this workspace."));
  } else {
    tagRow.append(
      h("span", { class: "faint" }, state.tagFilter.size ? "Tags (all selected):" : "Tags:")
    );
    for (const [tag, count] of tagCounts) {
      const active = state.tagFilter.has(tag);
      tagRow.append(
        h(
          "button",
          {
            type: "button",
            class: `pill mono${active ? " active" : ""}`,
            "aria-pressed": active ? "true" : "false",
            onclick: () => {
              if (state.tagFilter.has(tag)) state.tagFilter.delete(tag);
              else state.tagFilter.add(tag);
              renderRunnerView();
            },
          },
          `${tag} (${count})`
        )
      );
    }
    if (state.tagFilter.size > 0) {
      tagRow.append(
        h(
          "button",
          {
            type: "button",
            class: "pill",
            onclick: () => {
              state.tagFilter.clear();
              renderRunnerView();
            },
          },
          "Clear tags"
        )
      );
    }
  }

  const approveInput = h("input", { id: "runner-approve", type: "checkbox" });
  const approveLabel = h("span", {});
  const approveWrap = h("label", { class: "check-label" }, approveInput, approveLabel);
  const selectedCount = h("span", { class: "muted" });
  const runButton = h(
    "button",
    { class: "pill blue", type: "button", onclick: startSelectedExecution },
    "Run selected"
  );
  const selectAll = h(
    "button",
    {
      class: "pill",
      type: "button",
      onclick: () => {
        for (const flow of selectable) state.selectedFlows.add(flow.id);
        renderTree();
        syncControls();
      },
    },
    "Select all shown"
  );
  const clear = h(
    "button",
    {
      class: "pill",
      type: "button",
      onclick: () => {
        state.selectedFlows.clear();
        renderTree();
        syncControls();
      },
    },
    "Clear"
  );
  const controls = h(
    "div",
    { class: "toolbar runner-controls" },
    selectAll,
    clear,
    selectedCount,
    runButton,
    approveWrap
  );
  root.append(
    panel(
      "Batch execution",
      "serial queue through the flowwright CLI · TreeView selects runnable leaves",
      h("div", {}, tagRow, controls)
    )
  );
  root.append(h("div", { id: "execution-panel" }));
  renderExecutionPanel();

  const treeHost = h("div", { id: "runner-tree", class: "flow-tree" });

  function runnerBusy() {
    const current = state.executions || data;
    return Boolean(current.active) || !data.available;
  }

  function renderTree() {
    treeHost.replaceChildren();
    const visible = runnerVisibleFlows();
    const tree = buildFlowTree(visible);
    if (visible.length === 0) {
      treeHost.append(h("div", { class: "empty" }, "No Flows match."));
      state.runnerSync?.();
      return;
    }
    const busy = runnerBusy();
    const available = data.available;

    function groupCheckbox(node, label) {
      const selectableInNode = selectableFlowsInNode(node, available);
      const total = selectableInNode.length;
      const selected = selectableInNode.filter((flow) => state.selectedFlows.has(flow.id)).length;
      const input = h("input", { type: "checkbox", "aria-label": label });
      input.checked = total > 0 && selected === total;
      input.indeterminate = selected > 0 && selected < total;
      input.disabled = busy || total === 0;
      input.addEventListener("change", () => {
        for (const flow of selectableInNode) {
          if (input.checked) state.selectedFlows.add(flow.id);
          else state.selectedFlows.delete(flow.id);
        }
        renderTree();
        syncControls();
      });
      return { input, total, selected };
    }

    function appendFlow(flow, depth) {
      const enabled = runnerFlowSelectable(flow, available);
      const checkbox = h("input", {
        type: "checkbox",
        "data-flow-id": flow.id,
        "aria-label": `Select ${flow.id}`,
      });
      checkbox.checked = state.selectedFlows.has(flow.id);
      checkbox.disabled = busy || !enabled;
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) state.selectedFlows.add(flow.id);
        else state.selectedFlows.delete(flow.id);
        renderTree();
        syncControls();
      });
      const danger = flowDestructiveActions(flow);
      treeHost.append(
        h(
          "div",
          { class: "tree-row leaf", style: `padding-left:${16 + depth * 20}px` },
          h("span", { class: "tree-spacer" }),
          checkbox,
          h(
            "div",
            { class: "tree-flow" },
            h(
              "a",
              {
                href: "#",
                class: "flow-link",
                onclick: (event) => {
                  event.preventDefault();
                  selectFlow(flow.id);
                },
              },
              flow.title || flow.id
            ),
            h("span", { class: "faint mono" }, flow.id)
          ),
          h(
            "div",
            { class: "tree-meta" },
            flow.runnable && flow.provider
              ? pill(flow.provider, "blue")
              : pill(flow.runnable ? "no provider" : "reusable", "purple"),
            ...((flow.tags || []).length ? [chipList(flow.tags, "mono")] : []),
            ...(danger.length ? [chipList(danger, "danger")] : [])
          )
        )
      );
    }

    function appendNode(node, depth) {
      const collapsed = state.collapsedTree.has(node.path);
      const { input, total, selected } = groupCheckbox(
        node,
        node.path === "" ? "Select all matching Flows" : `Select ${node.path}`
      );
      const hasChildren = node.children.size > 0;
      const toggle = hasChildren
        ? h(
            "button",
            {
              type: "button",
              class: "tree-toggle",
              "aria-label": collapsed ? `Expand ${node.path || "all"}` : `Collapse ${node.path || "all"}`,
              onclick: () => {
                if (state.collapsedTree.has(node.path)) state.collapsedTree.delete(node.path);
                else state.collapsedTree.add(node.path);
                renderTree();
              },
            },
            collapsed ? "▸" : "▾"
          )
        : h("span", { class: "tree-spacer" });
      treeHost.append(
        h(
          "div",
          { class: `tree-row group${node.path === "" ? " root" : ""}`, style: `padding-left:${16 + depth * 20}px` },
          toggle,
          input,
          h("span", { class: "tree-label" }, node.path === "" ? "All matching Flows" : node.name),
          h("span", { class: "tree-count mono faint" }, `${selected}/${total}`)
        )
      );
      if (collapsed) return;
      for (const flow of node.flows) appendFlow(flow, depth + 1);
      for (const child of [...node.children.values()].sort((a, b) => a.name.localeCompare(b.name))) {
        appendNode(child, depth + 1);
      }
    }

    appendNode(tree, 0);
    state.runnerSync?.();
  }

  function syncControls() {
    const selected = selectedRunnerFlows();
    const busy = runnerBusy();
    selectedCount.textContent = selected.length ? `${selected.length} selected` : "none selected";
    runButton.textContent = `Run selected (${selected.length})`;
    runButton.disabled = busy || selected.length === 0;
    selectAll.disabled = busy || selectable.length === 0;
    clear.disabled = busy || state.selectedFlows.size === 0;
    const destructive = selectedDestructiveActions();
    approveWrap.style.display = destructive.length ? "" : "none";
    approveLabel.textContent = `Approve destructive Actions (${destructive.join(", ")})`;
    approveInput.disabled = busy;
    if (destructive.length === 0) approveInput.checked = false;
  }

  state.runnerSync = syncControls;
  state.runnerRenderTree = renderTree;
  treeHost.setAttribute("data-flow-count", String(flows.length));
  root.append(panel("Flows", `${flows.length} of ${state.flows.length}`, treeHost, true));
  renderTree();
  syncControls();
}

function showRuns() {
  state.activeFlow = null;
  state.activeRun = null;
  setNav("runs");
  renderFlowList();
  api("/api/runs")
    .then((data) => {
      state.runs = data.runs;
      const root = viewRoot();
      root.replaceChildren();
      root.append(
        pageHead(
          "Runs",
          "evidence directories under artifact_root",
          pill(`${data.runs.length} runs`, "blue"),
          h("button", { class: "pill blue", type: "button", onclick: showRuns }, "Refresh")
        )
      );
      root.append(panel("Evidence", "newest first", runsTable(data.runs), true));
    })
    .catch(renderError);
}

function showRun(name) {
  state.activeRun = name;
  state.activeFlow = null;
  renderFlowList();
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, `Loading ${name}…`));
  api(`/api/runs/${encodeURIComponent(name)}`)
    .then((detail) => renderRun(detail))
    .catch(renderError);
}

function compareControls(detail) {
  const others = (state.runs || []).filter((run) => run.name !== detail.name);
  if (others.length === 0) return null;
  const flowId = detail.outcome && detail.outcome.flow_id;
  others.sort((a, b) => Number(b.flow_id === flowId) - Number(a.flow_id === flowId));
  const select = h("select", { "aria-label": "Compare with run" });
  for (const run of others) {
    const label = `${run.name} · ${run.status || "?"}${run.flow_id ? ` · ${run.flow_id}` : ""}`;
    select.append(h("option", { value: run.name }, label));
  }
  return panel(
    "Compare with another run",
    "diff verdict, trace kinds and artifact files",
    h(
      "div",
      { class: "toolbar" },
      select,
      h("button", { class: "pill blue", type: "button", onclick: () => showCompare(select.value, detail.name) }, "Compare")
    )
  );
}

function renderRecording(recording) {
  if (!recording) return null;
  const document = recording.document || {};
  const actions = document.actions || [];
  const body = h("tbody");
  actions.forEach((action, index) => {
    const payload = action.status === "error"
      ? `${action.category || "error"}: ${action.error || ""}`
      : JSON.stringify(action.result);
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "num" }, index + 1),
        h("td", { class: "mono" }, action.action || "—"),
        h("td", { class: "mono" }, action.pointer || "—"),
        h("td", {}, statusPill(action.status)),
        h(
          "td",
          {},
          h(
            "details",
            { class: "trace-detail" },
            h("summary", {}, truncate(payload, 100)),
            h("pre", {}, payload.slice(0, 20000))
          )
        )
      )
    );
  });
  const table = actions.length
    ? h(
        "table",
        {},
        h("thead", {}, h("tr", {}, h("th", {}, "#"), h("th", {}, "Action"), h("th", {}, "Pointer"), h("th", {}, "Status"), h("th", {}, "Result / error"))),
        body
      )
    : h("div", { class: "empty" }, "Recording has no Actions.");
  return panel("Recording", `${actions.length} action(s) · ${recording.source}`, table, true);
}

function renderOtel(otel, runName) {
  if (!otel) return null;
  const spans = otel.spans || [];
  const body = h("tbody");
  for (const span of spans) {
    const spanTone = span.status === "error" ? "red" : span.status === "ok" ? "green" : "";
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "mono" }, span.name || "—"),
        h("td", {}, pill(span.status || "unset", spanTone)),
        h("td", {}, chipList(span.events || [], "mono")),
        h("td", { class: "num" }, `${span.duration_ms ?? 0} ms`)
      )
    );
  }
  const summary = h(
    "div",
    { class: "panel-body toolbar" },
    h("a", { class: "pill blue", href: `/api/runs/${encodeURIComponent(runName)}/otel`, target: "_blank", rel: "noopener" }, "Raw OTLP/JSON"),
    (otel.problems || []).length
      ? h("span", { class: "pill red" }, `${otel.problems.length} validation problem(s)`)
      : h("span", { class: "pill green" }, "valid OTLP structure")
  );
  const table = spans.length
    ? h(
        "table",
        {},
        h("thead", {}, h("tr", {}, h("th", {}, "Span"), h("th", {}, "Status"), h("th", {}, "Events"), h("th", {}, "Duration"))),
        body
      )
    : h("div", { class: "empty" }, "This trace has no spans.");
  return panel(
    "OTel",
    `${otel.source} · ${otel.span_count} span(s) · ${otel.event_count} event(s)`,
    h("div", {}, summary, table),
    true
  );
}

function renderRun(detail) {
  const outcome = detail.outcome || {};
  const manifest = detail.manifest || {};
  const status = outcome.status || "unknown";
  const root = viewRoot();
  root.replaceChildren();
  const hasOtel = detail.otel != null;
  const hasRecording = detail.recording != null;
  root.append(
    pageHead(
      detail.name,
      outcome.flow_id || manifest.flow_id || null,
      statusPill(status),
      pill(`exit ${outcome.exit_code ?? "—"}`, "mono"),
      hasRecording ? pill("recording", "purple") : null,
      hasOtel ? pill(`otel ${detail.otel.span_count}`, "blue") : null,
      h("button", { class: "pill blue", type: "button", onclick: () => showRun(detail.name) }, "Reload")
    )
  );
  if (outcome.error) {
    root.append(h("div", { class: "error-box" }, outcome.error));
  }
  root.append(
    h(
      "div",
      { class: "grid-cards" },
      stat("Flow hash", shortHash(outcome.flow_hash || manifest.flow_hash), "canonical AST + referenced Flows"),
      stat("Registry hash", shortHash(outcome.registry_hash || manifest.registry_hash), `provider ${manifest.provider || "—"}`),
      stat("Events", detail.trace.length, "trace.jsonl"),
      stat("Files", detail.files.length, formatBytes(detail.files.reduce((sum, file) => sum + file.size, 0)))
    )
  );
  const compare = compareControls(detail);
  if (compare) root.append(compare);
  const softFailures = (outcome.soft_failures || []).join(" · ");
  const cleanup = outcome.cleanup_error
    ? `${outcome.cleanup_category || "error"}: ${outcome.cleanup_error}`
    : "—";
  const capture = outcome.failure_capture
    ? JSON.stringify(outcome.failure_capture)
    : "—";
  root.append(
    panel(
      "Outcome",
      null,
      kv([
        ["Status", statusPill(status)],
        ["Exit code", String(outcome.exit_code ?? "—")],
        ["Category", outcome.error_category || "—"],
        ["Soft failures", softFailures || "—"],
        ["Cleanup", cleanup],
        ["Failure capture", capture],
        ["Close", outcome.close ? (outcome.close.clean ? "clean" : "failed") : "—"],
        ["Close detail", outcome.close ? outcome.close.reason || outcome.close.notes || "—" : "—"],
      ])
    )
  );
  const recording = renderRecording(detail.recording);
  if (recording) root.append(recording);
  const otel = renderOtel(detail.otel, detail.name);
  if (otel) root.append(otel);
  root.append(panel("Files", `${detail.files.length} artifact(s)`, fileGrid(detail.name, detail.files), true));
  root.append(panel("Trace", `${detail.trace.length} event(s)`, traceTable(detail.trace), true));

  const raw = h("details", { class: "raw" }, h("summary", {}, "Manifest and outcome JSON"));
  raw.append(
    h(
      "pre",
      { class: "json" },
      JSON.stringify({ manifest: detail.manifest, outcome: detail.outcome }, null, 2)
    )
  );
  root.append(h("section", { class: "panel" }, raw));
}

function displayValue(value) {
  if (value == null) return "—";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

function showCompare(leftName, rightName) {
  state.activeRun = rightName;
  state.activeFlow = null;
  renderFlowList();
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, "Comparing runs…"));
  api(`/api/runs/compare?left=${encodeURIComponent(leftName)}&right=${encodeURIComponent(rightName)}`)
    .then(renderCompare)
    .catch(renderError);
}

function renderCompare(data) {
  const left = data.left || {};
  const right = data.right || {};
  const root = viewRoot();
  root.replaceChildren();
  root.append(
    pageHead(
      "Run comparison",
      `${left.name} → ${right.name}`,
      pill(data.same_flow ? "same flow" : "different flow", data.same_flow ? "green" : "yellow"),
      pill(data.same_flow_hash ? "same flow hash" : "flow hash changed", data.same_flow_hash ? "green" : "yellow"),
      pill(data.same_registry_hash ? "same registry" : "registry changed", data.same_registry_hash ? "green" : "yellow"),
      h("button", { class: "pill", type: "button", onclick: () => showRun(left.name) }, "Left run"),
      h("button", { class: "pill", type: "button", onclick: () => showRun(right.name) }, "Right run")
    )
  );
  const cards = h(
    "div",
    { class: "compare-pair" },
    [left, right].map((side) =>
      h(
        "div",
        { class: "compare-card" },
        h("div", { class: "title" }, h("span", {}, side.name), " ", statusPill(side.status)),
        h("div", { class: "path" }, side.flow_id || "—"),
        h("div", { class: "muted" }, `exit ${side.exit_code ?? "—"} · ${side.event_count ?? 0} event(s) · ${side.file_count ?? 0} file(s)`)
      )
    )
  );
  root.append(cards);

  const verdict = data.verdict || {};
  const leftValues = Object.assign({}, verdict.left || {}, {
    flow_hash: left.flow_hash,
    registry_hash: left.registry_hash,
  });
  const rightValues = Object.assign({}, verdict.right || {}, {
    flow_hash: right.flow_hash,
    registry_hash: right.registry_hash,
  });
  const labels = {
    status: "Status",
    exit_code: "Exit code",
    error_category: "Category",
    error: "Error",
    cleanup_error: "Cleanup error",
    cleanup_category: "Cleanup category",
    failure_capture: "Failure capture",
    soft_failures: "Soft failures",
    close: "Close",
    flow_hash: "Flow hash",
    registry_hash: "Registry hash",
  };
  const verdictBody = h("tbody");
  for (const [key, label] of Object.entries(labels)) {
    const leftText = displayValue(leftValues[key]);
    const rightText = displayValue(rightValues[key]);
    const changed = JSON.stringify(leftValues[key] ?? null) !== JSON.stringify(rightValues[key] ?? null);
    verdictBody.append(
      h(
        "tr",
        { class: changed ? "compare-changed" : "" },
        h("td", {}, label),
        h("td", { class: "mono" }, leftText),
        h("td", { class: "mono" }, rightText)
      )
    );
  }
  root.append(
    panel(
      "Verdict and identity",
      verdict.changed ? "verdict changed" : "verdict identical",
      h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Field"), h("th", {}, left.name), h("th", {}, right.name))), verdictBody),
      true
    )
  );

  const trace = data.trace || {};
  const kindBody = h("tbody");
  for (const row of trace.by_kind || []) {
    kindBody.append(
      h(
        "tr",
        { class: row.delta ? "compare-changed" : "" },
        h("td", { class: "mono" }, row.kind),
        h("td", { class: "num" }, row.left),
        h("td", { class: "num" }, row.right),
        h("td", { class: "num" }, row.delta > 0 ? `+${row.delta}` : row.delta)
      )
    );
  }
  const traceParts = [
    h(
      "table",
      {},
      h("thead", {}, h("tr", {}, h("th", {}, "Kind"), h("th", {}, "Left"), h("th", {}, "Right"), h("th", {}, "Delta"))),
      kindBody
    ),
  ];
  if (trace.first_difference) {
    const diff = trace.first_difference;
    traceParts.push(
      h(
        "div",
        { class: "panel-body" },
        h("strong", {}, `First event difference at index ${diff.index}`),
        h("pre", { class: "json" }, JSON.stringify({ left: diff.left, right: diff.right }, null, 2))
      )
    );
  }
  root.append(
    panel(
      "Trace",
      trace.changed ? `${trace.left_events} → ${trace.right_events} event(s), different` : `${trace.left_events} event(s), identical`,
      h("div", {}, traceParts),
      true
    )
  );

  const files = data.files || {};
  const fileRows = [
    ["Only left", files.only_left || []],
    ["Only right", files.only_right || []],
    ["Changed size", files.changed_paths || []],
  ];
  root.append(
    panel(
      "Artifact files",
      files.changed ? "file set changed" : "file set identical",
      kv(fileRows.map(([label, values]) => [label, chipList(values, "mono")]))
    )
  );
}

function fileGrid(runName, files) {
  if (!files || files.length === 0) {
    return h("div", { class: "empty" }, "This run wrote no files.");
  }
  const grid = h("div", { class: "file-grid" });
  for (const file of files) {
    const url = fileUrl(runName, file.path);
    const suffix = file.path.includes(".") ? file.path.split(".").pop().toUpperCase() : "FILE";
    const card = h(
      "a",
      { class: "file-card", href: url, target: "_blank", rel: "noopener" },
      isImage(file.path)
        ? h("img", { src: url, alt: file.path, loading: "lazy" })
        : h("span", { class: "file-kind" }, suffix),
      h("span", { class: "file-name" }, file.path),
      h("span", { class: "file-size" }, formatBytes(file.size))
    );
    grid.append(card);
  }
  return grid;
}

function traceTable(events) {
  if (!events || events.length === 0) {
    return h("div", { class: "empty" }, "No trace events.");
  }
  const shown = events.slice(0, 800);
  const body = h("tbody");
  shown.forEach((event, index) => {
    const detail = event.detail == null ? "" : JSON.stringify(event.detail, null, 2);
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "num" }, index + 1),
        h("td", { class: "mono" }, event.kind || "—"),
        h("td", { class: "mono" }, event.pointer || "—"),
        h("td", { class: "mono" }, event.action || "—"),
        h("td", {}, event.status ? statusPill(event.status) : ""),
        h(
          "td",
          {},
          detail
            ? h(
                "details",
                { class: "trace-detail" },
                h("summary", {}, truncate(detail.replace(/\s+/g, " "), 90)),
                h("pre", {}, detail.slice(0, 20000))
              )
            : ""
        )
      )
    );
  });
  const table = h(
    "table",
    {},
    h(
      "thead",
      {},
      h(
        "tr",
        {},
        h("th", {}, "#"),
        h("th", {}, "Kind"),
        h("th", {}, "Pointer"),
        h("th", {}, "Action"),
        h("th", {}, "Status"),
        h("th", {}, "Detail")
      )
    ),
    body
  );
  if (events.length > shown.length) {
    return h("div", {}, table, h("div", { class: "panel-body muted" }, `Showing ${shown.length} of ${events.length} events.`));
  }
  return table;
}

function refreshAll() {
  Promise.all([api("/api/overview"), api("/api/flows"), api("/api/actions"), api("/api/runs")])
    .then(([overview, flows, actions, runs]) => {
      state.overview = overview;
      state.flows = flows.flows;
      state.actions = actions;
      state.runs = runs.runs;
      renderWorkspace();
      renderFlowList();
      showOverview();
    })
    .catch(renderError);
}

function renderError(error) {
  const root = viewRoot();
  root.replaceChildren();
  root.append(pageHead("Console error", String(error && error.message ? error.message : error)));
  root.append(h("div", { class: "error-box" }, "The console could not read this view. Check the server terminal for details."));
}

function boot() {
  Promise.all([api("/api/overview"), api("/api/flows"), api("/api/actions"), api("/api/runs")])
    .then(([overview, flows, actions, runs]) => {
      state.overview = overview;
      state.flows = flows.flows;
      state.actions = actions;
      state.runs = runs.runs;
      renderWorkspace();
      renderFlowList();
      showOverview();
    })
    .catch(renderError);

  document.querySelectorAll("#nav button").forEach((button) => {
    button.addEventListener("click", () => {
      if (button.dataset.view === "overview") showOverview();
      else if (button.dataset.view === "run") showRunner();
      else if (button.dataset.view === "runs") showRuns();
      else if (button.dataset.view === "matrices") showMatrices();
      else if (button.dataset.view === "suite-results") showSuiteResults();
      else if (button.dataset.view === "actions") showActions();
    });
  });

  $("#flow-search").addEventListener("input", (event) => {
    state.filter = event.target.value;
    renderFlowList();
    if (state.view === "run") {
      if (state.executions) renderRunnerView();
      else showRunner();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "/" && document.activeElement !== $("#flow-search")) {
      event.preventDefault();
      $("#flow-search").focus();
    } else if (event.key === "Escape" && document.activeElement === $("#flow-search")) {
      $("#flow-search").value = "";
      state.filter = "";
      renderFlowList();
      if (state.view === "run") {
        if (state.executions) renderRunnerView();
        else showRunner();
      }
      $("#flow-search").blur();
    }
  });
}

boot();
