"use strict";

const state = {
  overview: null,
  flows: [],
  collections: [],
  collectionsIndex: { byFlow: new Map() },
  actions: null,
  runs: [],
  flowDetails: new Map(),
  flowPromises: new Map(),
  filter: "",
  activeFlow: null,
  activeRun: null,
  view: "explore",
  historyTab: "runs",
  executions: null,
  activeExecution: null,
  completedExecution: null,
  selectedFlows: new Set(),
  tagFilter: new Set(),
  collectionFilter: null,
  groupBy: "namespace",
  collapsedTree: new Set(),
  showSelectedOnly: false,
  runnableOnly: false,
  approveDestructive: false,
  runnerTimer: null,
  onFilterChanged: null,
};

const NS = "http://www.w3.org/2000/svg";
const VIEW_TITLES = {
  explore: "Explore",
  run: "Run",
  history: "History",
  actions: "Actions",
};

function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === "class") node.className = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key === "checked") node.checked = Boolean(value);
    else if (key === "indeterminate") node.indeterminate = Boolean(value);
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

function toast(message, tone) {
  const stack = $("#toast-stack");
  if (!stack) return;
  const node = h("div", { class: `toast${tone === "error" ? " error" : ""}` }, message);
  node.setAttribute("role", tone === "error" ? "alert" : "status");
  stack.append(node);
  setTimeout(() => node.remove(), 7000);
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

function formatElapsed(seconds) {
  if (seconds == null) return "—";
  const value = Number(seconds);
  if (!Number.isFinite(value)) return "—";
  if (value < 60) return `${value.toFixed(1)} s`;
  const minutes = Math.floor(value / 60);
  return `${minutes}m ${Math.round(value - minutes * 60)}s`;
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
    { class: "stat compact" },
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

function truncate(value, length) {
  const text = String(value);
  return text.length > length ? `${text.slice(0, length - 1)}…` : text;
}

function setNav(view) {
  state.view = view;
  if (view !== "run") stopExecutionPolling();
  document.querySelectorAll("#nav button").forEach((button) => {
    const active = button.dataset.view === view;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  document.title = `${VIEW_TITLES[view] || "Console"} · Flowwright Console`;
}

function stopExecutionPolling() {
  if (state.runnerTimer != null) {
    clearInterval(state.runnerTimer);
    state.runnerTimer = null;
  }
}

function startExecutionPolling() {
  stopExecutionPolling();
  state.runnerTimer = setInterval(refreshRunnerExecutions, 400);
}

function renderWorkspace() {
  if (!state.overview) return;
  const workspace = state.overview.workspace;
  const workspaceNode = $("#workspace");
  if (workspaceNode) {
    workspaceNode.textContent = workspace.root;
    workspaceNode.title = workspace.path || workspace.root;
  }
  const artifact = $("#artifact-root");
  if (artifact) {
    artifact.textContent = workspace.artifact_root
      ? `evidence · ${workspace.artifact_root}`
      : "no artifact_root configured";
  }
}

function buildCollectionIndex(collections) {
  const byFlow = new Map();
  for (const collection of collections || []) {
    for (const flowId of collection.flows || []) {
      if (!byFlow.has(flowId)) byFlow.set(flowId, []);
      byFlow.get(flowId).push(collection);
    }
  }
  return { byFlow };
}

async function loadAllData() {
  const [overview, flows, collections, actions, runs, executions] = await Promise.all([
    api("/api/overview"),
    api("/api/flows"),
    api("/api/collections"),
    api("/api/actions"),
    api("/api/runs"),
    api("/api/executions"),
  ]);
  state.overview = overview;
  state.flows = flows.flows;
  state.collections = collections.collections || [];
  state.collectionsIndex = buildCollectionIndex(state.collections);
  state.actions = actions;
  state.runs = runs.runs;
  state.executions = executions;
  state.flowDetails.clear();
  state.flowPromises.clear();
  if (executions.active) state.activeExecution = executions.active;
  else state.activeExecution = null;
}

function flowById(flowId) {
  return state.flows.find((flow) => flow.id === flowId);
}

function flowTitle(flowId) {
  const flow = flowById(flowId);
  return flow && flow.title ? flow.title : flowId;
}

function flowDestructiveActions(flow) {
  const actions = (state.actions && state.actions.actions) || [];
  const byName = new Map(actions.map((action) => [action.name, action]));
  return (flow.danger || []).filter((name) => {
    const action = byName.get(name);
    return action && action.danger === "destructive";
  });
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

function runnerFlowSelectable(flow, available) {
  return Boolean(available && flow.runnable && flow.provider);
}

function flowVisible(flow) {
  const filter = state.filter.trim().toLowerCase();
  const tags = Array.isArray(flow.tags) ? flow.tags : [];
  for (const tag of state.tagFilter) {
    if (!tags.includes(tag)) return false;
  }
  if (state.runnableOnly && !flow.runnable) return false;
  if (state.showSelectedOnly && !state.selectedFlows.has(flow.id)) return false;
  if (state.collectionFilter) {
    const listed = state.collectionsIndex.byFlow.get(flow.id) || [];
    if (state.collectionFilter === "unclassified") {
      if (listed.length > 0) return false;
    } else if (!listed.some((collection) => collection.key === state.collectionFilter)) {
      return false;
    }
  }
  if (!filter) return true;
  const collections = (state.collectionsIndex.byFlow.get(flow.id) || [])
    .map((collection) => `${collection.kind} ${collection.id}`)
    .join(" ");
  const searchable = [
    flow.id,
    flow.title || "",
    flow.path || "",
    flow.suite || "",
    flow.provider || "",
    collections,
    ...tags,
    ...(flow.requirements || []),
  ].join(" ");
  return searchable.toLowerCase().includes(filter);
}

function visibleFlows() {
  return state.flows.filter(flowVisible);
}

function flowTagCounts() {
  const counts = new Map();
  for (const flow of state.flows) {
    for (const tag of flow.tags || []) {
      counts.set(tag, (counts.get(tag) || 0) + 1);
    }
  }
  return [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0]));
}

function collectionCounts() {
  const map = new Map();
  for (const collection of state.collections) map.set(collection.key, collection.flow_count ?? (collection.flows || []).length);
  let unclassified = 0;
  for (const flow of state.flows) {
    if (!(state.collectionsIndex.byFlow.get(flow.id) || []).length) unclassified += 1;
  }
  return { map, unclassified };
}

function buildFlowTree(flows) {
  const root = {
    path: "root",
    label: "All matching flows",
    children: new Map(),
    flows: [],
  };
  if (state.groupBy === "tag") {
    for (const flow of flows) {
      const tags = (flow.tags || []).filter(Boolean);
      if (!tags.length) {
        if (!root.children.has("untagged")) {
          root.children.set("untagged", { path: "tag:__untagged", label: "Untagged", children: new Map(), flows: [] });
        }
        root.children.get("untagged").flows.push(flow);
        continue;
      }
      for (const tag of tags) {
        if (!root.children.has(tag)) {
          root.children.set(tag, { path: `tag:${tag}`, label: tag, children: new Map(), flows: [] });
        }
        root.children.get(tag).flows.push(flow);
      }
    }
    return root;
  }
  if (state.groupBy === "collection") {
    for (const flow of flows) {
      const collections = state.collectionsIndex.byFlow.get(flow.id) || [];
      if (!collections.length) {
        if (!root.children.has("unclassified")) {
          root.children.set("unclassified", {
            path: "collection:__unclassified",
            label: "Unclassified",
            title: "Flows that belong to no matrix or suite",
            children: new Map(),
            flows: [],
          });
        }
        root.children.get("unclassified").flows.push(flow);
      }
      for (const collection of collections) {
        if (!root.children.has(collection.key)) {
          root.children.set(collection.key, {
            path: `collection:${collection.key}`,
            label: `${collection.kind === "matrix" ? "Matrix" : "Suite"} · ${collection.id}`,
            title: collection.path || collection.id,
            children: new Map(),
            flows: [],
          });
        }
        root.children.get(collection.key).flows.push(flow);
      }
    }
    return root;
  }
  for (const flow of flows) {
    const parts = String(flow.id).split(".").filter(Boolean);
    let node = root;
    let prefix = "";
    for (let index = 0; index < parts.length - 1; index += 1) {
      const segment = parts[index];
      prefix = prefix ? `${prefix}.${segment}` : segment;
      if (!node.children.has(segment)) {
        node.children.set(segment, {
          path: `ns:${prefix}`,
          label: segment,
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

function selectableFlowsInNode(node, available, seen = new Set(), output = []) {
  for (const flow of node.flows) {
    if (runnerFlowSelectable(flow, available) && !seen.has(flow.id)) {
      seen.add(flow.id);
      output.push(flow);
    }
  }
  for (const child of node.children.values()) {
    selectableFlowsInNode(child, available, seen, output);
  }
  return output;
}

function focusDataKey(key) {
  if (!key) return;
  const target = Array.from(document.querySelectorAll("[data-filter-key]"))
    .find((element) => element.dataset.filterKey === key);
  if (target) target.focus();
}

function renderFilterPanel(host, onRedraw) {
  host.replaceChildren();
  const change = (key) => {
    onRedraw(key);
  };
  const tagCounts = flowTagCounts();
  const tagsGroup = h(
    "div",
    { class: "filter-group" },
    h(
      "div",
      { class: "filter-label-col" },
      h("span", { class: "filter-label" }, "Tags"),
      h("span", { class: "filter-hint" }, state.tagFilter.size ? "all match" : "filter by tag")
    ),
    h("div", { class: "filter-chips" },
      tagCounts.length === 0
        ? h("span", { class: "faint" }, "No tags declared in this workspace.")
        : tagCounts.map(([tag, count]) => {
            const active = state.tagFilter.has(tag);
            return h(
              "button",
              {
                type: "button",
                class: `filter-chip${active ? " active" : ""}`,
                "data-filter-key": `tag:${tag}`,
                "aria-pressed": active ? "true" : "false",
                onclick: () => {
                  if (state.tagFilter.has(tag)) state.tagFilter.delete(tag);
                  else state.tagFilter.add(tag);
                  change(`tag:${tag}`);
                },
              },
              h("span", { class: "label" }, tag),
              h("span", { class: "count" }, String(count))
            );
          })
    )
  );

  const collectionCountsValue = collectionCounts();
  const collectionChips = [
    h(
      "button",
      {
        type: "button",
        class: `filter-chip${state.collectionFilter === null ? " active" : ""}`,
        "data-filter-key": "collection:all",
        "aria-pressed": state.collectionFilter === null ? "true" : "false",
        onclick: () => {
          state.collectionFilter = null;
          change("collection:all");
        },
      },
      h("span", { class: "label" }, "All flows"),
      h("span", { class: "count" }, String(state.flows.length))
    ),
  ];
  for (const collection of state.collections) {
    const active = state.collectionFilter === collection.key;
    collectionChips.push(
      h(
        "button",
        {
          type: "button",
          class: `filter-chip${active ? " active" : ""}`,
          "data-filter-key": `collection:${collection.key}`,
          "aria-pressed": active ? "true" : "false",
          title: collection.path || collection.id,
          onclick: () => {
            state.collectionFilter = active ? null : collection.key;
            change(`collection:${collection.key}`);
          },
        },
        h("span", { class: "kind" }, collection.kind === "matrix" ? "matrix" : "suite"),
        h("span", { class: "label" }, collection.id),
        h("span", { class: "count" }, String(collectionCountsValue.map.get(collection.key) ?? 0))
      )
    );
  }
  collectionChips.push(
    h(
      "button",
      {
        type: "button",
        class: `filter-chip${state.collectionFilter === "unclassified" ? " active" : ""}`,
        "data-filter-key": "collection:unclassified",
        "aria-pressed": state.collectionFilter === "unclassified" ? "true" : "false",
        onclick: () => {
          state.collectionFilter = state.collectionFilter === "unclassified" ? null : "unclassified";
          change("collection:unclassified");
        },
      },
      h("span", { class: "label" }, "Unclassified"),
      h("span", { class: "count" }, String(collectionCountsValue.unclassified))
    )
  );
  const collectionsGroup = h(
    "div",
    { class: "filter-group" },
    h("div", { class: "filter-label-col" }, h("span", { class: "filter-label" }, "Collections")),
    h("div", { class: "filter-chips" }, collectionChips)
  );

  const groupOptions = [
    ["namespace", "Namespace"],
    ["tag", "Tag"],
    ["collection", "Collection"],
  ];
  const groupControl = h(
    "div",
    { class: "filter-group" },
    h("div", { class: "filter-label-col" }, h("span", { class: "filter-label" }, "Tree grouping")),
    h(
      "div",
      { class: "segmented", role: "group", "aria-label": "Group flows in the tree" },
      groupOptions.map(([value, label]) =>
        h(
          "button",
          {
            type: "button",
            class: state.groupBy === value ? "active" : "",
            "data-filter-key": `group:${value}`,
            "aria-pressed": state.groupBy === value ? "true" : "false",
            onclick: () => {
              state.groupBy = value;
              change(`group:${value}`);
            },
          },
          label
        )
      )
    )
  );

  const options = h(
    "div",
    { class: "filter-options" },
    h(
      "label",
      { class: "check-label" },
      h("input", {
        type: "checkbox",
        "data-filter-key": "option:runnable",
        checked: state.runnableOnly,
        onchange: (event) => {
          state.runnableOnly = event.target.checked;
          change("option:runnable");
        },
      }),
      h("span", {}, "Runnable only")
    ),
    h(
      "label",
      { class: "check-label" },
      h("input", {
        type: "checkbox",
        "data-filter-key": "option:selected",
        checked: state.showSelectedOnly,
        onchange: (event) => {
          state.showSelectedOnly = event.target.checked;
          change("option:selected");
        },
      }),
      h("span", {}, "Selected only")
    )
  );

  host.append(tagsGroup, collectionsGroup, groupControl, options);
}

function createTreeRenderer(host, options) {
  function draw() {
    const previousFocusKey =
      document.activeElement && document.activeElement.dataset
        ? document.activeElement.dataset.focusKey
        : null;
    const flows = options.flows();
    const available =
      typeof options.available === "function" ? options.available() : options.available;
    const busy = typeof options.busy === "function" ? options.busy() : options.busy;
    host.replaceChildren();
    const tree = buildFlowTree(flows);
    if (flows.length === 0) {
      host.append(h("div", { class: "empty" }, "No Flows match the current filters."));
      options.onSelectionChanged?.();
      return;
    }

    function appendLeaf(flow, depth, parentPath) {
      const enabled = runnerFlowSelectable(flow, available);
      const focusKey = `flow:${parentPath}:${flow.id}`;
      const checkbox = h("input", {
        type: "checkbox",
        "data-flow-id": flow.id,
        "data-focus-key": focusKey,
        "aria-label": `Select ${flow.id}`,
      });
      checkbox.checked = state.selectedFlows.has(flow.id);
      checkbox.disabled = Boolean(busy) || !enabled;
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) state.selectedFlows.add(flow.id);
        else state.selectedFlows.delete(flow.id);
        draw();
      });
      const tags = flow.tags || [];
      const visibleTags = tags.slice(0, 3);
      const hiddenTags = tags.length - visibleTags.length;
      const danger = flowDestructiveActions(flow);
      const meta = h("div", { class: "tree-meta" });
      if (!flow.runnable) meta.append(pill("reusable", "purple"));
      else if (!flow.provider) meta.append(pill("no provider", "yellow"));
      if (visibleTags.length) {
        meta.append(
          h(
            "div",
            { class: "chips" },
            visibleTags.map((tag) => chip(tag)),
            hiddenTags > 0 ? chip(`+${hiddenTags}`) : null
          )
        );
      }
      if (danger.length) meta.append(chipList(danger, "danger"));
      host.append(
        h(
          "div",
          {
            class: `tree-row leaf${flow.id === state.activeFlow ? " active" : ""}`,
            "data-flow-id": flow.id,
            style: `padding-left:${8 + depth * 16}px`,
          },
          h("span", { class: "tree-spacer" }),
          h("label", { class: "tree-check", title: `Select ${flow.id}` }, checkbox),
          h(
            "div",
            { class: "tree-flow" },
            h(
              "a",
              {
                href: "#",
                class: "flow-link flow-title",
                onclick: (event) => {
                  event.preventDefault();
                  options.onSelectFlow(flow.id);
                },
              },
              flow.title || flow.id
            ),
            h("span", { class: "flow-id" }, flow.id)
          ),
          meta
        )
      );
    }

    function appendGroup(node, depth) {
      const collapsed = state.collapsedTree.has(node.path);
      const selectable = selectableFlowsInNode(node, available);
      const total = selectable.length;
      const selected = selectable.filter((flow) => state.selectedFlows.has(flow.id)).length;
      const focusKey = `group:${node.path}`;
      const checkbox = h("input", {
        type: "checkbox",
        "data-focus-key": focusKey,
        "aria-label": node.path === "root" ? "Select all shown Flows" : `Select group ${node.label}`,
      });
      checkbox.checked = total > 0 && selected === total;
      checkbox.indeterminate = selected > 0 && selected < total;
      checkbox.disabled = Boolean(busy) || total === 0;
      checkbox.addEventListener("change", () => {
        for (const flow of selectable) {
          if (checkbox.checked) state.selectedFlows.add(flow.id);
          else state.selectedFlows.delete(flow.id);
        }
        draw();
      });
      const hasChildren = node.children.size > 0 || node.flows.length > 0;
      const hasNested = node.children.size > 0;
      const toggle = hasNested
        ? h(
            "button",
            {
              type: "button",
              class: "tree-toggle",
              "data-focus-key": `toggle:${node.path}`,
              "aria-label": collapsed ? `Expand ${node.label}` : `Collapse ${node.label}`,
              "aria-expanded": collapsed ? "false" : "true",
              onclick: () => {
                if (state.collapsedTree.has(node.path)) state.collapsedTree.delete(node.path);
                else state.collapsedTree.add(node.path);
                draw();
              },
            },
            collapsed ? "▸" : "▾"
          )
        : h("span", { class: "tree-spacer" });
      host.append(
        h(
          "div",
          {
            class: `tree-row group${node.path === "root" ? " root" : ""}`,
            style: `padding-left:${8 + depth * 16}px`,
          },
          toggle,
          h("label", { class: "tree-check", title: `Select group ${node.label}` }, checkbox),
          h("span", { class: "tree-label", title: node.title || node.label }, node.label),
          h("span", { class: "tree-count" }, `${selected}/${total}`)
        )
      );
      if (collapsed || !hasChildren) return;
      const childNodes = [...node.children.values()].sort((a, b) => a.label.localeCompare(b.label));
      for (const flow of [...node.flows].sort((a, b) => a.id.localeCompare(b.id))) {
        appendLeaf(flow, depth + 1, node.path);
      }
      for (const child of childNodes) appendGroup(child, depth + 1);
    }

    appendGroup(tree, 0);
    options.onSelectionChanged?.();
    if (previousFocusKey) {
      const target = Array.from(host.querySelectorAll("[data-focus-key]"))
        .find((element) => element.dataset.focusKey === previousFocusKey);
      if (target) target.focus();
    }
  }
  return { draw };
}

function tableToolbar({ redrawTree, sync, available, busy, showRunButton }) {
  const selectedCount = h("span", { class: "selected-count" });
  const selectAll = h(
    "button",
    {
      type: "button",
      class: "pill",
      onclick: () => {
        const flows = visibleFlows().filter((flow) => runnerFlowSelectable(flow, available()));
        for (const flow of flows) state.selectedFlows.add(flow.id);
        redrawTree();
      },
    },
    "Select shown"
  );
  const invert = h(
    "button",
    {
      type: "button",
      class: "pill",
      onclick: () => {
        const flows = visibleFlows().filter((flow) => runnerFlowSelectable(flow, available()));
        for (const flow of flows) {
          if (state.selectedFlows.has(flow.id)) state.selectedFlows.delete(flow.id);
          else state.selectedFlows.add(flow.id);
        }
        redrawTree();
      },
    },
    "Invert shown"
  );
  const clear = h(
    "button",
    {
      type: "button",
      class: "pill",
      onclick: () => {
        state.selectedFlows.clear();
        redrawTree();
      },
    },
    "Clear"
  );
  const runButton = showRunButton
    ? h(
        "button",
        {
          type: "button",
          class: "pill blue",
          onclick: () => showRunner(true),
        },
        "Review in Run"
      )
    : null;
  const toolbar = h(
    "div",
    { class: "toolbar tree-toolbar" },
    h("div", { class: "toolbar-left" }, selectAll, invert, clear),
    h("div", { class: "toolbar-left" }, selectedCount, runButton)
  );
  function syncToolbar() {
    const flows = visibleFlows();
    const selected = selectedRunnerFlows();
    selectedCount.textContent = `${selected.length} selected · ${flows.length} of ${state.flows.length} shown`;
    const disabled = Boolean(busy()) || !available();
    selectAll.disabled = disabled;
    invert.disabled = disabled;
    clear.disabled = disabled || state.selectedFlows.size === 0;
    if (runButton) runButton.disabled = disabled || selected.length === 0;
  }
  return { toolbar, syncToolbar };
}

function loadFlowDetail(flowId) {
  if (state.flowDetails.has(flowId)) return Promise.resolve(state.flowDetails.get(flowId));
  if (state.flowPromises.has(flowId)) return state.flowPromises.get(flowId);
  const promise = api(`/api/flows/${encodeURIComponent(flowId)}`).then(
    (detail) => {
      state.flowDetails.set(flowId, detail);
      state.flowPromises.delete(flowId);
      return detail;
    },
    (error) => {
      state.flowPromises.delete(flowId);
      throw error;
    }
  );
  state.flowPromises.set(flowId, promise);
  return promise;
}

function selectFlow(flowId) {
  state.activeFlow = flowId;
  state.activeRun = null;
  if (state.view !== "explore") {
    showExplore();
    return;
  }
  if (typeof state.exploreTreeDraw === "function") state.exploreTreeDraw();
  if (typeof state.exploreSyncControls === "function") state.exploreSyncControls();
  renderPreviewPane();
}

function showExplore() {
  state.activeRun = null;
  setNav("explore");
  const root = viewRoot();
  root.replaceChildren();
  if (!state.overview) {
    root.append(h("div", { class: "loading" }, "Loading the workspace…"));
    return;
  }
  const overview = state.overview;
  const collections = state.collections;
  const matrices = collections.filter((collection) => collection.kind === "matrix").length;
  const suites = collections.filter((collection) => collection.kind === "suite").length;
  const tagCount = flowTagCounts().length;
  root.append(
    pageHead(
      "Explore flows",
      "See how many Flows exist, group them by namespace, tag, matrix or suite, then preview a Flow's design.",
      h("button", { class: "pill blue", type: "button", onclick: refreshExplore }, "Refresh")
    )
  );
  root.append(
    h(
      "div",
      { class: "stat-grid" },
      stat("Flows", overview.flows.total, `${overview.flows.runnable} runnable · ${overview.flows.reusable} reusable`),
      stat(
        "Collections",
        collections.length,
        `${matrices} ${matrices === 1 ? "matrix" : "matrices"} · ${suites} ${suites === 1 ? "suite" : "suites"}`
      ),
      stat("Tags", tagCount, "available as tree groups and filters"),
      stat("Runs", overview.runs.total, statusSummary(overview.runs.by_status))
    )
  );

  const searchInput = h("input", {
    type: "search",
    id: "explore-search",
    "data-flow-search": true,
    placeholder: "Filter by id, title, tag or path",
    autocomplete: "off",
    spellcheck: "false",
    "aria-label": "Filter flows",
  });
  searchInput.value = state.filter;
  const searchBox = h(
    "div",
    { class: "search-box" },
    searchInput,
    h("kbd", { "aria-hidden": "true" }, "/")
  );
  const filtersHost = h("div", { class: "filter-panel" });
  const treeHost = h("div", { id: "explore-tree", class: "flow-tree" });
  const treeScroll = h("div", { class: "tree-scroll" }, treeHost);
  const available = () => (state.executions ? Boolean(state.executions.available) : true);
  const busy = () => Boolean(state.executions && state.executions.active);
  const toolbar = tableToolbar({
    redrawTree: () => tree.draw(),
    sync: () => syncControls(),
    available,
    busy,
    showRunButton: true,
  });
  const treePane = h(
    "section",
    { class: "panel tree-pane" },
    h(
      "div",
      { class: "panel-head" },
      h("h2", {}, "Flow tree"),
      h("span", { class: "hint" }, "Group by namespace, tag or collection")
    ),
    h("div", { class: "panel-body" }, searchBox, filtersHost, toolbar.toolbar, treeScroll)
  );
  const previewHost = h("div", { id: "flow-preview", class: "preview-pane" });
  root.append(h("div", { class: "explore-layout" }, treePane, previewHost));
  appendCoverageDetails(root, overview);

  const tree = createTreeRenderer(treeHost, {
    flows: () => visibleFlows(),
    available,
    busy,
    onSelectFlow: selectFlow,
    onSelectionChanged: () => syncControls(),
  });
  function drawFilters() {
    renderFilterPanel(filtersHost, (focusKey) => {
      drawFilters();
      tree.draw();
      focusDataKey(focusKey);
    });
  }
  function syncControls() {
    toolbar.syncToolbar();
    if (state.activeFlow) {
      const previewCheck = $("#preview-select-flow");
      if (previewCheck) {
        previewCheck.checked = state.selectedFlows.has(state.activeFlow);
        previewCheck.disabled =
          Boolean(busy()) ||
          !(available()) ||
          !runnerFlowSelectable(flowById(state.activeFlow) || {}, available());
      }
      const runButton = $("#preview-run-flow");
      if (runButton) {
        runButton.disabled = Boolean(busy()) || !(available());
      }
    }
  }
  function applyFilters() {
    drawFilters();
    tree.draw();
  }
  state.exploreTreeDraw = () => tree.draw();
  state.exploreSyncControls = syncControls;
  state.onFilterChanged = () => {
    searchInput.value = state.filter;
    tree.draw();
  };
  searchInput.addEventListener("input", () => {
    state.filter = searchInput.value;
    tree.draw();
  });
  drawFilters();
  tree.draw();
  syncControls();
  renderPreviewPane();
}

function renderPreviewPane() {
  const host = $("#flow-preview");
  if (!host) return;
  if (!state.activeFlow) {
    host.replaceChildren(
      h(
        "section",
        { class: "panel preview-empty" },
        h("strong", {}, "Select a Flow to preview"),
        h("span", {}, "Its graph, steps, tags and collection membership will appear here.")
      )
    );
    return;
  }
  const flowId = state.activeFlow;
  const detail = state.flowDetails.get(flowId);
  if (!detail) {
    host.replaceChildren(
      h(
        "section",
        { class: "panel preview-empty" },
        h("strong", {}, "Loading Flow preview…"),
        h("span", { class: "mono" }, flowId)
      )
    );
    loadFlowDetail(flowId)
      .then(() => {
        if (state.view === "explore" && state.activeFlow === flowId) renderPreviewPane();
      })
      .catch((error) => {
        if (state.view !== "explore" || state.activeFlow !== flowId) return;
        host.replaceChildren(h("div", { class: "error-box" }, String(error && error.message ? error.message : error)));
      });
    return;
  }
  renderFlowPreview(host, detail);
}

function renderFlowPreview(host, detail) {
  const flow = detail.flow;
  const inventory = detail.inventory;
  const run = flow.run || {};
  const graph = detail.graph;
  const collections = state.collectionsIndex.byFlow.get(flow.id) || [];
  const destructive = flowDestructiveActions(flow);
  const canRun = inventory.runnable && run.provider;
  const quickCheckbox = h("input", {
    type: "checkbox",
    id: "preview-select-flow",
    checked: state.selectedFlows.has(flow.id),
  });
  quickCheckbox.disabled =
    !canRun ||
    Boolean(state.executions && state.executions.active) ||
    (state.executions ? !state.executions.available : false);
  quickCheckbox.addEventListener("change", () => {
    if (quickCheckbox.checked) state.selectedFlows.add(flow.id);
    else state.selectedFlows.delete(flow.id);
    if (typeof state.exploreTreeDraw === "function") state.exploreTreeDraw();
    if (typeof state.exploreSyncControls === "function") state.exploreSyncControls();
  });
  const runButton = h(
    "button",
    {
      type: "button",
      class: "pill blue big",
      id: "preview-run-flow",
      onclick: () => startFlow(flow.id),
      disabled:
        !canRun ||
        Boolean(state.executions && state.executions.active) ||
        (state.executions ? !state.executions.available : false),
    },
    "Run this Flow"
  );
  const badges = h(
    "div",
    { class: "preview-badges" },
    pill(inventory.runnable ? "runnable" : "reusable", inventory.runnable ? "green" : "purple"),
    run.provider ? pill(`provider ${run.provider}`, "blue") : null,
    flow.suite ? pill(`suite ${flow.suite}`, "mono") : null,
    ...(inventory.tags || []).map((tag) => pill(tag, "mono")),
    ...(collections.length
      ? collections.map((collection) => pill(`${collection.kind} · ${collection.id}`, "mono"))
      : [pill("unclassified", "mono")]),
    ...(destructive.length ? [pill(`destructive: ${destructive.join(", ")}`, "red")] : [])
  );
  const hero = h(
    "section",
    { class: "panel preview-hero" },
    h(
      "div",
      { class: "preview-title-row" },
      h("div", {}, h("h2", {}, flow.title || flow.id), h("div", { class: "id" }, flow.id)),
      h(
        "div",
        { class: "preview-actions" },
        canRun ? runButton : null,
        canRun
          ? h("label", { class: "check-label" }, quickCheckbox, h("span", {}, "Selected for batch"))
          : null
      )
    ),
    flow.description ? h("p", { class: "preview-desc" }, flow.description) : null,
    badges
  );
  const stats = h(
    "div",
    { class: "stat-grid" },
    stat("Steps", graph.nodes.length - 1, `${(graph.actions || []).length} Actions`),
    stat("Actions", (inventory.actions || []).length, (inventory.actions || []).join(", ") || "none"),
    stat("Calls", (inventory.calls || []).length, (inventory.calls || []).join(", ") || "none"),
    stat("Covers", (inventory.covers || []).length, (inventory.covers || []).join(", ") || "none")
  );
  const graphPanel = panel("Flow graph", `${graph.nodes.length - 1} step node(s) · top to bottom execution`, graphView(graph));
  const stepsPanel = panel("Steps", "execution order", stepList(graph), true);
  const detailsPanel = panel(
    "Details",
    null,
    kv([
      ["Flow id", h("span", { class: "mono" }, flow.id)],
      ["Path", h("span", { class: "mono" }, detail.path)],
      ["Provider", run.provider || "—"],
      ["Suite", inventory.suite || "—"],
      ["Tags", chipList(inventory.tags || [])],
      ["Collections", collections.length ? chipList(collections.map((collection) => `${collection.kind} ${collection.id}`)) : chip("none", "blank")],
      ["Requirements", chipList(inventory.requirements || [])],
      ["Covers", chipList(inventory.covers || [])],
      ["Danger closure", chipList(inventory.danger || [], "danger")],
    ])
  );
  const raw = h("details", { class: "raw" }, h("summary", {}, "Flow document"));
  raw.append(h("pre", { class: "json" }, JSON.stringify(flow, null, 2)));
  host.replaceChildren(
    hero,
    stats,
    graphPanel,
    h("div", { class: "preview-columns" }, stepsPanel, detailsPanel),
    h("section", { class: "panel" }, raw)
  );
}

function graphView(graph) {
  const nodeIds = new Set(graph.nodes.map((node) => node.id));
  const depth = new Map([["$", 0]]);
  for (let pass = 0; pass < graph.nodes.length + 1; pass += 1) {
    let changed = false;
    for (const edge of graph.edges) {
      if (!depth.has(edge.from) || !nodeIds.has(edge.to)) continue;
      const next = depth.get(edge.from) + 1;
      if ((depth.get(edge.to) ?? -1) < next && next <= graph.nodes.length) {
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
  const nodeWidth = 238;
  const nodeHeight = 44;
  const gapX = 26;
  const gapY = 34;
  const pad = 22;
  let maxCols = 1;
  let maxLevel = 0;
  for (const [level, nodes] of groups) {
    maxCols = Math.max(maxCols, nodes.length);
    maxLevel = Math.max(maxLevel, level);
  }
  const width = Math.max(320, pad * 2 + maxCols * (nodeWidth + gapX) - gapX);
  const height = Math.max(104, pad * 2 + (maxLevel + 1) * (nodeHeight + gapY) - gapY);
  const positions = new Map();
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
  const picture = svg("svg", {
    width,
    height,
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": "Flow graph",
  });
  const arrowDefs = svg(
    "defs",
    {},
    ["next", "call_flow", "finally", "branch"].map((kind) => {
      const id = kind === "next" ? "graph-arrow" : `graph-arrow-${kind}`;
      const cls = kind === "next" ? "graph-arrow" : `graph-arrow ${kind}`;
      return svg(
        "marker",
        {
          id,
          viewBox: "0 0 10 10",
          refX: 8,
          refY: 5,
          markerWidth: 7,
          markerHeight: 7,
          orient: "auto-start-reverse",
        },
        svg("path", { class: cls, d: "M 0 1 L 9 5 L 0 9 Z" })
      );
    })
  );
  picture.append(arrowDefs);

  for (const edge of graph.edges) {
    const from = positions.get(edge.from);
    const to = positions.get(edge.to);
    if (!from || !to || edge.from === edge.to) continue;
    let d;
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
    picture.append(
      svg("path", {
        class: `graph-edge ${kind}`,
        d,
        "marker-end": `url(#${marker})`,
      })
    );
  }

  for (const node of graph.nodes) {
    const position = positions.get(node.id);
    const label = node.action || node.flow || (node.kind === "flow" ? "Flow root" : node.kind);
    const subtitle =
      node.id === "$"
        ? "flow start"
        : node.kind === "flow_ref"
          ? `flow ref · ${node.flow}`
          : node.id;
    const title = `${node.id} · ${node.kind}${node.action ? ` · ${node.action}` : ""}${node.description ? `\n${node.description}` : ""}`;
    picture.append(
      svg(
        "g",
        { class: `graph-node ${node.kind}` },
        svg("title", {}, title),
        svg("rect", { x: position.x, y: position.y, width: nodeWidth, height: nodeHeight, rx: 8 }),
        svg("text", { class: "label", x: position.x + 11, y: position.y + 17 }, truncate(label, 28)),
        svg("text", { class: "kind", x: position.x + 11, y: position.y + 33 }, truncate(subtitle, 32))
      )
    );
  }
  return h("div", { class: "graph-wrap" }, picture);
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
          { class: "step-main", style: `padding-left:${indent * 16}px` },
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

function collectGaps(overview) {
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
  return gaps;
}

function appendCoverageDetails(root, overview) {
  const gaps = collectGaps(overview);
  const body = gaps.length
    ? h(
        "div",
        { class: "kv" },
        ...gaps.flatMap(([label, values, className]) => [
          h("dt", {}, label),
          h("dd", {}, chipList(values, className)),
        ])
      )
    : h("div", { class: "empty" }, "No coverage or declaration gaps detected.");
  const details = h(
    "details",
    { class: "panel coverage-details" },
    h(
      "summary",
      {},
      gaps.length
        ? `Coverage and declaration checks · ${gaps.length} item${gaps.length === 1 ? "" : "s"} need attention`
        : "Coverage and declaration checks · all clear"
    ),
    h("div", { class: "panel-body" }, body)
  );
  root.append(details);
}

async function refreshExplore() {
  try {
    await loadAllData();
    renderWorkspace();
    if (state.view === "explore") showExplore();
  } catch (error) {
    toast(String(error && error.message ? error.message : error), "error");
  }
}

function showRunner(resetCompleted) {
  stopExecutionPolling();
  if (resetCompleted) {
    state.completedExecution = null;
  }
  state.activeFlow = null;
  state.activeRun = null;
  setNav("run");
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, "Loading executions…"));
  api("/api/executions")
    .then((data) => {
      if (state.view !== "run") return;
      state.executions = data;
      if (data.active) {
        state.activeExecution = data.active;
        state.completedExecution = null;
      } else if (!state.completedExecution) {
        state.activeExecution = null;
      }
      renderRunnerView();
      if (data.active) startExecutionPolling();
    })
    .catch(renderError);
}

function renderRunnerView() {
  const root = viewRoot();
  root.replaceChildren();
  const data = state.executions || {
    available: false,
    active: null,
    recent: [],
    reason: "unavailable",
  };
  const active = data.active || state.activeExecution;
  if (active) {
    renderLiveView(root, active, data);
    return;
  }
  if (state.completedExecution) {
    renderCompletedView(root, state.completedExecution, data);
    return;
  }
  renderRunSelectionView(root, data);
}

function renderRunSelectionView(root, data) {
  const available = Boolean(data.available);
  const searchInput = h("input", {
    type: "search",
    id: "run-search",
    "data-flow-search": true,
    placeholder: "Filter by id, title, tag or path",
    autocomplete: "off",
    spellcheck: "false",
    "aria-label": "Filter flows for the batch",
  });
  searchInput.value = state.filter;
  const searchBox = h(
    "div",
    { class: "search-box" },
    searchInput,
    h("kbd", { "aria-hidden": "true" }, "/")
  );
  const filtersHost = h("div", { class: "filter-panel" });
  const treeHost = h("div", { id: "runner-tree", class: "flow-tree" });
  const treeScroll = h("div", { class: "tree-scroll" }, treeHost);
  const isAvailable = () => available;
  const isBusy = () => !available;
  const toolbar = tableToolbar({
    redrawTree: () => tree.draw(),
    sync: () => syncSelection(),
    available: isAvailable,
    busy: isBusy,
    showRunButton: false,
  });
  const treePane = h(
    "section",
    { class: "panel tree-pane" },
    h(
      "div",
      { class: "panel-head" },
      h("h2", {}, "Select Flows"),
      h("span", { class: "hint" }, "Group, filter, then check the runnable leaves")
    ),
    h("div", { class: "panel-body" }, searchBox, filtersHost, toolbar.toolbar, treeScroll)
  );

  const queueHost = h("div", { class: "queue-list" });
  const approvalInput = h("input", { id: "runner-approve", type: "checkbox" });
  const approvalLabel = h("span", {});
  const approvalWrap = h("div", { class: "approval-row", hidden: true }, h("label", { class: "check-label" }, approvalInput, approvalLabel));
  approvalInput.addEventListener("change", () => {
    state.approveDestructive = approvalInput.checked;
  });
  const startButton = h(
    "button",
    { type: "button", class: "pill blue big", id: "start-batch", onclick: startSelectedExecution },
    "Start batch"
  );
  const summary = h(
    "section",
    { class: "panel run-summary" },
    h("div", { class: "panel-head" }, h("h2", {}, "Batch queue"), h("span", { class: "hint" }, "serial · one Flow at a time")),
    h(
      "div",
      { class: "panel-body" },
      queueHost,
      approvalWrap,
      h("div", { class: "run-start-row" }, startButton, h("span", { class: "muted" }, "Approved destructive Actions apply to this batch only."))
    )
  );
  const layout = h("div", { class: "run-layout" }, treePane, summary);

  root.append(
    pageHead(
      "Run a batch",
      "Select runnable Flows here; the queue runs them one at a time through the flowwright CLI.",
      pill(available ? "execution ready" : "execution unavailable", available ? "green" : "yellow"),
      h("button", { class: "pill", type: "button", onclick: () => showHistory("runs") }, "Open history")
    )
  );
  if (!available) {
    root.append(h("div", { class: "error-box" }, `Execution unavailable: ${data.reason || "unknown reason"}`));
  }
  root.append(layout);

  const tree = createTreeRenderer(treeHost, {
    flows: () => visibleFlows(),
    available: isAvailable,
    busy: isBusy,
    onSelectFlow: selectFlow,
    onSelectionChanged: () => syncSelection(),
  });
  function drawFilters() {
    renderFilterPanel(filtersHost, (focusKey) => {
      drawFilters();
      tree.draw();
      focusDataKey(focusKey);
    });
  }
  function syncSelection() {
    toolbar.syncToolbar();
    const selected = selectedRunnerFlows();
    queueHost.replaceChildren();
    if (selected.length === 0) {
      queueHost.append(h("div", { class: "queue-empty" }, "No Flows selected yet. Check leaves in the tree to build the batch."));
    } else {
      selected.forEach((flow, index) => {
        queueHost.append(
          h(
            "div",
            { class: "queue-item" },
            h("span", { class: "order" }, String(index + 1).padStart(2, "0")),
            h(
              "div",
              { class: "body" },
              h(
                "a",
                {
                  href: "#",
                  class: "flow-link title",
                  onclick: (event) => {
                    event.preventDefault();
                    selectFlow(flow.id);
                  },
                },
                flow.title || flow.id
              ),
              h("span", { class: "id" }, flow.id)
            ),
            h(
              "button",
              {
                type: "button",
                class: "pill red",
                "aria-label": `Remove ${flow.id} from the batch`,
                onclick: () => {
                  state.selectedFlows.delete(flow.id);
                  tree.draw();
                },
              },
              "Remove"
            )
          )
        );
      });
    }
    const destructive = selectedDestructiveActions();
    if (destructive.length === 0) state.approveDestructive = false;
    approvalWrap.hidden = destructive.length === 0;
    approvalInput.checked = destructive.length > 0 && state.approveDestructive;
    approvalInput.disabled = !available;
    approvalLabel.textContent = `Approve destructive Actions: ${destructive.join(", ")}`;
    startButton.disabled = !available || selected.length === 0;
    startButton.textContent = selected.length ? `Start batch (${selected.length})` : "Start batch";
  }
  state.onFilterChanged = () => {
    searchInput.value = state.filter;
    tree.draw();
  };
  searchInput.addEventListener("input", () => {
    state.filter = searchInput.value;
    tree.draw();
  });
  drawFilters();
  tree.draw();
  syncSelection();
}

function liveStepBlock(current, progress, extraActive) {
  const elapsed = Number(current.elapsed_s || 0);
  const long = elapsed >= 8.0;
  const event = progress && progress.last_event;
  const eventText = event
    ? [event.kind, event.action, event.status].filter(Boolean).join(" ")
    : null;
  const note = long
    ? `This step has been active for ${formatElapsed(elapsed)} — it may be waiting or stuck.`
    : eventText
      ? `Last event: ${eventText}`
      : "Waiting for the step to finish";
  const others = extraActive || [];
  return h(
    "div",
    { class: `live-step${long ? " long" : ""}` },
    h(
      "div",
      { class: "step-line" },
      h("span", { class: "step-pointer" }, current.pointer || "—"),
      current.action ? h("span", { class: "step-action" }, current.action) : null,
      h("span", { class: "step-time" }, `running ${formatElapsed(elapsed)}`)
    ),
    h("div", { class: "step-note" }, note),
    others.length
      ? h(
          "div",
          { class: "step-parallel" },
          h("span", { class: "muted" }, `${others.length} other active step${others.length === 1 ? "" : "s"}:`),
          others.map((entry) =>
            h(
              "span",
              { class: "step-parallel-item" },
              h("span", { class: "step-pointer" }, entry.pointer || "—"),
              entry.action ? h("span", { class: "step-action" }, entry.action) : null,
              h("span", { class: "step-time" }, formatElapsed(entry.elapsed_s || 0))
            )
          )
        )
      : null
  );
}

function renderLiveView(root, job, data) {
  const totals = job.totals || {};
  const total = (job.flows || []).length;
  const finished =
    (totals.passed || 0) +
    (totals.failed || 0) +
    (totals.error || 0) +
    (totals.cancelled || 0);
  const failed = (totals.failed || 0) + (totals.error || 0);
  const percent = total ? Math.round((finished / total) * 100) : 0;
  const stopButton = h(
    "button",
    { type: "button", class: "pill red big", onclick: cancelExecution },
    "Stop batch"
  );
  root.append(
    pageHead(
      "Live execution",
      `Batch ${job.id} · serial queue through the flowwright CLI`,
      statusPill(job.status),
      pill(`${finished}/${total} finished`, "mono"),
      pill(durationText(job.duration_s), "mono"),
      failed ? pill(`${failed} failed`, "red") : null,
      (totals.cancelled || 0) ? pill(`${totals.cancelled} cancelled`, "purple") : null,
      stopButton
    )
  );
  const progressPanel = h(
    "section",
    { class: "panel" },
    h(
      "div",
      { class: "panel-body live-summary" },
      h(
        "div",
        { class: "progress-caption" },
        h("span", {}, `${finished} of ${total} Flows finished`),
        h("span", { class: "mono" }, `${percent}% · ${durationText(job.duration_s)}`)
      ),
      h(
        "div",
        {
          class: "progress-track",
          role: "progressbar",
          "aria-label": "Batch progress",
          "aria-valuemin": "0",
          "aria-valuemax": String(total || 1),
          "aria-valuenow": String(finished),
        },
        h("div", { class: `progress-fill${job.status === "cancelled" ? " failed" : ""}`, style: `width:${percent}%` })
      )
    )
  );
  root.append(progressPanel);

  const items = job.items || [];
  const activeItem = items.find((item) => item.status === "running");
  const activeCard = h("section", { class: "panel live-active" });
  if (activeItem) {
    const progress = activeItem.progress;
    const current = progress && progress.current;
    activeCard.append(
      h("div", { class: "label" }, "Currently running"),
      h(
        "div",
        { class: "flow-line" },
        h("span", { class: "flow-title" }, flowTitle(activeItem.flow_id)),
        h("span", { class: "mono muted" }, activeItem.flow_id),
        statusPill("running")
      ),
      current
        ? liveStepBlock(
            current,
            progress,
            (progress.active || []).filter((entry) => entry.pointer !== current.pointer)
          )
        : h("div", { class: "detail muted" }, progress ? `Phase: ${progress.phase}…` : "Starting the Flow process…"),
      h(
        "div",
        { class: "detail muted" },
        progress
          ? `Phase: ${progress.phase || "starting"} · ${progress.steps_finished || 0} step(s) finished · ${progress.steps_started || 0} started`
          : "Waiting for the first progress event."
      )
    );
  } else {
    activeCard.append(h("div", { class: "label" }, "Current Flow"), h("div", { class: "muted" }, "No Flow is active right now."));
  }
  root.append(activeCard);

  const itemsHost = h("div", { class: "live-items" });
  items.forEach((item, index) => {
    const right = h(
      "div",
      { class: "right" },
      statusPill(item.status),
      h("span", { class: "mono faint" }, durationText(item.duration_s)),
      item.run_name
        ? h("button", { type: "button", class: "pill blue", onclick: () => showRun(item.run_name) }, "View run")
        : null
    );
    const row = h(
      "div",
      { class: `live-item${item.status === "running" ? " running" : ""}` },
      h(
        "div",
        { class: "live-item-head" },
        h("span", { class: "order" }, String(index + 1).padStart(2, "0")),
        h(
          "a",
          {
            href: "#",
            class: "flow-link flow-title",
            onclick: (event) => {
              event.preventDefault();
              selectFlow(item.flow_id);
            },
          },
          flowTitle(item.flow_id)
        ),
        h("span", { class: "flow-id" }, item.flow_id),
        right
      )
    );
    if (item.status === "running") {
      if (item.progress && item.progress.current) {
        row.append(liveStepBlock(item.progress.current, item.progress));
      } else {
        row.append(h("div", { class: "detail muted" }, item.progress ? `Phase: ${item.progress.phase}…` : "Starting…"));
      }
    } else if (item.status === "pending") {
      row.append(h("div", { class: "detail muted" }, "Queued — waiting for earlier Flows in the batch."));
    }
    if (item.error) row.append(h("div", { class: "detail", style: "color: var(--red)" }, item.error));
    itemsHost.append(row);
  });
  const itemsPanel = h(
    "section",
    { class: "panel" },
    h("div", { class: "panel-head" }, h("h2", {}, "Batch items"), h("span", { class: "hint" }, `${items.length} Flow(s) · live state every 0.4s`)),
    itemsHost
  );
  root.append(itemsPanel);
}

function renderCompletedView(root, job, data) {
  const totals = job.totals || {};
  const total = (job.flows || []).length;
  const finished =
    (totals.passed || 0) +
    (totals.failed || 0) +
    (totals.error || 0) +
    (totals.cancelled || 0);
  const failed = (totals.failed || 0) + (totals.error || 0);
  const cancelled = job.status === "cancelled";
  root.append(
    pageHead(
      cancelled ? "Batch cancelled" : "Batch finished",
      `Batch ${job.id} · serial queue through the flowwright CLI`,
      statusPill(job.status),
      pill(`${finished}/${total} finished`, "mono"),
      pill(durationText(job.duration_s), "mono"),
      (totals.failed || 0) ? pill(`${totals.failed} failed`, "red") : null,
      (totals.error || 0) ? pill(`${totals.error} error`, "yellow") : null
    )
  );
  root.append(
    h(
      "div",
      { class: "completed-actions" },
      h(
        "button",
        {
          type: "button",
          class: "pill blue big",
          onclick: () => {
            state.completedExecution = null;
            renderRunnerView();
          },
        },
        "Start another batch"
      ),
      h("button", { type: "button", class: "pill big", onclick: () => showHistory("runs") }, "Open run history")
    )
  );
  const percent = total ? Math.round((finished / total) * 100) : 0;
  root.append(
    h(
      "section",
      { class: "panel" },
      h(
        "div",
        { class: "panel-body live-summary" },
        h(
          "div",
          { class: "progress-caption" },
          h("span", {}, `${finished} of ${total} Flows finished${failed ? ` · ${failed} need attention` : ""}`),
          h("span", { class: "mono" }, `${percent}%`)
        ),
        h(
          "div",
          { class: "progress-track", role: "progressbar", "aria-label": "Batch result", "aria-valuemin": "0", "aria-valuemax": String(total || 1), "aria-valuenow": String(finished) },
          h("div", { class: `progress-fill${cancelled ? " failed" : failed ? " failed" : " done"}`, style: `width:${percent}%` })
        ),
        (job.approvals || []).length
          ? h("div", { class: "muted" }, `Approved destructive Actions: ${job.approvals.join(", ")}`)
          : h("div", { class: "muted" }, "No destructive Actions were approved for this batch.")
      )
    )
  );
  const body = h("tbody");
  (job.items || []).forEach((item, index) => {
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
            flowTitle(item.flow_id)
          ),
          h("div", { class: "mono faint" }, item.flow_id)
        ),
        h("td", {}, statusPill(item.status)),
        h("td", { class: "num" }, item.exit_code ?? "—"),
        h("td", { class: "num" }, durationText(item.duration_s)),
        h("td", {}, item.run_name ? h("button", { type: "button", class: "pill blue", onclick: () => showRun(item.run_name) }, "View run") : "—"),
        h("td", {}, item.error ? h("span", { class: "muted" }, item.error) : "—")
      )
    );
  });
  root.append(
    panel(
      "Results",
      `${total} Flow(s)`,
      h(
        "table",
        {},
        h(
          "thead",
          {},
          h("tr", {}, h("th", {}, "#"), h("th", {}, "Flow"), h("th", {}, "Status"), h("th", {}, "Exit"), h("th", {}, "Time"), h("th", {}, "Evidence"), h("th", {}, "Detail"))
        ),
        body
      ),
      true
    )
  );
}

async function cancelExecution() {
  const active = (state.executions && state.executions.active) || state.activeExecution;
  if (!active) return;
  try {
    await postJson(`/api/executions/${encodeURIComponent(active.id)}/cancel`, {});
    await refreshRunnerExecutions();
  } catch (error) {
    toast(String(error.message || error), "error");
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
    const previous = state.activeExecution;
    state.executions = data;
    if (data.active) {
      state.activeExecution = data.active;
      state.completedExecution = null;
      renderRunnerView();
      return;
    }
    state.activeExecution = null;
    if (previous) {
      const finished = (data.recent || []).find((job) => job.id === previous.id);
      if (finished) state.completedExecution = finished;
    }
    stopExecutionPolling();
    renderRunnerView();
    api("/api/runs")
      .then((runs) => {
        state.runs = runs.runs;
      })
      .catch(() => {});
  } catch (error) {
    stopExecutionPolling();
    toast(String(error.message || error), "error");
  }
}

async function submitExecution(flowIds, approvals) {
  try {
    const data = await postJson("/api/executions", { flows: flowIds, approvals: approvals || [] });
    const previous = state.executions || {
      schema: "flowwright.console.executions/v1",
      available: true,
      recent: [],
      active: null,
    };
    const active = data.execution;
    state.executions = Object.assign({}, previous, { active });
    state.activeExecution = active;
    state.completedExecution = null;
    state.approveDestructive = false;
    if (state.view === "run") {
      renderRunnerView();
      startExecutionPolling();
      setTimeout(() => {
        if (state.view === "run") refreshRunnerExecutions();
      }, 80);
    }
    return true;
  } catch (error) {
    toast(String(error.message || error), "error");
    if (state.view === "run") renderRunnerView();
    return false;
  }
}

async function startFlow(flowId) {
  const flow = flowById(flowId);
  const destructive = flow ? flowDestructiveActions(flow) : [];
  if (
    destructive.length > 0 &&
    !window.confirm(`Approve destructive Actions: ${destructive.join(", ")}?`)
  ) {
    return;
  }
  if (state.executions && state.executions.active) {
    showRunner(false);
    return;
  }
  const ok = await submitExecution([flowId], destructive);
  if (ok) showRunner(false);
}

async function startSelectedExecution() {
  const flows = selectedRunnerFlows().map((flow) => flow.id);
  if (flows.length === 0) {
    toast("Select at least one runnable Flow.", "error");
    return;
  }
  const destructive = selectedDestructiveActions();
  if (destructive.length > 0 && !state.approveDestructive) {
    toast(`Check "Approve destructive Actions" before starting: ${destructive.join(", ")}`, "error");
    return;
  }
  await submitExecution(flows, destructive.length > 0 ? destructive : []);
}

const HISTORY_TABS = [
  { id: "runs", label: "Runs" },
  { id: "matrices", label: "Matrix results" },
  { id: "suites", label: "Suite results" },
];

function historyTabs(active) {
  return h(
    "div",
    { class: "subtabs", role: "tablist", "aria-label": "History sections" },
    HISTORY_TABS.map((tab) =>
      h(
        "button",
        {
          type: "button",
          role: "tab",
          class: tab.id === active ? "active" : "",
          "aria-selected": tab.id === active ? "true" : "false",
          onclick: () => showHistory(tab.id),
        },
        tab.label
      )
    )
  );
}

function showHistory(tab) {
  const activeTab = tab || "runs";
  state.activeFlow = null;
  state.activeRun = null;
  state.historyTab = activeTab;
  setNav("history");
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, "Loading history…"));
  const source =
    activeTab === "runs"
      ? api("/api/runs")
      : activeTab === "matrices"
        ? api("/api/matrices")
        : api("/api/suite-results");
  source
    .then((data) => {
      if (state.view !== "history" || state.historyTab !== activeTab) return;
      if (activeTab === "runs") state.runs = data.runs;
      const root = viewRoot();
      root.replaceChildren();
      const badges = [];
      if (activeTab === "runs") badges.push(pill(`${data.runs.length} run(s)`, "blue"));
      if (activeTab === "matrices") badges.push(pill(`${data.matrices.length} result(s)`, "blue"));
      if (activeTab === "suites") badges.push(pill(`${data.suites.length} result(s)`, "blue"));
      root.append(
        pageHead(
          "History",
          "Evidence runs, matrix results and suite summaries under artifact_root.",
          ...badges,
          h(
            "button",
            { type: "button", class: "pill blue", onclick: () => showHistory(state.historyTab) },
            "Refresh"
          )
        )
      );
      root.append(historyTabs(activeTab));
      if (activeTab === "runs") {
        root.append(panel("Runs", "newest first", runsTable(data.runs), true));
        return;
      }
      if (activeTab === "matrices") {
        root.append(panel("Matrix results", "newest first", matricesTable(data.matrices), true));
        return;
      }
      const declared = (state.overview && state.overview.suites && state.overview.suites.items) || [];
      if (declared.length) root.append(panel("Declared suites", `${declared.length} declared`, suitesTable(declared), true));
      root.append(panel("Suite results", "newest first", suiteResultsTable(data.suites), true));
    })
    .catch(renderError);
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
  if (!rows || rows.length === 0) return h("div", { class: "empty" }, "No runs under artifact_root.");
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
      h("tr", {}, h("th", {}, "Status"), h("th", {}, "Flow"), h("th", {}, "Evidence"), h("th", {}, "Exit"), h("th", {}, "Flow hash"), h("th", {}, "Time"))
    ),
    body
  );
}

function matricesTable(rows) {
  if (!rows || rows.length === 0) return h("div", { class: "empty" }, "No matrix summaries under artifact_root.");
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
  if (!rows || rows.length === 0) return h("div", { class: "empty" }, "No suite results under artifact_root.");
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

function showActions() {
  state.activeFlow = null;
  state.activeRun = null;
  setNav("actions");
  const actions = (state.actions && state.actions.actions) || [];
  const root = viewRoot();
  root.replaceChildren();
  root.append(
    pageHead(
      "Actions",
      "The committed Action manifest snapshot; lint consumes the same registry surface.",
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
      h("tr", {}, h("th", {}, "Action"), h("th", {}, "Effects"), h("th", {}, "Danger"), h("th", {}, "Arguments"), h("th", {}, "Required"), h("th", {}, "Providers"))
    ),
    body
  );
  root.append(panel("Registry", `version ${state.actions.registry_version || "—"}`, table, true));
}

function showMatrix(name) {
  state.activeRun = null;
  state.activeFlow = null;
  state.historyTab = "matrices";
  setNav("history");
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
          h("button", { type: "button", class: "pill blue", onclick: () => showMatrix(detail.name) }, "Reload"),
          h("button", { type: "button", class: "pill", onclick: () => showHistory("matrices") }, "Back")
        )
      );
      root.append(
        h(
          "div",
          { class: "stat-grid" },
          stat("Cells", cells.length, totalsText(summary.totals)),
          stat("Flows", ((summary.matrix || {}).flows || []).length, ((summary.matrix || {}).flows || []).join(", ") || "none"),
          stat("Flake rate", summary.flake_rate == null ? "—" : `${(summary.flake_rate * 100).toFixed(1)}%`, `budget ${summary.flake_budget ?? 0}`),
          stat("Shard", summary.shard ? `${summary.shard.index}/${summary.shard.count}` : "all", null)
        )
      );
      const body = h("tbody");
      for (const cell of cells) {
        const attempts = cell.attempts || [];
        const inputs = cell.inputs && Object.keys(cell.inputs).length ? JSON.stringify(cell.inputs) : "";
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
      root.append(
        panel(
          "Cells",
          `${cells.length} cell(s)`,
          h(
            "table",
            {},
            h("thead", {}, h("tr", {}, h("th", {}, "Status"), h("th", {}, "Cell"), h("th", {}, "Category"), h("th", {}, "Inputs"), h("th", {}, "Time"), h("th", {}, "Attempts"), h("th", {}, "Detail"))),
            body
          ),
          true
        )
      );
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

function showSuiteResult(name) {
  state.activeRun = null;
  state.activeFlow = null;
  state.historyTab = "suites";
  setNav("history");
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
          h("button", { type: "button", class: "pill blue", onclick: () => showSuiteResult(detail.name) }, "Reload"),
          h("button", { type: "button", class: "pill", onclick: () => showHistory("suites") }, "Back")
        )
      );
      root.append(
        h(
          "div",
          { class: "stat-grid" },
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
      root.append(
        panel(
          "Entries",
          `${entries.length} entr${entries.length === 1 ? "y" : "ies"}`,
          h(
            "table",
            {},
            h("thead", {}, h("tr", {}, h("th", {}, "Status"), h("th", {}, "Role"), h("th", {}, "Flow"), h("th", {}, "Category"), h("th", {}, "Modifier"), h("th", {}, "Time"), h("th", {}, "Detail"))),
            body
          ),
          true
        )
      );
      const raw = h("details", { class: "raw" }, h("summary", {}, "Suite summary JSON"));
      raw.append(h("pre", { class: "json" }, JSON.stringify(summary, null, 2)));
      root.append(h("section", { class: "panel" }, raw));
    })
    .catch(renderError);
}

function showRun(name) {
  state.activeRun = name;
  state.activeFlow = null;
  state.historyTab = "runs";
  setNav("history");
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
      h("button", { type: "button", class: "pill blue", onclick: () => showCompare(select.value, detail.name) }, "Compare")
    )
  );
}

function renderRecording(recording) {
  if (!recording) return null;
  const document = recording.document || {};
  const actions = document.actions || [];
  const body = h("tbody");
  actions.forEach((action, index) => {
    const payload = action.status === "error" ? `${action.category || "error"}: ${action.error || ""}` : JSON.stringify(action.result);
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "num" }, index + 1),
        h("td", { class: "mono" }, action.action || "—"),
        h("td", { class: "mono" }, action.pointer || "—"),
        h("td", {}, statusPill(action.status)),
        h("td", {}, h("details", { class: "trace-detail" }, h("summary", {}, truncate(payload, 100)), h("pre", {}, payload.slice(0, 20000))))
      )
    );
  });
  const table = actions.length
    ? h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "#"), h("th", {}, "Action"), h("th", {}, "Pointer"), h("th", {}, "Status"), h("th", {}, "Result / error"))), body)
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
    ? h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Span"), h("th", {}, "Status"), h("th", {}, "Events"), h("th", {}, "Duration"))), body)
    : h("div", { class: "empty" }, "This trace has no spans.");
  return panel("OTel", `${otel.source} · ${otel.span_count} span(s) · ${otel.event_count} event(s)`, h("div", {}, summary, table), true);
}

function renderRun(detail) {
  const outcome = detail.outcome || {};
  const manifest = detail.manifest || {};
  const status = outcome.status || "unknown";
  const root = viewRoot();
  root.replaceChildren();
  const hasOtel = detail.otel != null;
  const hasRecording = detail.recording != null;
  const flowId = outcome.flow_id || manifest.flow_id || null;
  const subtitle = flowId
    ? h(
        "span",
        {},
        h(
          "a",
          {
            href: "#",
            class: "flow-link mono",
            onclick: (event) => {
              event.preventDefault();
              selectFlow(flowId);
            },
          },
          flowId
        )
      )
    : null;
  root.append(
    pageHead(
      detail.name,
      subtitle,
      statusPill(status),
      pill(`exit ${outcome.exit_code ?? "—"}`, "mono"),
      hasRecording ? pill("recording", "purple") : null,
      hasOtel ? pill(`otel ${detail.otel.span_count}`, "blue") : null,
      h("button", { type: "button", class: "pill blue", onclick: () => showRun(detail.name) }, "Reload"),
      h("button", { type: "button", class: "pill", onclick: () => showHistory("runs") }, "Back to runs")
    )
  );
  if (outcome.error) root.append(h("div", { class: "error-box" }, outcome.error));
  root.append(
    h(
      "div",
      { class: "stat-grid" },
      stat("Flow hash", shortHash(outcome.flow_hash || manifest.flow_hash), "canonical AST + referenced Flows"),
      stat("Registry hash", shortHash(outcome.registry_hash || manifest.registry_hash), `provider ${manifest.provider || "—"}`),
      stat("Events", detail.trace.length, "trace.jsonl"),
      stat("Files", detail.files.length, formatBytes(detail.files.reduce((sum, file) => sum + file.size, 0)))
    )
  );
  const compare = compareControls(detail);
  if (compare) root.append(compare);
  const softFailures = (outcome.soft_failures || []).join(" · ");
  const cleanup = outcome.cleanup_error ? `${outcome.cleanup_category || "error"}: ${outcome.cleanup_error}` : "—";
  const capture = outcome.failure_capture ? JSON.stringify(outcome.failure_capture) : "—";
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
  raw.append(h("pre", { class: "json" }, JSON.stringify({ manifest: detail.manifest, outcome: detail.outcome }, null, 2)));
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
  setNav("history");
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
      h("button", { type: "button", class: "pill", onclick: () => showRun(left.name) }, "Left run"),
      h("button", { type: "button", class: "pill", onclick: () => showRun(right.name) }, "Right run"),
      h("button", { type: "button", class: "pill", onclick: () => showHistory("runs") }, "Back to history")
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
  const leftValues = Object.assign({}, verdict.left || {}, { flow_hash: left.flow_hash, registry_hash: left.registry_hash });
  const rightValues = Object.assign({}, verdict.right || {}, { flow_hash: right.flow_hash, registry_hash: right.registry_hash });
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
      h("tr", { class: changed ? "compare-changed" : "" }, h("td", {}, label), h("td", { class: "mono" }, leftText), h("td", { class: "mono" }, rightText))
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
    h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Kind"), h("th", {}, "Left"), h("th", {}, "Right"), h("th", {}, "Delta"))), kindBody),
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
  root.append(panel("Artifact files", files.changed ? "file set changed" : "file set identical", kv(fileRows.map(([label, values]) => [label, chipList(values, "mono")]))));
}

function fileGrid(runName, files) {
  if (!files || files.length === 0) return h("div", { class: "empty" }, "This run wrote no files.");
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
  if (!events || events.length === 0) return h("div", { class: "empty" }, "No trace events.");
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
        h("td", {}, detail ? h("details", { class: "trace-detail" }, h("summary", {}, truncate(detail.replace(/\s+/g, " "), 90)), h("pre", {}, detail.slice(0, 20000))) : "")
      )
    );
  });
  const table = h(
    "table",
    {},
    h("thead", {}, h("tr", {}, h("th", {}, "#"), h("th", {}, "Kind"), h("th", {}, "Pointer"), h("th", {}, "Action"), h("th", {}, "Status"), h("th", {}, "Detail"))),
    body
  );
  if (events.length > shown.length) {
    return h("div", {}, table, h("div", { class: "panel-body muted" }, `Showing ${shown.length} of ${events.length} events.`));
  }
  return table;
}

function renderError(error) {
  const root = viewRoot();
  root.replaceChildren();
  root.append(pageHead("Console error", String(error && error.message ? error.message : error)));
  root.append(h("div", { class: "error-box" }, "The console could not read this view. Check the server terminal for details."));
}

function boot() {
  loadAllData()
    .then(() => {
      renderWorkspace();
      showExplore();
    })
    .catch(renderError);

  document.querySelectorAll("#nav button").forEach((button) => {
    button.addEventListener("click", () => {
      const view = button.dataset.view;
      if (view === "explore") showExplore();
      else if (view === "run") showRunner(true);
      else if (view === "history") showHistory("runs");
      else if (view === "actions") showActions();
    });
  });

  document.addEventListener("keydown", (event) => {
    const active = document.activeElement;
    const isInput = active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA");
    if (event.key === "/" && !isInput) {
      const search = document.querySelector("[data-flow-search]");
      if (search) {
        event.preventDefault();
        search.focus();
      }
    } else if (event.key === "Escape" && active && active.matches && active.matches("[data-flow-search]")) {
      active.value = "";
      state.filter = "";
      if (typeof state.onFilterChanged === "function") state.onFilterChanged();
      active.blur();
    }
  });
}

boot();
