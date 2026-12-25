# Flowwright Agent Guide

Flowwright is a Python 3.12/3.13 E2E runner and static validator. A Flow is the only case
unit; providers and Actions are project code loaded through workspace manifests, while
static tools and the console never import project code. A suite/test plan selects runnable
Flows, optionally expands input axes, and owns defaults, lifecycle, modifiers and reports.

## Shortest path

1. Install Flowwright (`python -m pip install flowwright`, or the wheel/editable source
   checkout). Project entry points are `flowwright ...` and `python -m flowwright ...`.
2. Start a workspace with `flowwright adapter-template adapter --id my-adapter`, or create
   a `flowwright.workspace.json` listing `roots`, `providers`, `actions`, `suites` and
   `artifact_root`.
3. Register capabilities in an `ActionRegistry` (`args`/`result` schemas, effects,
   danger, providers), then write `actions.json` with
   `flowwright snapshot --workspace flowwright.workspace.json --out actions.json`.
4. Write Flows and run `flowwright lint <flows> --workspace flowwright.workspace.json`,
   then `flowwright run <flow> --workspace ... --artifacts artifacts`.
5. Put Flows in a `flowwright.suite/v1` document with `axes` when needed, run
   `flowwright suite plan.suite.json --workspace ... --artifacts artifacts --report-dir reports`,
   and render CI output with `flowwright report ...` or `--annotations github`.
6. When a provider drives a long-lived single-instance resource, coordinate ownership
   through `flowwright.hosting` (`HostManager`/`HostDriver`; see below).

## Key commands

```sh
flowwright adapter-template adapter --id my-adapter
flowwright snapshot --workspace flowwright.workspace.json --out actions.json
flowwright snapshot --workspace flowwright.workspace.json --out actions.json --check
flowwright lint flows --workspace flowwright.workspace.json
flowwright catalog --workspace flowwright.workspace.json
flowwright run flows/smoke.flow.json --workspace flowwright.workspace.json --artifacts artifacts
flowwright suite suites/smoke.suite.json --workspace flowwright.workspace.json \
  --artifacts artifacts --report-dir artifacts/reports
flowwright report artifacts/suite-*/summary.json --report-dir artifacts/report-check
flowwright replay artifacts/run-*/recording.json --workspace flowwright.workspace.json --artifacts artifacts-replay
flowwright prune --workspace flowwright.workspace.json --keep 10 --dry-run
flowwright console --workspace flowwright.workspace.json --port 8765
```

Commands print JSON (or requested reports) to stdout; exit codes are `0` pass, `1`
assertion/finding, `2` usage/configuration/IO/infrastructure failure. Evidence lives under
the run/suite directory (`outcome.json`, `manifest.json`, `trace.jsonl`, captures/logs,
named-context files under `contexts/<name>/`).

## Invariants and traps

- **Suites + `axes` are the only test-plan model.** A suite selects Flows and owns
  setup/teardown once around all expanded cases, setup-failure skipping, skip/xfail/
  quarantine (Flow id or cell id), defaults, variables, environment and `flow_id#index`
  cells. Axis values merge into inputs as suite variables < axis values < CLI inputs.
  Legacy `*.matrix.json` documents and `flowwright matrix` remain accepted as a
  compatibility wrapper over the same suite plan engine; matrix keeps only
  shard/merge/repeat/flake-budget and its v1 summary. Do not add matrix-only lifecycle
  behavior; migrate new plans to suites.
- **Static tools never import project code.** `lint`, `catalog`, `coverage`, `graph` and
  the console read `actions.json` snapshots and workspace metadata only. If a Flow fails
  lint or snapshot `--check`, regenerate the snapshot from the registry rather than
  editing `actions.json` by hand. Keep Action `args`/`result` schemas identical to runtime
  behavior.
- **Adapters declare API compatibility.** Provider descriptors and extension manifests
  accept optional `api_version`/`min_api_version`; omission stays accepted for older
  adapters. Loading rejects incompatible declarations with `ConfigurationError`; update
  the declaration when relying on a changed public API rather than bypassing the check.
- **Don't bypass configuration errors.** A missing `run.provider` is an error unless a suite
  `defaults.provider` supplies it. Unknown contexts, provider-incompatible Actions,
  invalid targets and required capability mismatches are lint/runtime errors; fix the
  workspace/Flow or the adapter descriptor.
- **Providers have explicit ownership.** A provider `owned` by `HostManager` is started
  and stopped by it. A discovered `external` host may be adopted (`discover` returns
  `HostDiscovery(adoptable=True)`), and release/stop/sweep/replacement only call
  `driver.detach`; never kill an external instance. A conflicting non-adoptable instance
  raises `HostConflictError` before `start`; report the conflict instead of terminating
  the occupant. Derive keys from canonical resource identity and choose project vs machine
  scope deliberately. Optional provider `prepare(session, run)` / `session_report(session)`
  hooks reset warm sessions and report lifecycle metadata; optional `HostDriver.pre_stop`
  guards owned stops (return a reason to keep, `(reason, True)` for a permanent handoff)
  and external hosts remain detach-only.
- **Multi-context Flows are one Flow, many sessions.** `run.contexts` opens providers in
  declaration order and closes them in reverse; step `context` (or the default context)
  routes calls. Failure capture runs for every opened context before `finally`, and named
  context evidence lives under `artifacts/contexts/<name>/`. Legacy `run.provider` is the
  implicit `default` context.
- **Evidence is the source of truth for failures.** Inspect the emitted evidence directory:
  `outcome.json`/`manifest.json` for verdict and cleanup/close errors, `trace.jsonl` for
  step/assert/timeout/failure-capture events, and provider artifacts for screenshots/logs.
  Actions must register files with `ActionContext.record_artifact(...)` instead of only
  writing them to the artifact directory; the manifest `artifact_index` is what reports,
  CI and the console use. `FailureContext.pointer/context/action/args/last_result` identify
  the failed step, so `capture_failure` should capture that moment rather than only a
  later snapshot. Keep `evidence.max_value_bytes` configured for live runs with large
  state snapshots so trace lines stay bounded and spill files are indexed.
  `run --record FILE` plus `replay FILE` reproduces an Action stream without the original
  engine, and `run --otel FILE`/`otel-check` validates trace export.
- **Polling is a first-class step, with side-effect safety.** Use `wait` for
  condition-based polling (wall or provider clock, backoff, timeout) instead of retry
  loops inside Actions; use `retry.when` only for transient failures. Mark read-only
  Actions `idempotent=True`; never put a `mutate`/`destructive` Action under `retry` or
  `wait` unless it is genuinely idempotent (`FLOW-040`).
- **Reproduce before claiming a fix.** Add or reuse a failing Flow/suite case, run it
  through the real CLI/workspace, capture evidence, and preserve the regression check.
  Keep changes reproducible with relative workspace paths; docs and commits must not
  contain host absolute paths.
- **Legacy matrix input is still runnable.** In console/API, suite and legacy matrix test
  plans are unified (`legacy_matrix: true` on old matrix entries); `/api/matrices` and
  `/api/suite-results` remain compatibility endpoints behind `/api/test-plans`.

- **Modifiers are runner-level, not provider contracts.** `assert`, `retry`,
  `timeout_s`, `continue_on_failure`, `finally`, `evidence`, `screenshot` and `wait`
  semantics are implemented by the runner over any Action/provider; do not require
  downstream environments to implement them. Optional provider hooks (`await_event`
  with `supports_events`, `capture_evidence` with `supports_evidence`,
  `capture_screenshot` with `supports_screenshots`) must always have a Flow-level or
  runner-level fallback (for example `await.fallback` polling, runner-recorded
  evidence state, or omitting the `screenshot` modifier). New node kinds/fields use
  explicit `kind`/`id` (`flowwright/ir.py`); legacy Flows without `kind` must stay
  readable and `fmt` writes canonical form. Step screenshots are recorded through the
  artifact index with `pointer`/`step_id`; Action-level screenshots must call
  `ActionContext.record_artifact`.
- **Action descriptions are linted.** Every registered Action sets
  `ActionSpec.description` (snapshot `description`); `FLOW-046` reports referenced
  Actions without one, including through `hook-step-descriptions`. The console Actions
  view renders and searches descriptions.
- **Descriptions support i18n.** Flow/suite `title` and `description`, step/branch
  `description` and `ActionSpec.description` accept a string or a locale map such as
  `{"zh-CN": "...", "en": "..."}` (`flowwright/i18n.py`; console resolves against its
  language toggle / `?lang=`). `FLOW-035`/`FLOW-046` require at least one non-blank
  locale; `fmt`, graph, hash and lint keep the map intact.
- **Console UI changes need real-browser coverage.** `tests/test_console_browser.py`
  drives the shipped console through deep links (`?flow=`, `?run=`, `?view=actions`,
  `?view=history&tab=cleanup`) in headless Chrome/Chromium/Edge and asserts the rendered
  DOM. Update it when adding or changing views; pure static/API assertions alone do not
  catch frontend template errors.
- **Action metadata drives project constraints.** Declare forbidden Actions/argument
  substrings or runtime-derived/paired arguments via `ActionSpec.metadata` so `lint`
  enforces `FLOW-044`/`FLOW-045`; do not add project-specific text scans to Flows or
  tests. Keep snapshot metadata and descriptions in sync with the registry
  (`snapshot --check`). History pruning lives in `flowwright/history.py` and only removes
  recognized run/suite/matrix directories directly under the resolved `artifact_root`.
- **API version policy is explicit.** Additive public changes keep
  `flowwright.API_VERSION`; breaking changes bump it. See
  [docs/api-version-policy.md](docs/api-version-policy.md). Adapters declare
  `api_version`/`min_api_version` ranges rather than skipping compatibility checks.

## Deeper docs

- [Agent quickstart and task recipes](docs/agent-quickstart.md) — step-by-step flows for
  workspace, provider/Action, suite, failure evidence, multi-context and host conflicts.
- [README](README.md) — complete CLI, schema, runtime, hosted-instance, suite, reports,
  console and API-contract reference.
- [API version and configuration-surface policy](docs/api-version-policy.md) — when
  `API_VERSION` changes and why the workspace keeps separate config documents.
- [Extension packages](extensions/README.md) — optional browser/CUA adapters and extension
  manifest rules.
- [Changelog](CHANGELOG.md) and [0.4.1 release notes](docs/release-notes-0.4.1.md) —
  release history, version notes and known limits.
- [GhostTown handoff checklist](docs/ghosttown-handoff.md) — integration steps for the
  first downstream project.
- Source entry points: `flowwright/sdk.py` (adapter starter/conformance),
  `flowwright/ir.py` (Step IR helpers), `flowwright/history.py` (artifact history
  prune), `flowwright/hosting.py` (host ownership),
  `flowwright/suite.py` (test plans), `flowwright/matrix.py` (legacy compatibility),
  `flowwright/workspace.py` (manifests).

Local pre-push gate: `git config core.hooksPath .githooks` runs boundary/portability
gates and core unit tests. `scripts/check_portability.py` rejects test writes outside
temporary/artifacts directories; negative escape tests must return the outside path
without writing it (otherwise they depend on POSIX permissions and only fail on Linux CI).
Set `git config flowwright.python <python>` when the default interpreter lacks PyYAML.
