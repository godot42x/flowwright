# Changelog

All notable changes to Flowwright are documented here. The `flowwright` core and the
optional `flowwright-extensions` package are released together from this repository.

## [Unreleased]

### Added

- Workspace localization contract: optional `localization.required_locales` in
  `flowwright.workspace/v1` makes required locales mandatory for localized Flow/suite
  `title`/`description`, step/branch descriptions and Action snapshot descriptions.
  `lint` and `lint --staged` report `FLOW-047`; `catalog --localization [--check]`
  audits workspace Flows, suites and Actions; `snapshot` and Console editor saves
  enforce the same policy. The new `flowwright.localization` public module exposes
  `LocalizationPolicy` and report helpers. Workspaces without `localization` keep the
  previous plain-string behavior.

## [0.4.2] - 2026-12-28

### Added

- Console React migration: the browser UI is now a componentized React + TypeScript +
  Vite app under `web/` (built to `web/dist/` and served by Python at `/`), covering
  Explore (with a distinct runnable vs reusable Flow section and callers), Run
  (runnable-only selection, queue, approvals, live/completed views),
  Run detail (merged OTel/Trace tree, inline screenshot lightbox, single file grid/list
  view), Compare runs, History (Runs, Test plan results, Cleanup preview/prune),
  Test plan result detail and Actions (localized cards, namespace groups, search).
  Deep links exist for every view, including `?view=compare&left=&right=` and
  `?plan=`.
- Console service layer: `flowwright/console/` separates workspace/history
  queries, routed HTTP handlers and execution state; executions run in a managed worker
  subprocess (`python -m flowwright.console.worker`) that uses the Flowwright runtime
  library and streams structured trace/result messages for progress and cancellation.
- Console Instances view (`?view=instances`): `GET /api/instances` merges the
  file-backed HostManager registry (never lease tokens) with provider snapshots from a
  `python -m flowwright.console.instance_worker` subprocess; optional workspace-provider
  hooks `instances_snapshot`, `instances_start`, `instances_stop` and `instances_sweep`
  back launch/prewarm, adopt, stop/detach and sweep-idle actions through
  `POST /api/instances/start|stop|sweep` (409 for busy/conflict, external hosts are
  detach-only, owned stops use `HostDriver.pre_stop`). The Unreal adapter implements
  these hooks for UE Editor hosts.
- Lease owner identity: public `format_lease_owner` / `parse_lease_owner` helpers and
  execution context injection through CLI, suites, console workers and `FlowRunner`
  record origin, PID, job id and Flow id/position in `lease_owner`
  (`cli:pid=...:flow=...`, `console:pid=...:job=...:flow=2/5:...`). Leases remain per
  Flow, so a serial batch shows the active Flow's worker PID, position and Flow id while
  idle gaps have no lease holder.
- Console live execution visibility: progress snapshots now include total/phase elapsed
  time and idle time since the last event, Flow call path for reused `call_flow` Flows,
  localized step descriptions resolved from workspace Flow metadata (including nested
  `/flows/<id>/steps/...` pointers), a running step timeline, per-Flow progress rows and
  recent trace events. The live view renders these as a phase strip with a stalled
  warning, a call-path breadcrumb, the active step description, Step timeline, Flows in
  this run and Recent events panels, and adds the missing `preparing provider` phase.
- Console i18n coverage tests: `tests/test_i18n.py` checks that every literal
  `t("...")` key in `web/src/**/*.ts{,x}` has a Chinese entry in
  `web/src/i18n/zh.ts`, and the real-browser suite asserts localized Flow graph labels
  plus Actions/History/Plan detail text in both 中文 and English.
- CLI command merge: `hook-step-descriptions` moves into `flowwright lint --staged`;
  `actions`, `coverage` and `graph` move into `flowwright catalog` via `--actions`
  (with optional `--manifest`), `--coverage`, `--check` and `--graph FLOW`. The
  `inventory` alias and `--list-actions` compatibility flag are removed.
- Documentation: `README.md` is rewritten in ASD-STE100 style and paired with a Chinese
  `README.zh-CN.md`; detailed references split into 7 bilingual topics under
  `docs/reference/`; `AGENTS.md` shrinks to 101 lines with long invariants moved to
  `docs/invariants.md`.
- Repository gates: `.githooks/pre-commit` rejects new staged files over 5,000 estimated
  tokens (about 20 KB) and skips files already over the limit at HEAD, lockfiles,
  generated snapshots, build artifacts and binary assets.

### Changed

- `API_VERSION` changes from `"5"` to `"6"` because `flowwright.matrix` and
  `flowwright.cli.execute_matrix` are removed from the public API. Adapters that declare
  an exact `api_version: "5"` must update to `"6"` or use a `min_api_version` range; the
  bundled browser/cua manifests declare `api_version: "6"`.
- CLI command count drops from 17 to 12: `fmt`, `lint`, `snapshot`, `catalog`, `run`,
  `suite`, `report`, `adapter-template`, `otel-check`, `prune`, `console`, `replay`.
- Duplicated status bucketing, flake-budget accounting, run-control validation and
  artifact-root resolution are consolidated in `flowwright/_execution.py`; unused
  functions, imports and variables are removed.
- Console package renamed from `flowwright/console_server/` to `flowwright/console/`;
  the HTTP server class is `ConsoleHTTPServer` and `console.py` facade is gone (public
  imports remain `from flowwright.console import create_server, serve, ...`). Instance
  API moved from `/api/hosts` to `/api/instances` (old endpoint returns 404).
- Lease owner labels now include origin, PID and Flow identity instead of a static
  provider name.

### Removed

- Legacy single-file Console frontend assets (`flowwright/console_assets/index.html`,
  `app.js`, `app.css`) and the temporary `/next` preview route; `/` now serves the built
  React frontend and `/editor` retains its prototype assets (`editor.html`, `editor.js`,
  `editor.css`).
- Legacy matrix compatibility: `flowwright.matrix`, `flowwright/schemas/matrix.schema.json`,
  the `flowwright matrix` command, `*.matrix.json` discovery and execution, matrix
  history classification, `/api/matrices` and `/api/suite-results` endpoints, the
  `legacy_matrix` fields and matrix UI branches.
- Compatibility CLI commands and aliases: `matrix`, `hook-step-descriptions`, `actions`,
  `coverage`, `graph`, `inventory` and `--list-actions`.

### Fixed

- Console UI i18n gaps: added missing Chinese entries for collection labels,
  artifact/event counts, the top-bar `Edit` link and the fatal UI error banner.
- Console History cleanup now recognizes only run and suite result directories under
  `artifact_root`.

## [0.4.1] - 2026-12-26

### Added

- Step-level `screenshot` modifier (`name`, `label`, `role`, `when`
  `success`/`failure`/`always`, `full_page`) available on every node: the runner calls
  the optional provider hook `capture_screenshot(session, ScreenshotRequest)`
  (`supports_screenshots = True`), records the image in the manifest `artifact_index`
  with `pointer`/`step_id`/`role`/`label`, and emits a `screenshot` trace event.
  `ScreenshotRequest` is an additive public provider symbol (`API_VERSION` stays `5`).
- Action descriptions: `ActionSpec.description` round-trips into the `actions.json`
  snapshot and the console Actions view renders/searches it; lint rule `FLOW-046`
  reports referenced Actions without a non-blank description, including via
  `flowwright hook-step-descriptions`. All core contrib and extension Actions ship
  descriptions.
- History pruning: `flowwright/history.py`, `flowwright prune` (`--older-than-days`,
  `--keep` per kind, `--kind`, `--dry-run`), and console `GET /api/history` /
  `POST /api/history/prune` with a History → Cleanup tab that previews before deleting
  recognized run/suite/matrix directories directly under `artifact_root`.
- Console deep links (`?flow=`, `?run=`, `?plan=`, `?view=actions`,
  `?view=history&tab=cleanup`) and a visible in-page fatal error banner.
- Real-browser console smoke tests (`tests/test_console_browser.py`) enforcing the
  shipped UI's Explore preview, run detail screenshots, Action descriptions and
  History cleanup controls in headless Chrome/Chromium/Edge.
- Description i18n: Flow/suite `title` and `description`, step/branch `description` and
  `ActionSpec.description` accept either a string or a locale map
  (`{"zh-CN": "...", "en": "..."}`). The console resolves localized text for the active
  English/中文 language (toggle or `?lang=zh|en`), searches all locales, and the editor
  prototype edits the active locale without dropping other translations. `FLOW-035` and
  `FLOW-046` require at least one non-blank locale.

- Provider lifecycle hooks for warm hosts: optional `prepare(session, run)` runs once
  after open and before the first Flow step (reset an adopted/warm host to a known
  starting position; failure fails the run without executing steps) and
  `session_report(session)` records reused/launched, endpoint/pid, ownership,
  keep-alive/idle deadline in `provider.session` trace and context outcome. Providers
  without the hooks keep their previous behavior.
- HostManager pre-stop guard: optional `HostDriver.pre_stop(record)` can veto an owned
  host stop/release/sweep with a reason; `HostRecord` persists `keep_reason` and
  `keep_permanent` (permanent handoffs skip automatic retries), and
  `HostLease.last_release_reason` exposes why a stop-on-release kept the host. External
  hosts remain detach-only and never call the guard.

### Fixed

- `session_report` is refreshed after `provider.close()` and a changed report is
  emitted as a second `provider.session` trace event (`phase: "close"`), so providers
  that release a warm host can report the final lease release and actual idle deadline
  instead of a pre-run estimate.
- Console Explore flow preview no longer throws `.for is not iterable` when a Flow has
  no named contexts (`kv` now skips null rows and non-array entries).
- `browser.screenshot`, `cua.state`, `cua.wait` and `cua.desktop_state` now register
  their PNG files through `ActionContext.record_artifact` so screenshots appear in the
  manifest index and console; browser and cua providers implement `capture_screenshot`.
- Console History cleanup removes accumulated runs/suites/matrix results safely without
  touching unrelated directories or files outside `artifact_root`.
- `scripts/check_portability.py` now also lints tests for writes to paths outside
  temp/artifacts directories (the source of the POSIX-only screenshot escape test
  failure); `.githooks/pre-push` runs the boundary/portability gates and core
  unittest suite before push.

## [0.4.0] - 2026-12-24

### Added

- Canonical Step IR (`flowwright/ir.py`): explicit `kind` on every node, optional
  document-unique `id` anchored in trace events, failure context, evidence artifacts and
  graph rows, and runner-level modifier blocks (`assert`, `retry`, `timeout_s`,
  `continue_on_failure`, `finally`) available on any node without provider changes.
  Legacy Flows without `kind` remain readable and `fmt` writes the canonical form.
- First-class assertion and computation nodes: `expect` nodes, multi-check
  `assert.checks` / `expect.checks` with per-check messages and `soft`, and `let` nodes
  that bind evaluated expressions or literals.
- `parallel` branch objects with `id`, `steps` and `outputs` (`from`/`to`) joined into
  the parent environment after all branches succeed; legacy list branches remain valid.
- Reusable Flow contract: canonical outputs mapping (`[{from, to}]`) with legacy object
  map compatibility, field-level member-access lint against declared output schemas,
  and reusable Flow-local `finally` cleanup that runs on return or failure.
- Error-handling granularity: node-level `finally` cleanup and explicit
  `continue_on_failure` with `continued_failures` recorded in results, outcomes,
  failure bundles and recordings (timeouts are never continued).
- Event primitive `await`: optional provider event source (`supports_events`,
  `await_event`, `EventRequest`) with explicit polling `fallback` (`call`/`args`/`until`)
  for providers without events; lint reports `FLOW-043` when no fallback is configured
  and the provider does not declare `events`.
- Declarative `evidence` annotations on steps and Flows (`name`, `label`, `role`,
  `when`, `state`, `capture`, `bind`, `provider`): runner writes
  `<name>.flowwright-state.json` documents, records `<name>.flowwright-state` artifacts
  in the manifest index with `step_id`, supports optional provider `capture_evidence`
  hook (`supports_evidence`, `EvidenceRequest`), can invoke a capture Action and bind
  its result into the Flow environment while keeping runner-level state capture
  provider-independent.
- Suite orchestration: explicit `cases` parameter rows, `axis_mode: "zip"`, deterministic
  `sample: {size, seed}`, and `groups` with per-group setup/teardown, variables and
  environment; summary/entries expose group and case inputs.
- Action metadata (`ActionSpec.metadata` / snapshot `metadata`) with lint rules:
  `FLOW-044` enforces `dynamic_args`, `optional_dynamic_args` and `paired_args`;
  `FLOW-045` enforces `forbidden` Actions and `forbidden_arg_substrings`.
- Console editor prototype: `/editor` page plus `/api/editor/schema`,
  `GET/POST /api/flows/<id>/document`; forms are driven by Flow/actions schemas, saves
  are canonicalized with `fmt`, lint-gated before writing, loopback-only and limited to
  `*.flow.json` inside workspace roots.
- `docs/api-version-policy.md`: API version and configuration-surface policy; additive
  changes keep `API_VERSION` (`5`), breaking changes bump it.

### Changed

- `flowwright.API_VERSION` stays `"5"` (additive release under the new policy);
  `flowwright` and `flowwright-extensions` are released as `0.4.0`.
- `assert` accepts either the legacy single-check shape or `checks`; mixing both is
  rejected by schema, lint and the runner.
- `RunResult.continued_failures`, `FailureContext.step_id`, `ActionContext.step_id` and
  `EventRequest`/`EvidenceRequest` are additive public fields/symbols.
- `FLOW-036` no longer rejects reusable Flow `finally`; reusable cleanup is now supported.

### Verification

- `python scripts/check_release.py --dist dist`: boundary/portability self-tests, core
  tests, extension tests (2 optional live tests skipped), both `0.4.0` wheel install
  checks and the wheel-only external project gate passed.
- GhostTown adapter: `snapshot --check`, `lint flows`, 68 adapter tests and canonical
  `fmt` passed against the `0.4.0` editable source (GUI live suite still requires an
  authorized editor run).

## [0.3.0] - 2026-12-24

### Added

- Native `wait` steps: poll a read-only/idempotent Action until an expression succeeds with
  fixed or backed-off polling, deterministic jitter, wall or provider/game clock, timeout
  classification, last-sample retention for `finally`/diagnostics and
  `wait.start`/`wait.success`/`wait.timeout` trace events. `retry.when` now reads the
  current Flow environment and failed-attempt binding in addition to `error`/`attempt`.
- Action idempotency contract: `ActionSpec.idempotent` / `ActionRegistry.register(...,
  idempotent=...)` and snapshot metadata; lint reports `FLOW-040` when `retry` or `wait`
  repeats a non-idempotent `mutate`/`destructive` Action.
- Evidence indexing: `ActionContext.record_artifact(name, path, role=..., label=...)`
  validates containment, hashes the file and emits `artifact` trace events collected into
  `manifest.json`/`failure-bundle.json` as `artifact_index`; structured `capture_failure`
  artifacts are validated and merged into the same index.
- Richer `FailureContext`: `pointer`, `context`, `action`, redacted/bounded `args` and
  `last_result` identify the actual failing Action moment while preserving the old
  provider signature.
- `evidence.max_value_bytes`: oversized redacted trace detail values spill to compact
  `trace-values/<sha256>.json` files with `$artifact` references in the trace; the manifest
  records `trace_values` paths, sizes, hashes and reference counts while runtime bindings
  stay intact.
- `suite --repeat N` and `--flake-budget RATIO`: suite entries record per-attempt rows and
  `flaky` flags, totals include `flaky`, and `flake_rate` above budget exits 1. Reusable
  Flows without a `run` block can run directly as suite entries when `defaults.provider`
  supplies the provider.
- `HostManager` renews a `starting` reservation while `driver.start` blocks, preventing a
  slow host launch from losing its lease before the normal `HostLease` heartbeat begins.

### Changed

- Public adapter contract `flowwright.API_VERSION` is now `"5"`; bundled extension
  manifests declare API `"5"` with `min_api_version: "4"`. `flowwright` and
  `flowwright-extensions` are released together as `0.3.0`; `v0.2.0` wheels remain the
  API-4 baseline.
- `replay` applies the workspace `evidence.max_value_bytes` policy when constructing its
  runner.

### Verification

- Windows x64 / Python 3.12.2: `uv build` produced both `0.3.0` wheels and
  `python scripts/check_release.py --dist dist` passed: boundary/portability mutation
  self-tests, 398 core tests, 57 extension tests (2 optional live tests skipped), both
  wheel install checks and the wheel-only external project gate.

## [0.2.0] - 2026-12-23

### Added

- Adapter API compatibility declarations and wheel-only integration gate: provider
  descriptors and extension manifests accept optional `api_version`/`min_api_version`
  ranged declarations, validation rejects incompatible adapters with file/id/version
  context while undeclared adapters remain accepted; `check_api_compatibility` is exported
  and `API_VERSION` is `"4"`. `scripts/check_external_project.py` installs core and
  extension wheels into a clean temporary venv, verifies imports come from site-packages,
  generates an external project with `adapter-template` and runs lint → snapshot check →
  run → suite → report; wired into `scripts/check_release.py --dist` and CI.
- Agent onboarding and adapter starter: root `AGENTS.md` plus
  `docs/agent-quickstart.md` cover install, workspace, provider/Action registration,
  Flows and lint, snapshot, run/evidence/replay, suites and reports, multi-context Flows
  and host ownership/conflict handling. `flowwright adapter-template` now emits a
  runnable standalone workspace (`workspace.json`, `actions.json`, Flow and smoke suite
  with an input axis) alongside the existing merge fragment, conformance test and README;
  the README verification path runs lint → snapshot check → run → suite → report and
  explains owned/external host attach, detach and `HostConflictError` semantics.
- Unified test plan execution: legacy `flowwright.matrix/v1` documents and the `matrix`
  command now run through the same suite + axes engine as `suite`. Referenced suites (via
  matrix `suite` or `--suite`) apply setup/teardown, skip/xfail/quarantine, defaults,
  variables and environment uniformly; matrix `axes` fall back to suite axes, and matrix
  keeps only its compatibility summary, shard/merge, repeat and flake-budget wrapper
  (including lifecycle records in summaries/merges/reports). Console collections present
  suite and legacy matrix inputs as one test-plan concept (`legacy_matrix` flag),
  `/api/test-plans` exposes unified results while `/api/matrices` and `/api/suite-results`
  remain compatibility endpoints, and reports render legacy matrix axis values,
  modifiers and lifecycle entries. README teaches suite axes as the test-plan model with
  a matrix migration/compatibility note.
- Suite input axes: suite documents accept optional `axes` (`name`/`values`), expanding
  selected Flows into stable `flow#index` cases with `axis_values` merged into Flow
  inputs; setup/teardown, skip/xfail/quarantine (matching Flow id or cell id),
  defaults/variables/environment and setup-failure cleanup apply uniformly. Suite
  summaries carry top-level `axes` and per-cell `id`/`index`/`axis_values`; reports
  render axis values in JUnit system-out/failure text, Markdown and HTML; CLI filters
  apply before expansion and `flowwright suite` runs the expanded plan end to end.
- Named multi-context Flows: `run.contexts` declares ordered provider/target/requirement
  contexts, `run.default_context` picks the default, and `call` steps route via
  `context` while legacy `run.provider`/`run.target` remains the implicit `default`
  context. Contexts open in declaration order and close in reverse with independent
  sessions per context; failure capture runs for every opened context under
  `artifacts/contexts/<name>/` before `finally`, timeouts/cancels abort all contexts,
  lint/runtime validate context and Action/provider compatibility (`FLOW-039`), and
  trace/evidence/failure bundle/OTel/reports/suite and matrix summaries/recording+replay/
  console preview, live progress, trace and run detail carry context labels and evidence
  paths. Action recording records per-Action `context` and per-context close/capture
  outcomes; replay validates both and rejects context mismatches explicitly.
- Console dark theme and 中文/English i18n: an inline head script resolves the stored
  theme preference (`flowwright.console.theme`: System follows
  `prefers-color-scheme`, Light/Dark explicit) before CSS loads, the topbar button cycles
  System → Light → Dark, and the language button toggles English/中文
  (`flowwright.console.lang`) with browser-language default; static markup carries
  `data-i18n` attributes, dynamic views translate through an English-keyed dictionary
  with placeholder interpolation, switching language rerenders the active view/detail,
  and dates/numbers use the active locale.
- Console workbench redesign: four explicit modes (Explore, Run, History, Actions).
  Explore adds collection discovery (`/api/collections` from declared suites and sibling
  `suites/*.suite.json` / `*.matrix.json`), counts, tag/collection/runnable/selected
  filters, namespace/tag/collection TreeView grouping with tri-state selection, search,
  select-shown/invert/clear, and a selected-Flow preview with top-down graph, steps and
  raw document. Run separates selection, live and completed phases; live progress shows
  the active step pointer/action/elapsed time and queued/per-Flow states. History splits
  Runs, Matrix results and Suite results into tabs. `flowwright run --progress FILE`
  streams redacted trace events as JSONL so the console tails per-item live progress
  without importing provider modules. `catalog` graph edges now form a sequential DAG
  (`next`/`branch`/`finally`/`call_flow`) instead of root-to-every-step fan-out.
- Console usability follow-up: compact Explore tree (collection select, empty tags
  omitted, small indentation, dense single-line rows) with collapse on every group that
  has children or direct Flows; graph nodes expose description/assertion-message headline,
  action call signature with args, bind and pointer (`catalog` graph nodes carry `args`,
  `bind`, `assert_message`); Actions view groups the registry into collapsed namespace
  sections with search, expand/collapse all, nested families and compact cards.
- Hosted instances: `flowwright.hosting` adds a file-backed cross-process `HostManager`
  with `HostDriver`/`HostRecord`/`HostLease`, spec fingerprint matching, lease heartbeat,
  busy-lease waiting, stale/dead host replacement, idle sweep and explicit stop. Records
  distinguish `owned` and `external` ownership: `HostDriver.discover` reports an existing
  instance as a `HostDiscovery` (adoptable external record or `HostConflictError` before
  starting a duplicate) and external dispose paths only call `HostDriver.detach`.
  `host_registry_directory`/`HostManager.for_scope` select project (`<project>/.flowwright/hosts`)
  or machine (`<home>/.flowwright/hosts`) registries; stale starting leases are reclaimed
  with invalid records cleaned. Host symbols entered the adapter API contract (final
  0.2.0 contract is `flowwright.API_VERSION = "4"`); `process_control` adds
  `terminate_process_id` for stopping a host started by another CLI process.
- Console Run tree view: group Flows by dot-separated id namespace with tag chips
  (multi-tag intersection) and the text filter, tri-state group checkboxes that select
  selectable descendants and show indeterminate ancestors, collapsible nodes, and the
  existing serial batch execution controls.
- Console Run view: preview every Flow, select runnable Flows by hand, approve destructive
  Actions explicitly, and start one serial batch. `POST /api/executions` enqueues the
  selected Flow ids, `GET /api/executions` / `GET /api/executions/<id>` expose item
  states, timings, evidence run names and redacted errors, and
  `POST /api/executions/<id>/cancel` stops the active child and cancels pending items.
  Execution shells out to the `flowwright run` CLI child process per Flow, stays
  loopback-only with JSON content-type/bounded bodies, and requires `artifact_root`.

### Fixed

- Standalone CI installs the core runtime dependency, resolves the local Playwright extra
  path explicitly, and keeps Windows test fixtures portable (POSIX catalog paths, raw
  newlines for file writes, named-pipe markers for the fake CUA daemon, and a cross-process
  lock for concurrent JSONL invocation logs).

## [0.1.0] - 2026-12-22

### Added

- Standalone `flowwright` core package (Python 3.12/3.13, PyYAML only) with the
  `flowwright` console script and `python -m flowwright` entry points: `fmt`, `lint`,
  `hook-step-descriptions`, `actions`, `snapshot`, `catalog`, `coverage`, `graph`, `run`,
  `replay`, `matrix`, `suite`, `report`, `adapter-template`, `otel-check` and `console`.
- JSON/YAML Flow sources sharing one IR; strict schema/expression subsets; static lint,
  catalog, coverage and graph; runner-owned provider lifecycle with retries, timeouts,
  cancellation, `finally` cleanup, failure capture hooks, recording/replay, OTel, matrix
  sharding/merging, suites, reports, redaction and evidence retention policies.
- Generic `flowwright.contrib` process provider and file/process/http/time/log/image
  Actions; Adapter SDK (`flowwright.sdk`) for descriptors, conformance checks and adapter
  templates.
- Stable adapter API contract `flowwright.API_VERSION = "1"` with
  `PUBLIC_MODULES`/`PUBLIC_SYMBOLS`; `flowwright.matrix.execute_matrix` is the canonical
  Python matrix entry and `flowwright.cli.execute_matrix` remains a compatibility alias.
- Optional `flowwright-extensions` package under `extensions/` with Playwright `browser`
  and cua-driver `cua` providers/Actions, static extension manifests
  (`flowwright.extension/v1`), Action snapshots and workspace extension collection
  (`extensions.paths/include/exclude`, including installed-state discovery).
- Repository gates: `scripts/check_boundary.py`, `scripts/check_portability.py`,
  `scripts/check_wheel.py`, `extensions/scripts/check_wheel.py`, and the release preflight
  `scripts/check_release.py`; CI covers Ubuntu/Windows/macOS on Python 3.12/3.13 with a
  Playwright job.

### Verification

- `python scripts/check_release.py` passes on darwin/arm64: boundary and portability
  mutation self-tests, 315 core tests, 54 extension tests (2 optional live tests skipped),
  and both wheel install checks when built into the same `dist/` directory.
- Linux/Windows CI jobs are defined in `.github/workflows/ci.yml`; this release was
  prepared on darwin/arm64 with mocked platform branches for Linux/Windows.

[0.3.0]: https://github.com/godot42x/flowwright/releases/tag/v0.3.0
[0.2.0]: https://github.com/godot42x/flowwright/releases/tag/v0.2.0
[0.1.0]: https://github.com/godot42x/flowwright/releases/tag/v0.1.0
