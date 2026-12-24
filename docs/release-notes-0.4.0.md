# Flowwright 0.4.0

0.4.0 makes the Flow orchestration layer closer to a task/event modeling surface while
keeping existing 0.3.0 Flows and adapters loadable. `API_VERSION` remains `"5"`: this is
an additive release under the policy in [api-version-policy.md](api-version-policy.md).

## Highlights

- **Canonical Step IR** (`flowwright/ir.py`): explicit `kind`, stable `id` anchors in
  traces/failures/evidence/graph, and runner-level modifier blocks (`assert`, `retry`,
  `timeout_s`, `continue_on_failure`, `finally`) on any node. Provider contracts did not
  grow: retry/wait/assert/evidence remain runner semantics.
- **First-class checks and values**: `expect` nodes, `assert.checks`/`expect.checks`
  lists with per-check messages/soft flags, and `let` nodes for computed bindings.
- **Composable Flows and parallel join**: `parallel` branch objects can publish
  `outputs` (`from`/`to`) into the parent environment after all branches succeed;
  `call_flow` accepts canonical `outputs: [{from, to}]` plus the legacy object map;
  reusable Flows may declare local `finally`; lint checks member access against declared
  output schemas (`FLOW-034`).
- **Error handling**: node-level `finally` and `continue_on_failure` (recorded as
  `continued_failures`, never applied to timeouts).
- **Event waiting**: `await` nodes with optional provider events (`supports_events`,
  `await_event`, `EventRequest`) and a polling `fallback` (`call`/`args`/`until`) for
  environments without events; `FLOW-043` flags event-only awaits against providers that
  do not declare `events`.
- **Declarative evidence**: step/Flow `evidence` annotations write
  `<name>.flowwright-state.json` documents and register `<name>.flowwright-state`
  artifacts with `step_id`, with optional `capture` Action calls, `bind` of the capture
  result into the Flow environment, and provider `capture_evidence`
  (`supports_evidence`, `EvidenceRequest`) hooks.
- **Suite orchestration**: explicit `cases`, `axis_mode: "zip"`, deterministic `sample`,
  and `groups` with setup/teardown/variables/environment.
- **Action metadata**: `metadata` on `ActionSpec` and snapshots; lint `FLOW-044`
  (dynamic/paired argument constraints) and `FLOW-045` (forbidden actions/arg substrings).
- **Console editor prototype**: `/editor` with schema-driven node/argument forms,
  canonical lint-gated save (`GET/POST /api/flows/<id>/document`), and `/api/editor/schema`;
  loopback-only, workspace-root-contained, `*.flow.json` only. Nested branch bodies are
  still edited as JSON in this prototype.

## Verification

`python scripts/check_release.py --dist dist` builds/checks both `0.4.0` wheels, runs the
full core and extension suites, boundary/portability gates and the wheel-only external
project smoke. GhostTown adapter verification is recorded in its
`Tools/flowwright/docs/` report and `.scratch` tickets.
