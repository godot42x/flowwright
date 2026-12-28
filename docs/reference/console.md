[English](console.md) | [中文](console.zh-CN.md) · [README](../../README.md)

# Console

This reference covers the `flowwright console` server, API endpoints, React
frontend, prototype editor, instances view and deep links. See
[invariants.md](../invariants.md) for authoritative rules.

## Server and frontend

`flowwright console` serves a local single-page workbench. It shows Flows and
their static graph, the Action snapshot, every evidence run under
`artifact_root`, and a human-triggered execution view. Runs include
manifest/outcome, trace events, screenshots and other files.

The browser UI is a React + TypeScript + Vite app in `web/`. The build output
is `web/dist/`, and the Python server serves it at `/` plus `/assets/*`. Build
it before starting the console:

```sh
cd web && npm ci && npm run build
```

Node/npm are build-time tools only. The running console needs neither Node nor
a CDN. The server uses only the standard library; Flow YAML decoding uses
PyYAML. The server binds loopback by default. It refuses paths outside a run
directory.

The console process never imports project provider modules. It remains the
long-running authority for queue, job, progress and cancellation state.

All console JSON and text/JSON/JSONL file reads pass through the workspace
redactor. Console re-redacts files on read, even when an older run wrote them
before the policy existed.

The old single-file `console_assets/app.js` frontend and the temporary `/next`
preview path were removed. Only the React build is served at `/`. The `/editor`
route serves the separate prototype `console_assets/editor.*`.

## Workbench modes

The workbench has four top-level modes. Explore previews Flows, groups and
graphs. Run selects and monitors a batch. History shows runs and test plan
results. Actions shows the Action registry snapshot.

### Explore

Explore shows total Flow, test-plan, tag and run counts. It shows a filterable
TreeView beside the selected Flow's preview.

Test plans come from workspace-declared suites plus `suites/` directories under
the workspace roots and path. The console discovers files through
`/api/collections`. Tag, collection membership, runnable-only, selected-only and
text filters combine.

Collections use a compact select instead of wrapping chip rows. Empty tag groups
are omitted. Tree rows are dense single-line entries with small indentation.

Grouping supports dot-separated Flow id namespace, tag and collection. Every
group with children or direct Flows can collapse. Checkboxes are tri-state.
Selecting a parent selects all selectable descendants; ancestors show
indeterminate state. Toolbar actions select shown, invert shown or clear.

Reusable Flows appear in a separate `Reusable flows (not directly runnable)`
section. They have no run checkboxes. They show their callers (`Called by: ...`)
and remain previewable.

The preview shows the Flow's top-down graph, steps, details, raw document,
quick batch selection and a single-Flow Run button. Graph layout consumes
sequential `next`, `branch`, `finally` and `call_flow` edges instead of a root
fan-out.

Each graph node shows:

- A readable headline: step description, assertion message fallback, or action.
- The actual call signature with an argument summary:
  `action(key=value, ...)`.
- Its pointer/bind. The preview shows the full text in a tooltip and repeats it
  in the step list.

Named-context Flows show their contexts in preview badges and details. Graph
and step rows label each step's context.

### Run

Run mode has explicit selection, live and completed phases. A person selects
runnable Flows in the same filtered tree. The person reviews the serial queue,
approves destructive Actions when needed, and starts one batch.

While running, the live view shows:

- The current Flow and its call path through reused Flows.
- A phase strip with total Flow elapsed, current-phase elapsed and time since
  the last trace event. It shows a stalled warning when no new event arrives for
  8 seconds.
- The active step's localized description, pointer/context/action and elapsed
  time.
- A step timeline, a per-Flow progress summary and recent trace events.
- Parallel active steps and per-Flow batch state.
- A Stop control that cancels the batch.

Each Flow runs in a server-managed worker subprocess
(`python -m flowwright.console.worker`). The worker loads the workspace with the
Flowwright runtime library. It streams redacted trace events over stdout JSONL
and writes normal evidence under `artifact_root`.

The server consumes those messages to build per-item progress snapshots.
Pointers resolve against workspace Flow metadata. This includes
`/flows/<id>/steps/...` pointers emitted by `call_flow`. The snapshots are
available through `GET /api/executions` and `GET /api/executions/<id>`. Cancel
terminates the worker process tree.

`POST /api/executions` takes a JSON body with `flows` plus optional `approvals`.
It validates against the workspace inventory and allows only one active batch.
`POST /api/executions/<id>/cancel` stops the running child and cancels pending
items.

### Instances

The Instances view (`?view=instances`) shows registered and discovered hosts
across workspace providers. `GET /api/instances` merges the HostManager file
registry with a provider snapshot. The registry includes stale records and owner
metadata but never lease tokens.

The provider snapshot comes from a subprocess
(`python -m flowwright.console.instance_worker`) that loads workspace providers.
The console process itself never imports project code.

Workspace providers can implement optional hooks:

- `instances_snapshot()`
- `instances_start(*, key=None, spec=None)`
- `instances_stop(key, *, force=False)`
- `instances_sweep()`

The view exposes launch/prewarm, adopt discovered external instances,
stop/detach and sweep-idle controls. These use `POST /api/instances/start`,
`POST /api/instances/stop` and `POST /api/instances/sweep`. The requests use a
JSON body and are loopback-only. `HostBusyError` and `HostConflictError` return
409.

External instances are detach-only. Owned stops go through
`HostDriver.pre_stop`. Console provider actions must preserve these ownership
rules. `GET/POST /api/instances*` is the only instance API; `/api/hosts` was
removed. The bundled Unreal adapter implements these hooks for UE Editor hosts.
Browser/packaged-game providers can opt in with the same contract and a
`HostDriver`.

Lease owner labels include origin, PID and Flow identity. For example:
`console:pid=4321:job=<job_id>:flow=2/5:<flow_id>`. Leases are per Flow. The UI
shows the current worker PID, batch job id, queue position and Flow id. Label
construction and parsing use `format_lease_owner` and `parse_lease_owner`; never
expose lease tokens.

### History

History presents Runs, Test plan results and Cleanup in separate tabs. It has
detail and compare pages.

Cleanup calls `GET /api/history` and `POST /api/history/prune`. The prune JSON
body has `older_than_days`, `keep`, optional `kinds` and `dry_run`. Cleanup
previews matching run and suite result directories under `artifact_root`. It
deletes them only after confirmation. `flowwright prune` exposes the same logic
with `--older-than-days`, `--keep`, `--kind` and `--dry-run`.

### Actions

Actions groups the registry by Action namespace into collapsible groups. Groups
are collapsed by default. Search covers names, descriptions, arguments, effects
and providers. The view has expand/collapse all controls. Compact cards show
each Action's description. Multi-family namespaces such as `rpg` also expose
collapsible subgroups.

The top-bar Edit link opens the separate `/editor` prototype. The main console
has no embedded inline Flow editing.

## Run detail

A run detail shows a Screenshots panel grouped from manifest screenshot/image
artifacts. Each entry has pointer, step id, context and label. The panel falls
back to unindexed image files.

The detail shows per-context outcome rows when contexts are named. Rows include
provider, close, failure capture and evidence path. The trace event table has a
context column.

The detail exposes a recording when one is stored in the run directory or named
by the manifest inside the workspace. It exposes OTel spans either from an OTel
JSON artifact or derived from the trace. `/api/runs/<name>/otel` returns the
full document and structural validation problems.

Suite result directories (`/api/test-plans`, `/api/test-plans/<name>`) have
their own tables. Nested suite cell runs can be opened by their directory name.

Two runs can be compared via `/api/runs/compare?left=NAME&right=NAME` or the
run page's compare control. Comparison shows verdicts, flow/registry hashes,
trace-kind event counts, the first normalized event difference (timestamps
ignored) and artifact file-set/size changes.

## Deep links and settings

Deep links open a specific view directly:

- `?flow=ID`
- `?run=NAME`
- `?view=actions`
- `?view=instances`
- `?view=history&tab=cleanup`
- `?plan=ID`
- `?view=compare&left=NAME&right=NAME`

The topbar has a theme button and a language button. The theme button cycles
System → Light → Dark. The setting persists in `flowwright.console.theme`;
System follows the OS color scheme. The language button toggles English/中文.
The setting persists in `flowwright.console.lang` and defaults to the browser
language.

Theme colors are CSS variables on `:root`/`:root[data-theme="light"]`. React
components translate through the shared `ZH` dictionary in
`web/src/i18n/zh.ts`. A language switch rerenders the current view and history
detail.

## Mutating endpoint security

Mutating endpoints require:

- A loopback client.
- `Content-Type: application/json`.
- Bounded JSON bodies.
- Explicit destructive approvals.

Execution is unavailable without an `artifact_root`.

## Static tools

`flowwright catalog` derives coverage, reachability and danger closures from the
same workspace roots. `flowwright catalog --graph FLOW` emits sequential execution edges
(`next`, `branch`, `finally`, `call_flow`) and step pointers that match the
runner's trace (`/steps/0`, `/steps/3/then/0`,
`/steps/4/parallel/branches/0/0`). Static tools never import project code.
