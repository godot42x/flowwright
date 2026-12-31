# Flowwright

[English](README.md) | [中文](README.zh-CN.md)

Flowwright is an E2E runner and a static validator. A Flow is the only case unit. A Flow
is a JSON or YAML document with steps and an optional `run` block. JSON and YAML decode
to the same Flow document.

The Flowwright core does not import project code. Project capabilities are Actions and
Providers. A workspace manifest declares them. A snapshot (`actions.json`) describes the
Actions for static tools. The static tools and the Console read the snapshot and the
workspace metadata only. A Suite owns test plans, input axes, lifecycle, defaults,
modifiers and reports.

Current release: 0.4.2, API version 6.
See [release notes](docs/release-notes-0.4.2.md) and [CHANGELOG.md](CHANGELOG.md).

## Start here

- Agent guide: [AGENTS.md](AGENTS.md). Read it first.
- Task recipes: [docs/agent-quickstart.md](docs/agent-quickstart.md).
- Detailed rules and traps: [docs/invariants.md](docs/invariants.md).
- Full reference: [docs/reference](docs/reference/workspace.md).

## Install

Flowwright requires Python 3.12 or 3.13 and PyYAML. Flowwright is a private repository.
Do not install the `flowwright` package name from PyPI.

Clone the repository, then install the checkout:

```sh
python -m pip install .
```

To install a wheel, build it first, then install the built file:

```sh
python -m pip wheel . --no-deps -w dist
python -m pip install dist/flowwright-*.whl
```

Node and npm are build-time tools only. Build the React Console before you start the
Console or run Console tests:

```sh
cd web && npm ci && npm run build
```

The two entry points are equivalent:

```sh
flowwright --help
python -m flowwright --help
```

## Quick start

1. Create a starter adapter or a workspace.

   ```sh
   flowwright adapter-template adapter --id my-adapter
   ```

   Or write `flowwright.workspace.json`. The workspace lists `roots`, `providers`,
   `actions`, `suites` and `artifact_root`.

2. Register Actions in an `ActionRegistry`. Set `args`, `result`, `effects`, `danger`,
   `providers` and `description` for each Action. Then write the snapshot:

   ```sh
   flowwright snapshot --workspace flowwright.workspace.json --out actions.json
   ```

3. Write Flows and validate them:

   ```sh
   flowwright lint flows --workspace flowwright.workspace.json
   ```

4. Run one Flow:

   ```sh
   flowwright run flows/smoke.flow.json --workspace flowwright.workspace.json \
     --artifacts artifacts
   ```

5. Run a Suite with input axes and reports:

   ```sh
   flowwright suite suites/smoke.suite.json --workspace flowwright.workspace.json \
     --artifacts artifacts --report-dir artifacts/reports
   ```

6. Start the Console:

   ```sh
   flowwright console --workspace flowwright.workspace.json --port 8765
   ```

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Pass. No finding. |
| `1` | Assertion failure or lint finding. |
| `2` | Usage, configuration, IO or infrastructure failure. |

Commands print JSON to stdout. Reports are written to the requested report directory.

## Core concepts

| Concept | Description |
| --- | --- |
| Flow | One case unit. A `*.flow.json`, `*.flow.yaml` or `*.flow.yml` file with steps and an optional `run` block. A Flow without `run` is reusable with `call_flow`. |
| Workspace | The `flowwright.workspace.json` document. It sets Flow roots, providers, Action sources, suites, artifact root and policies. Relative paths resolve from the workspace file directory. |
| Action | A callable project capability. It has an `args` schema, a `result` schema, an `effects` value, a `danger` level and a `description`. |
| Provider | The project adapter for a session or a long-lived resource. It declares capabilities and optional lifecycle hooks. |
| Snapshot | The committed `actions.json` file. Generate it with `flowwright snapshot`. Do not edit it by hand. |
| Suite | The `flowwright.suite/v1` test plan. It selects Flows, expands axes and owns defaults, variables, environment, setup, teardown and modifiers. |
| Evidence | Files under the run or suite directory: `outcome.json`, `manifest.json`, `trace.jsonl`, captures, logs and `contexts/<name>/` directories. |

## Command index

| Command | Purpose | Reference |
| --- | --- | --- |
| `flowwright fmt` | Write or check canonical Flow format. | [Workspace and formats](docs/reference/workspace.md) |
| `flowwright lint` | Run static Flow checks with the workspace snapshot. Add `--staged` for the commit-hook check of staged Flow descriptions. | [Workspace and formats](docs/reference/workspace.md) |
| `flowwright snapshot` | Generate or check the Action snapshot. | [Workspace and formats](docs/reference/workspace.md) |
| `flowwright catalog` | Print the workspace inventory. Use `--actions`, `--coverage`, `--localization`, `--check` or `--graph FLOW` to select one view. | [Workspace and formats](docs/reference/workspace.md) |
| `flowwright run` | Run one Flow and write evidence. | [Flows and runtime](docs/reference/flows-runtime.md) |
| `flowwright replay` | Replay a recording without the original engine. | [Suites and reports](docs/reference/suites-reports.md) |
| `flowwright suite` | Run a suite plan, axes and reports. | [Suites and reports](docs/reference/suites-reports.md) |
| `flowwright report` | Render JUnit, Markdown, HTML or CI annotations. | [Suites and reports](docs/reference/suites-reports.md) |
| `flowwright adapter-template` | Generate a runnable adapter starter. | [API and packaging](docs/reference/api-packaging.md) |
| `flowwright otel-check` | Validate an OTLP/JSON trace export. | [Suites and reports](docs/reference/suites-reports.md) |
| `flowwright prune` | Remove old artifacts under `artifact_root`. | [Workspace and formats](docs/reference/workspace.md) |
| `flowwright console` | Serve the React Console and its API. | [Console](docs/reference/console.md) |

## Documentation map

| Topic | English | Chinese |
| --- | --- | --- |
| Workspace, policies, formats | [workspace.md](docs/reference/workspace.md) | [workspace.zh-CN.md](docs/reference/workspace.zh-CN.md) |
| Contrib Actions and extensions | [extensions.md](docs/reference/extensions.md) | [extensions.zh-CN.md](docs/reference/extensions.zh-CN.md) |
| Flow IR, runtime, expressions | [flows-runtime.md](docs/reference/flows-runtime.md) | [flows-runtime.zh-CN.md](docs/reference/flows-runtime.zh-CN.md) |
| Hosted instances and ownership | [hosting.md](docs/reference/hosting.md) | [hosting.zh-CN.md](docs/reference/hosting.zh-CN.md) |
| Suites, reports, replay, OTel | [suites-reports.md](docs/reference/suites-reports.md) | [suites-reports.zh-CN.md](docs/reference/suites-reports.zh-CN.md) |
| Console and API endpoints | [console.md](docs/reference/console.md) | [console.zh-CN.md](docs/reference/console.zh-CN.md) |
| Adapter API, layout, packaging | [api-packaging.md](docs/reference/api-packaging.md) | [api-packaging.zh-CN.md](docs/reference/api-packaging.zh-CN.md) |
| Extension packages | [extensions/README.md](extensions/README.md) | - |
| API version policy | [docs/api-version-policy.md](docs/api-version-policy.md) | - |
| i18n coverage | [docs/i18n-coverage.md](docs/i18n-coverage.md) | - |
| GhostTown handoff | [docs/ghosttown-handoff.md](docs/ghosttown-handoff.md) | - |
| Changelog | [CHANGELOG.md](CHANGELOG.md) | - |

## Development gates

From a source checkout, enable the local hooks:

```sh
git config core.hooksPath .githooks
```

The pre-commit hook rejects a staged file over 5,000 estimated tokens (bytes / 4, about
20 KB). Split the file by feature and commit again. Lockfiles, generated snapshots,
build artifacts and binary assets are skipped.

The pre-push hook runs the same checks as the GitHub Actions test job: frontend build,
boundary/portability gates, core and extension unit tests, wheel builds and wheel
checks. Run the full checks directly:

```sh
python -m unittest discover -s tests -t .
PYTHONPATH=.:extensions python -m unittest discover -s extensions/tests -t . -q
python scripts/check_release.py
```

Set the project interpreter when the default Python lacks PyYAML:

```sh
git config flowwright.python path/to/python
```
