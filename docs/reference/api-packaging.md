[English](api-packaging.md) | [中文](api-packaging.zh-CN.md) · [README](../../README.md)

# Adapter API and packaging reference

This reference covers the adapter API contract, repository layout, cross-platform rules, packaging, installation and verification gates.

## Adapter API contract

`flowwright.API_VERSION` (`flowwright.api.API_VERSION`) is currently `"6"`. It versions the stable Python surface for project adapters, external extension packages and embedded project runners. `flowwright.PUBLIC_MODULES` and `flowwright.PUBLIC_SYMBOLS` are the machine-readable contract. `tests/test_public_api.py` freezes them and proves every declared symbol imports. Change this surface with the API version and the contract test. Modules outside the list are implementation details.

See [API version and configuration surface policy](../api-version-policy.md). Additive public changes keep `flowwright.API_VERSION`. Breaking changes bump it.

Adapters declare compatibility in provider descriptors and extension manifests. Both fields are optional dotted integers:

- `api_version`: target upper API version.
- `min_api_version`: oldest supported API version.

| Declaration | Accepted API versions |
|---|---|
| Omit both | Keep older adapters working on any API build |
| `api_version` only | Exact `api_version` |
| `min_api_version` only | `min_api_version` and every newer version |
| Both | Inclusive `[min_api_version, api_version]` range |

Workspace loading rejects an incompatible descriptor or extension with `ConfigurationError`. The error names the file, adapter id and required/current version. `flowwright.api.check_api_compatibility(api_version, min_api_version)` exposes the same check for adapter tests. A Flowwright API version bump must accompany any public module or symbol change. The bundled browser/CUA extension manifests declare the current API.

Update adapter declarations when relying on a changed public API. Do not bypass compatibility or configuration errors. A missing `run.provider` is an error unless suite `defaults.provider` supplies it. Unknown contexts, provider-incompatible Actions, invalid targets and required capability mismatches are lint/runtime errors. Fix the workspace, Flow or adapter descriptor.

Static tools (`lint`, `catalog`, `coverage`, `graph`, console) never import project code. They read `actions.json` snapshots and workspace metadata only. Regenerate snapshots with `snapshot`; do not edit `actions.json` by hand. Keep Action `args`/`result` schemas identical to runtime behavior.

| Group | Public modules and key symbols |
|---|---|
| API compatibility | `flowwright.api.check_api_compatibility`, `flowwright.API_VERSION` |
| Execution entries | `flowwright.cli.main`, `flowwright.cli.execute_suite`, `flowwright.suite.Suite`, `SuiteCase`, `load_suite`, `resolve_suite`, `expand`, `effective_flow`, `merge_inputs`, `modifier_for`, `suite_environment` |
| Action/provider authoring | `flowwright.actions` (`ActionContext`, `ActionRegistry`, `ActionSpec`), `flowwright.provider` (`Provider`, `BaseProvider`, `CloseOutcome`, `FailureContext`), `flowwright.errors`, `flowwright.sdk` (`ProviderConformanceMixin`, `check_provider_contract`), `flowwright.trace` |
| Workspace and static tools | `flowwright.workspace` (`Workspace`, `ActionCatalog`, `load_workspace`, `load_localization_policy`, `load_provider`, `load_action_registry`, `load_action_sources`, `DEFAULT_EXTENSION_ROOT`), `flowwright.source`, `flowwright.fmt`, `flowwright.lint`, `flowwright.localization` (`LocalizationPolicy`, `localization_report`, `flow_localization_findings`), `flowwright.hooks`, `flowwright.schema`, `flowwright.coverage` |
| Hosted instances | `flowwright.hosting` (`HostManager`, `HostLease`, `HostDriver`, `HostRecord`, `HostEndpoint`, `HostDiscovery`, `HostError`, `HostBusyError`, `HostConflictError`, `host_registry_directory`, `format_lease_owner`, `parse_lease_owner`, ownership/scope constants, `HOSTS_SCHEMA`) |
| Runtime and evidence helpers | `flowwright.runner.FlowRunner`, `flowwright.fake`, `flowwright.artifacts`, `flowwright.redaction`, `flowwright.process_control` (`terminate_process_id`, process-group helpers), `flowwright.image`, `flowwright.web_driver` |

## Layout

```text
AGENTS.md         concise agent invariants, commands and traps
docs/             agent-quickstart.md task recipes and setup guidance
flowwright/
  cli.py          fmt / lint / snapshot / catalog / run / replay / suite / report /
                  adapter-template / otel-check / prune / console
  console/        HTTP routing, workspace/history queries, managed execution and
                  instance workers, registry/instance service (provider hooks stay in
                  workspace providers, never imported by the console process)
  console_assets/ editor.html, editor.js, editor.css (prototype editor only; no external assets)
  recording.py    Action-stream recorder, no-engine replayer, outcome checks
  faults.py       deterministic per-Action fault registry
  suite.py        suite/test-plan loader, axes, selection/filters, defaults/env, modifiers
  otel.py         OTLP/JSON exporter and structural validator
  source.py       Flow source discovery and strict JSON/YAML decoding
  fmt.py          canonical JSON/YAML serializer shared with lint's format check
  lint.py         schema, step shape, bindings, Action references, call graph
  localization.py workspace required-locale policy and localization reports
  hooks.py        generic staged-Flow description commit hook over git's index
  expr.py         ${...} extraction and CEL-subset root identifiers
  eval.py         CEL-subset evaluation and interpolation
  schema.py       schema loader and strict draft 2020-12 subset validator
  workspace.py    workspace + Action manifest snapshots
  actions.py      Action registry, context and runtime args/result checks
  process_control.py  cross-platform process groups, signals and tree termination
  provider.py     provider lifecycle protocol and CloseOutcome
  hosting.py      cross-process host registry, fingerprinting, leases and idle sweep
  runner.py       FlowRunner: Step AST, assert, retry, parallel, call_flow
  trace.py        in-memory trace events
  fake.py         FakeProvider and FakeActionRegistry test doubles
  catalog.py      inventory, coverage, reachability, danger closure, static graph
  evidence.py     canonical flow/registry hash and manifest/trace/outcome writer
  redaction.py    structured/text credential redaction policy for all artifacts
  artifacts.py    evidence retention/truncation policy and UTF-8 text truncation
  history.py      artifact result scanning and safe run/suite pruning
  reports.py      JUnit XML, Markdown, HTML and GitHub annotation renderers
  descriptor.py   provider descriptor loader and target/options schema validation
  sdk.py          adapter contract checks, conformance mixin and template scaffold
  ir.py           canonical Step IR: node kinds, stable ids and output mappings
  image.py        stdlib PNG reader, luminance stats and screenshot diff
  web_driver.py   stdlib Chrome DevTools driver, profiles, metrics and cleanup
  contrib/        process provider + file/process/http/time/log/image generic Actions
  schemas/        flow, actions, workspace, provider, extension, recording and suite schemas
web/              React + TypeScript + Vite Console source (build output web/dist, no runtime Node)
tests/            unittest suite and fixtures
scripts/          check_boundary.py, check_portability.py, check_wheel.py, check_release.py gates
.github/          CI workflow (Ubuntu/Windows/macOS, Python 3.12/3.13, optional Playwright job)
extensions/       separate flowwright-extensions package (Playwright browser + cua-driver bridges)
  flowwright_extensions/  browser/, cua/, manifest and Action snapshot JSON files
  tests/          extension workspace collection, browser and cua tests
  scripts/        extension wheel check
```

The core package has only one mandatory third-party dependency: PyYAML. PyYAML decodes YAML Flow sources. Playwright is an optional extra of the separate `flowwright-extensions` package. Flowwright core does not need Playwright. `schema.py` implements exactly the draft 2020-12 keywords used by the shipped schemas. The schemas remain standard JSON Schema. A full implementation can validate them when available.

## Cross-platform and stability

Core code uses `pathlib` and `sys.executable` in tests. It does not use POSIX shells.

`flowwright/process_control.py` owns child process groups and tree termination. POSIX starts a new session. It sends SIGTERM, then SIGKILL, to the process group. Windows uses `CREATE_NEW_PROCESS_GROUP` and `taskkill /PID ... /T`. It sends `/F` when needed. It has a `terminate()` fallback. `web_driver`, the contrib process provider, the external CUA extension and downstream GUI/Web providers share these helpers.

`scripts/check_portability.py` rejects raw `start_new_session`, `creationflags`, `os.killpg`, `CREATE_NEW_PROCESS_GROUP` and `taskkill` outside `process_control.py`. The check covers core and the extensions package. `scripts/check_boundary.py` limits core imports to the standard library, PyYAML and `flowwright`. Both gates ship mutation `--self-tests`.

`scripts/check_portability.py` also lints `tests/` for writes to paths that escape temporary/artifacts directories. Examples are root-absolute or parent-traversed paths. Negative escape tests must return the outside path without writing it. Otherwise they depend on OS write permissions and fail only on POSIX CI.

Verified on darwin/arm64: 371 core tests and 57 extension tests ran in roughly 11 s and 5 s. Two optional live tests were skipped without Playwright or `cua-driver`. The live read-only check-permissions/list-apps/list-windows/screen-size smoke ran against local cua-driver 0.21.0. It used a private daemon socket and left no daemon running. Non-live suites are repeat-stable across consecutive runs. The packaged CI workflow exercises Linux, Windows and macOS branches on hosted runners.

`tests/test_stability.py` guards repeated-run trace determinism, a 400-step Flow scale run and parallel session cleanup. Real-app stability stays with `flowwright suite --repeat`, replay and smoke Flow entries.

## Packaging and install

This repository contains the standalone `flowwright` core package and the separate `flowwright-extensions` package under `extensions/`. `pyproject.toml` declares the core version statically. Packaging tests check it against `flowwright/__init__.py`. Wheels include the schemas, editor prototype assets and contrib process descriptor as package data. The `flowwright` console script dispatches to `flowwright.cli:main`. `python -m flowwright` is equivalent. Supported interpreters are Python 3.12–3.13. The only runtime dependency is PyYAML. Release history is in [CHANGELOG.md](../../CHANGELOG.md) and [0.4.2 release notes](../release-notes-0.4.2.md).

The React Console frontend is a source-tree build under `web/`. `npm ci && npm run build` produces `web/dist/`. Node/npm are needed only for that build and for development. `npm run dev` proxies `/api` to `FLOWWRIGHT_CONSOLE_URL` (default `http://127.0.0.1:25331`). Build `web/dist/` before starting the console or running Console tests.

```bash
uv build --wheel --out-dir dist
uv build --wheel --out-dir dist extensions
flowwright --version
python scripts/check_wheel.py dist
python extensions/scripts/check_wheel.py dist
```

`scripts/check_wheel.py` inspects wheel contents and the entry point. It installs the wheel into a temporary virtual environment. It runs the console script and module entry point. It loads every schema and packaged resource from the installed copy. `python -m unittest discover -s tests -t .` runs the same tests with `PYTHONPATH=.` or from the package root.

`scripts/check_external_project.py dist` is the wheel-only integration gate. It installs both built wheels into a clean temporary venv without source-tree imports. It creates a fresh external project from `adapter-template`. It runs lint → snapshot check → run → suite → report. `scripts/check_release.py --dist dist` runs both wheel checks plus this gate. CI invokes it after building wheels.

Project-specific adapters and Flows live outside this package. Each project keeps its adapter guide alongside its workspace and Flow definitions.

## Verification and release gates

From the repository root (or an installed wheel):

```bash
cd web && npm ci && npm run build && cd ..
python scripts/check_release.py
# build both wheels into dist/, then include install checks:
python scripts/check_release.py --dist dist
```

`scripts/check_release.py` builds the React Console frontend first. It runs `npm ci` when `web/node_modules` is missing, then runs `npm run build`. It runs boundary/portability gates with their mutation self-tests, core and extension unit tests, builds both wheels into a temporary directory, then runs both wheel checks and the external project gate. When `--dist DIR` names an existing directory with both wheels, it checks those wheels directly.

Real-browser smoke tests also run `npm run build` in `ConsoleBrowserSmokeTests.setUpClass` when npm is available. Core tests include real headless-browser console smoke tests in `tests/test_console_browser.py`. They cover Explore/History/Actions/Cleanup deep links. They discover Chrome/Chromium/Edge locally or through `FLOWWRIGHT_BROWSER`. They skip when no browser is installed.

Individual commands remain available:

```bash
cd web && npm ci && npm run build && cd ..
python scripts/check_boundary.py --self-test
python scripts/check_boundary.py
python scripts/check_portability.py --self-test
python scripts/check_portability.py
python -m unittest discover -s tests -t .
python -m flowwright --version
python scripts/check_wheel.py dist
```

`.github/workflows/ci.yml` sets up Node 22. It runs `npm ci && npm run build` in `web/`. It runs boundary and portability gates, including their self-tests. It runs core and extension unit tests and both wheel install checks on Ubuntu, Windows and macOS for Python 3.12 and 3.13. It also runs the optional Playwright job. It builds core and extension wheels into the same `dist` directory. Then the extension wheel check runs against the real installed core wheel and default extension discovery.

Project-specific verification belongs to the adapter README of the project adapter in that project's repository.

Local pre-push hook: enable `.githooks/pre-push` once per clone with `git config core.hooksPath .githooks`. Optionally, set a PyYAML-capable interpreter with `git config flowwright.python <python>`. The hook runs `scripts/check_release.py`, which mirrors the GitHub Actions test job: frontend build, static gates, core and extension tests, wheel builds and wheel checks. The pre-commit hook rejects staged files over 5,000 estimated tokens (bytes / 4, about 20 KB). Split the file by feature and commit again. Files already over the limit at HEAD, lockfiles, generated snapshots, build artifacts and binary assets are skipped.

## Related documents

- [Invariants and traps](../invariants.md)
- [API version and configuration surface policy](../api-version-policy.md)
- [Agent guide](../../AGENTS.md)
- [Extension packages](../../extensions/README.md)
- [Changelog](../../CHANGELOG.md)
- [0.4.1 release notes](../release-notes-0.4.1.md)
