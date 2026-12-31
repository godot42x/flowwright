# Flowwright Agent Guide

Flowwright is a Python 3.12/3.13 E2E runner and static validator. A Flow is the only
case unit: a JSON or YAML document with steps and an optional `run` block. Providers
and Actions are project code loaded through workspace manifests. Static tools and the
console never import project code. Suites own test plans, axes, lifecycle, modifiers
and reports.

## Shortest path

1. From a checkout, install Flowwright with `python -m pip install .` (or install a
   locally built wheel). Do not use the PyPI package name. Entry points are
   `flowwright ...` and `python -m flowwright ...`.
2. Start a workspace with `flowwright adapter-template adapter --id my-adapter`, or
   write `flowwright.workspace.json`.
3. Register Actions in an `ActionRegistry`, then run
   `flowwright snapshot --workspace flowwright.workspace.json --out actions.json`.
4. Write Flows, run `flowwright lint <flows> --workspace ...`, then
   `flowwright run <flow> --workspace ... --artifacts artifacts`.
5. For input axes and lifecycle, use a `flowwright.suite/v1` document:
   `flowwright suite plan.suite.json --workspace ... --artifacts artifacts --report-dir reports`.

## Key commands

```sh
flowwright lint flows --workspace flowwright.workspace.json
flowwright snapshot --workspace flowwright.workspace.json --out actions.json --check
flowwright run flows/smoke.flow.json --workspace flowwright.workspace.json --artifacts artifacts
flowwright suite suites/smoke.suite.json --workspace flowwright.workspace.json --artifacts artifacts --report-dir artifacts/reports
flowwright replay artifacts/run-*/recording.json --workspace flowwright.workspace.json --artifacts artifacts-replay
flowwright prune --workspace flowwright.workspace.json --keep 10 --dry-run
(cd web && npm ci && npm run build)   # required before console / UI tests
flowwright console --workspace flowwright.workspace.json --port 8765
```

Commands print JSON to stdout. Exit codes: `0` pass, `1` assertion/finding, `2`
usage/configuration/IO/infrastructure failure. Evidence lives under the run/suite
directory (`outcome.json`, `manifest.json`, `trace.jsonl`, captures, logs, and named
contexts under `contexts/<name>/`).

## Invariants (details in [docs/invariants.md](docs/invariants.md))

- **Suites + `axes`** are the only test-plan model. There is no matrix input or
  matrix command.
- **Static tools never import project code.** Read `actions.json` snapshots; regenerate
  with `snapshot` instead of editing them by hand.
- **Do not bypass configuration errors.** Missing `run.provider` (unless suite
  `defaults.provider`), unknown contexts, incompatible Actions and invalid targets are
  errors.
- **Providers have explicit ownership.** Owned hosts start/stop through `HostManager`;
  external hosts are adopt-only and detach-only. Never kill an external instance.
  Conflicts raise `HostConflictError`. Lease labels use `format_lease_owner` /
  `parse_lease_owner`; never expose lease tokens.
- **Console instances go through the provider worker** (`instances_*` hooks).
  `/api/instances*` is the only instance API.
- **Multi-context Flows** route steps by `context`, open in declaration order, and
  close in reverse. Named context evidence lives under `contexts/<name>/`.
- **Evidence is the source of truth.** Inspect `outcome.json`, `manifest.json`,
  `trace.jsonl` and the artifact index. Actions register files with
  `record_artifact(...)`.
- **Polling is a step.** Use `wait` (or `retry.when` only for transient failures).
  Never put a `mutate`/`destructive` Action under `retry`/`wait` unless idempotent
  (`FLOW-040`).
- **Action descriptions are linted** (`FLOW-046`), support locale maps (`FLOW-035`), and
  workspace `localization.required_locales` enforces required locales (`FLOW-047`,
  `catalog --localization --check`, `snapshot`); new UI strings need entries in
  `web/src/i18n/zh.ts`.
- **Action metadata drives constraints** (`FLOW-044`/`FLOW-045`); keep snapshots in
  sync with the registry.
- **Console UI changes need real-browser coverage** in `tests/test_console_browser.py`.
- **API version policy:** additive changes keep `API_VERSION`; breaking changes bump
  it. See [docs/api-version-policy.md](docs/api-version-policy.md).
- **Reproduce before claiming a fix.** Use a failing Flow/suite through the real CLI,
  capture evidence, and keep relative workspace paths; no host absolute paths in docs
  or commits.

## Local gates

`git config core.hooksPath .githooks` enables the local hooks.

- If the pre-commit hook rejects a file as too large, follow the error and split the
  file by feature before committing. It rejects files over 5,000 tokens (~20 KB).
- Before writing a new function or rule, search the project for an existing one.
- The pre-push hook runs `scripts/check_release.py`: frontend build, boundary/portability gates, core and extension unit tests, wheel builds and wheel checks.
- Set `git config flowwright.python <python>` when the default interpreter lacks PyYAML.

## Deeper docs

- [Invariants and traps](docs/invariants.md) — full rules for suites, hosting,
  evidence, modifiers, descriptions and the console.
- [Agent quickstart](docs/agent-quickstart.md) — task recipes for workspace,
  provider/Action, suite, failure evidence, multi-context and host conflicts.
- [README](README.md) — command, schema, runtime, suite, report, console and API
  reference ([中文](README.zh-CN.md)).
- [API version policy](docs/api-version-policy.md) — when `API_VERSION` changes.
- [Extension packages](extensions/README.md) — optional browser/CUA adapters.
- [Changelog](CHANGELOG.md) and [0.4.2 release notes](docs/release-notes-0.4.2.md).
- [i18n coverage](docs/i18n-coverage.md) and
  [GhostTown handoff](docs/ghosttown-handoff.md).
- Source entry points: `flowwright/sdk.py` (adapter starter/conformance),
  `flowwright/ir.py` (Step IR), `flowwright/history.py` (artifact prune),
  `flowwright/hosting.py` (host ownership), `flowwright/suite.py` (test plans),
  `flowwright/workspace.py` (manifests).
