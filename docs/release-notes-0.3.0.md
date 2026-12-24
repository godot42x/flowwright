# Flowwright 0.3.0 release notes

Release date: 2026-12-24. Packages: `flowwright 0.3.0` and
`flowwright-extensions 0.3.0`. Adapter API contract:
`flowwright.API_VERSION = "5"`. Python 3.12–3.13; runtime dependency PyYAML.

## Highlights

- **Native real-time waits and idempotency**: `wait` steps poll a read-only/idempotent
  Action until an expression succeeds, with fixed or backed-off polling, deterministic
  jitter, wall or provider/game clock, timeout classification, last-sample retention for
  `finally` and `wait.start`/`wait.success`/`wait.timeout` trace events. `retry.when` can
  read the current Flow environment and the failed attempt binding; `ActionSpec.idempotent`
  and `FLOW-040` prevent retrying non-idempotent mutating/destructive Actions.
- **Artifact and failure evidence**: `ActionContext.record_artifact(...)` validates
  containment, hashes files and emits `artifact` trace events collected into
  `manifest.json`/`failure-bundle.json` as `artifact_index`; provider-declared
  `capture_failure` artifacts merge into the same index. `FailureContext` now carries the
  last failed `pointer`, `context`, `action`, redacted/bounded `args` and `last_result`.
- **Bounded trace values**: `evidence.max_value_bytes` spills oversized redacted trace
  detail values to compact `trace-values/<sha256>.json` files with `$artifact` references;
  runtime bindings remain unchanged and manifests record `trace_values` metadata.
- **Suite repeat/flake and reusable Flows**: `suite --repeat N --flake-budget RATIO`
  records per-attempt rows, flaky flags and `flake_rate`, failing over-budget runs.
  Reusable Flows without a `run` block can run directly as suite entries through
  `defaults.provider`.
- **Slow host startup**: `HostManager` renews the `starting` reservation while
  `driver.start()` blocks, preventing a cold launch longer than the lease TTL from being
  reclaimed or duplicated.

## API and upgrade notes

- `flowwright.API_VERSION` changed from `"4"` to `"5"`. Bundled browser/cua extension
  manifests declare `api_version: "5"` and `min_api_version: "4"`.
- Adapters without an API declaration remain loadable; adapters may declare `"5"` or an
  inclusive range. Adapters using retry/wait with side-effecting Actions should mark
  genuinely idempotent Actions and expect `FLOW-040` otherwise.
- `evidence.max_value_bytes` is optional; omitting it preserves inline trace values.
  `artifact_index`, `trace_values` and the expanded `FailureContext` fields are additive
  and backward compatible for existing providers.
- `v0.2.0` wheels remain the API-4 baseline. Install `0.3.0` core and extensions together
  for projects consuming the bundled bridges.

## Artifacts

Build the paired wheels (both are needed for the extension integration gate):

```sh
uv build --wheel --out-dir dist .
uv build --wheel --out-dir dist extensions
```

Expected files: `dist/flowwright-0.3.0-py3-none-any.whl` and
`dist/flowwright_extensions-0.3.0-py3-none-any.whl`. Install both and verify
`flowwright --version` (`flowwright 0.3.0`) and
`python -c "import flowwright; print(flowwright.API_VERSION)"` (`5`).
The `0.3.0` wheels are built and verified locally; tag/push/publish waits for explicit
operator authorization.

## Verification

- Windows x64 / Python 3.12.2: `uv build` produced both `0.3.0` wheels and
  `python scripts/check_release.py --dist dist` passed: boundary/portability mutation
  self-tests, 398 core tests, 57 extension tests (2 optional live tests skipped), core and
  extension wheel install checks, and the wheel-only external project gate.
- `scripts/check_wheel.py dist`, `extensions/scripts/check_wheel.py dist` and
  `scripts/check_external_project.py dist` pass against the built wheels.
- CI (`ubuntu-latest`, `windows-latest`, `macos-latest` × Python 3.12/3.13) runs the same
  core/extension tests, wheel checks and external project gate; see
  [CHANGELOG.md](../CHANGELOG.md) for the complete list.

## Known limits and out of scope

- Execution is single-machine and serial; there is no distributed/cloud/container
  scheduler or multi-worker queue.
- Mobile/Android/iOS and broader browser capabilities remain extension work; core ships
  generic contrib process/file/http/time/log/image capabilities and optional Playwright
  browser / cua-driver desktop extensions.
- UE-specific adapters, editor/PIE/blueprint/config bridges and local debugger helpers
  belong in the downstream project extension; core has no UE provider or special cases.
- Legacy `matrix` remains a compatibility input; new plans should use
  `flowwright.suite/v1`. Console execution remains loopback-only and manual.
- Recording/replay reproduces recorded Action results, not physical frame-by-frame
  execution of a target application.
