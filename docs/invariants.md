# Flowwright invariants and traps

This file holds the detailed runtime and repository rules summarized in
[AGENTS.md](../AGENTS.md). Read it before changing suite planning, hosting, evidence,
modifiers, descriptions or the console.

## Test-plan model

**Suites and `axes` are the only test-plan model.** A suite selects Flows and owns
setup/teardown once around all expanded cases, setup-failure skipping, skip/xfail/
quarantine (Flow id or cell id), defaults, variables, environment and `flow_id#index`
cells. Axis values merge into inputs as suite variables < axis values < CLI inputs.
There is no matrix input or matrix command. Console test plans use `/api/test-plans`
only.

## Static tools and configuration

**Static tools never import project code.** `lint`, `catalog`, `coverage`, `graph` and
the console read `actions.json` snapshots and workspace metadata only. If a Flow fails
lint or snapshot `--check`, regenerate the snapshot from the registry rather than
editing `actions.json` by hand. Keep Action `args`/`result` schemas identical to runtime
behavior.

**Adapters declare API compatibility.** Provider descriptors and extension manifests
accept optional `api_version`/`min_api_version`; omission stays accepted for older
adapters. Loading rejects incompatible declarations with `ConfigurationError`; update
the declaration when relying on a changed public API rather than bypassing the check.

**Do not bypass configuration errors.** A missing `run.provider` is an error unless a
suite `defaults.provider` supplies it. Unknown contexts, provider-incompatible Actions,
invalid targets and required capability mismatches are lint/runtime errors; fix the
workspace/Flow or the adapter descriptor.

**API version policy is explicit.** Additive public changes keep
`flowwright.API_VERSION`; breaking changes bump it. See
[api-version-policy.md](api-version-policy.md). Adapters declare
`api_version`/`min_api_version` ranges rather than skipping compatibility checks.

## Hosting and console instances

**Providers have explicit ownership.** A provider `owned` by `HostManager` is started
and stopped by it. A discovered `external` host may be adopted (`discover` returns
`HostDiscovery(adoptable=True)`), and release/stop/sweep/replacement only call
`driver.detach`; never kill an external instance. A conflicting non-adoptable instance
raises `HostConflictError` before `start`; report the conflict instead of terminating
the occupant. Derive keys from canonical resource identity and choose project vs machine
scope deliberately. Optional provider `prepare(session, run)` / `session_report(session)`
hooks reset warm sessions and report lifecycle metadata; optional `HostDriver.pre_stop`
guards owned stops (return a reason to keep, `(reason, True)` for a permanent handoff)
and external hosts remain detach-only. Lease owner labels use `format_lease_owner`
(origin + PID + Flow id, plus `job=<id>:flow=<index>/<total>:<flow_id>` for console
batch items); parse them with `parse_lease_owner` and never expose lease tokens.
Leases are per Flow, so serial batches acquire/release separately for every item.

**Console instance management goes through a provider worker.** The long-running
`flowwright.console` process only reads the HostManager file registry and spawns
`python -m flowwright.console.instance_worker` to load workspace providers and call
optional `instances_snapshot()`, `instances_start(*, key=None, spec=None)`,
`instances_stop(key, *, force=False)` and `instances_sweep()` hooks. Console provider
actions must preserve the same ownership rules (external detach-only, owned stops via
`pre_stop`), and `GET/POST /api/instances*` is the only instance API (`/api/hosts` was
removed).

## Flow execution and evidence

**Multi-context Flows are one Flow, many sessions.** `run.contexts` opens providers in
declaration order and closes them in reverse; step `context` (or the default context)
routes calls. Failure capture runs for every opened context before `finally`, and named
context evidence lives under `artifacts/contexts/<name>/`. Legacy `run.provider` is the
implicit `default` context.

**Evidence is the source of truth for failures.** Inspect the emitted evidence directory:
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

**Polling is a first-class step, with side-effect safety.** Use `wait` for
condition-based polling (wall or provider clock, backoff, timeout) instead of retry
loops inside Actions; use `retry.when` only for transient failures. Mark read-only
Actions `idempotent=True`; never put a `mutate`/`destructive` Action under `retry` or
`wait` unless it is genuinely idempotent (`FLOW-040`).

**Reproduce before claiming a fix.** Add or reuse a failing Flow/suite case, run it
through the real CLI/workspace, capture evidence, and preserve the regression check.
Keep changes reproducible with relative workspace paths; docs and commits must not
contain host absolute paths.

**Modifiers are runner-level, not provider contracts.** `assert`, `retry`,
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

## Descriptions and metadata

**Action descriptions are linted.** Every registered Action sets
`ActionSpec.description` (snapshot `description`); `FLOW-046` reports referenced
Actions without one, including through `lint --staged`. With workspace
`localization.required_locales`, `FLOW-047`, `snapshot` and
`catalog --localization --check` require every listed locale. The console Actions
view renders and searches descriptions.

**Descriptions support i18n.** Flow/suite `title` and `description`, step/branch
`description` and `ActionSpec.description` accept a string or a locale map such as
`{"zh-CN": "...", "en": "..."}` (`flowwright/i18n.py`; console resolves against its
language toggle / `?lang=`). `FLOW-035`/`FLOW-046` require at least one non-blank
locale; `fmt`, graph, hash and lint keep the map intact. Workspace
`localization.required_locales` makes multilingual descriptions mandatory: every listed
locale must be present and non-blank, Flow/suite titles and descriptions are required,
and `lint`/`lint --staged` report `FLOW-047`. `catalog --localization --check`,
`snapshot` and Console editor saves enforce the same policy.
Console Flow graph labels use the localized step description; add the matching Chinese
entry to `web/src/i18n/zh.ts` for every new literal `t("...")` string in `web/src`
(`tests/test_i18n.py` enforces this statically). Runtime strings outside description
fields (assertion/wait messages, artifact labels, prototype editor chrome, reports/CLI
output) are not localized.

**Action metadata drives project constraints.** Declare forbidden Actions/argument
substrings or runtime-derived/paired arguments via `ActionSpec.metadata` so `lint`
enforces `FLOW-044`/`FLOW-045`; do not add project-specific text scans to Flows or
tests. Keep snapshot metadata and descriptions in sync with the registry
(`snapshot --check`). History pruning lives in `flowwright/history.py` and only removes
recognized run/suite directories directly under the resolved `artifact_root`.

## Console UI

**Console UI is the React frontend under `web/`.** Source lives in `web/src`
(React + TypeScript + Vite components); `npm run build` produces `web/dist`, which the
Python server serves at `/` (plus `/assets/*`). Node/npm are build-time tools only:
runtime needs neither Node nor a CDN, and `web/dist` is required before starting the
console or running Console tests. `/editor` still serves the separate prototype
`console_assets/editor.*`; there is no `/next` route or legacy `console_assets/app.js`.

**Console UI changes need real-browser coverage.** `tests/test_console_browser.py`
drives the shipped console through deep links (`?flow=`, `?run=`, `?view=actions`,
`?view=history&tab=cleanup`, `?view=compare&left=&right=`, `?plan=`) in
headless Chrome/Chromium/Edge and asserts the rendered DOM.
Update it when adding or changing views; pure static/API assertions alone do not catch
frontend template errors.

## Local gates

`git config core.hooksPath .githooks` gives the local commit and push gates. The
pre-commit hook rejects staged files over 5,000 estimated tokens (bytes / 4, about
20 KB); split the file by feature and commit again. Files already over the limit at
HEAD, lockfiles, generated snapshots, build artifacts and binary assets are skipped. The
pre-push hook runs `scripts/check_release.py`: frontend build, boundary/portability
gates, core and extension unit tests, wheel builds and wheel checks.

`scripts/check_portability.py` rejects test writes outside temporary/artifacts
directories; negative escape tests must return the outside path without writing it
(otherwise they depend on POSIX permissions and only fail on Linux CI). Set
`git config flowwright.python <python>` when the default interpreter lacks PyYAML.
