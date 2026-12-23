# Flowwright 0.2.0 release notes

Released 2026-12-23. Packages: `flowwright 0.2.0` and `flowwright-extensions 0.2.0`.
Adapter API contract: `flowwright.API_VERSION = "4"`. Python 3.12–3.13; runtime
dependency PyYAML.

## Highlights

- **Named multi-context Flows**: `run.contexts` declares ordered provider/target/
  requirements contexts, `run.default_context` selects the default, and `call` steps
  route with `context`. Legacy `run.provider`/`run.target` remains the implicit `default`
  context. Contexts open in declaration order and close in reverse with independent
  sessions; failure capture runs for every opened context under
  `artifacts/contexts/<name>/` before `finally`; trace, evidence, recording/replay, OTel,
  reports, console and suites carry context labels.
- **Unified suite test plans**: suites accept optional input `axes`, expanding selected
  Flows into stable `flow#index` cases with `axis_values`; setup/teardown run once around
  all cases, setup failure skips remaining cases while teardown still runs, and
  skip/xfail/quarantine match Flow ids or cell ids. Defaults, variables and environment
  apply consistently. `flowwright matrix` is now a compatibility wrapper over the same
  engine: legacy `flowwright.matrix/v1` documents still run and keep shard/merge/repeat/
  flake-budget plus the v1 summary shape, but no longer have a separate lifecycle.
- **Host ownership and single-instance conflicts**: `HostRecord.ownership` distinguishes
  `owned` and `external`; `HostDriver.discover` can adopt an external host
  (`HostDiscovery(adoptable=True)`) or reject an unshareable occupant with
  `HostConflictError` before starting a duplicate. External release/stop/sweep only call
  `HostDriver.detach`; owned hosts use `stop`. `host_registry_directory` and
  `HostManager.for_scope` provide project- or machine-scoped registries for concurrent
  CLI/Flow processes.
- **Agent onboarding and adapter starter**: `AGENTS.md` plus `docs/agent-quickstart.md`
  cover quickstart, workspace, provider/Action, Flow/lint, snapshot, run/evidence/replay,
  suites/reports, multi-context and host-conflict recipes. `flowwright adapter-template`
  now emits a runnable workspace, committed `actions.json`, canonical example Flow,
  input-axis smoke suite, README (with host ownership conventions) and conformance test.
- **Adapter API compatibility and wheel-only gate**: provider descriptors and extension
  manifests accept optional `api_version`/`min_api_version` dotted-integer declarations;
  omission remains compatible, while incompatible ranges raise readable
  `ConfigurationError` at workspace load. `check_api_compatibility` is public.
  `scripts/check_external_project.py dist` installs both wheels in a clean temporary venv
  and runs the starter path lint → snapshot check → run → suite → report.
- **Console**: dark/light/system theme, English/中文 i18n, compact Explore tree and
  Actions groups, unified Test plan results, live batch progress, context labels and
  legacy matrix compatibility views.

## API and upgrade notes

- `flowwright.API_VERSION` changed from `"3"` to `"4"`; `flowwright.PUBLIC_MODULES` /
  `PUBLIC_SYMBOLS` now include `check_api_compatibility` and the 0.2 additions
  (`SuiteCase`, hosting symbols, etc.).
- External adapters without an API declaration continue to load. Add `api_version: "4"`
  (and optionally `min_api_version` for an inclusive supported range) to provider
  descriptors and extension manifests; incompatible declarations fail at workspace load
  with file/adapter/version context. The bundled browser and cua manifests declare `"4"`.
- `flowwright matrix` input and summary remain accepted for compatibility; new plans
  should use `flowwright.suite/v1` with `axes`. Console `/api/matrices` and
  `/api/suite-results` remain compatibility endpoints behind `/api/test-plans`.
- Host registry records from older versions without `ownership` load as `owned`.

## Artifacts

Build the paired wheels (both are needed for the extension integration gate):

```sh
uv build --wheel --out-dir dist .
uv build --wheel --out-dir dist extensions
```

Expected files: `dist/flowwright-0.2.0-py3-none-any.whl` and
`dist/flowwright_extensions-0.2.0-py3-none-any.whl`. Install both into the target project
environment and verify `flowwright --version` and
`python -c "import flowwright; print(flowwright.API_VERSION)"` (`flowwright 0.2.0`,
`4`). Local annotated tag `v0.2.0` marks this release; remote push/publish waits for
explicit operator authorization.

## Verification

- darwin/arm64: 371 core tests, 57 extension tests (2 optional live tests skipped),
  boundary/portability mutation self-tests, `scripts/check_release.py --dist dist`, core
  and extension wheel install checks, and `scripts/check_external_project.py dist`.
- CI (`ubuntu-latest`, `windows-latest`, `macos-latest` × Python 3.12/3.13) runs the same
  core/extension tests, wheel checks, external project gate and Playwright job.
- See [CHANGELOG.md](../CHANGELOG.md) for the complete feature and fix list.

## Known limits and out of scope

- Execution is single-machine and serial; there is no distributed/cloud/container
  scheduler or multi-worker queue.
- Mobile/Android/iOS and broader browser capabilities are extension work for later; core
  ships only generic contrib process/file/http/time/log/image capabilities and the
  optional Playwright browser / cua-driver desktop extensions.
- UE-specific adapters, editor/PIE/blueprint/config bridges and local lldb/cdb/editor
  helpers belong in the downstream project extension; core has no UE provider or
  special cases.
- Legacy `matrix` is a compatibility input, not the recommended test-plan model; console
  execution remains loopback-only and manual, with no source-project imports.
