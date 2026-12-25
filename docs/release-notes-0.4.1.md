# Flowwright 0.4.1

0.4.1 collects the post-0.4.0 follow-up work: step-level screenshots, Action
descriptions (with i18n), artifact history pruning, console deep links, real-browser
console smoke tests and provider/host lifecycle hooks. It is additive under the policy
in [api-version-policy.md](api-version-policy.md): `API_VERSION` remains `"5"` and no
public symbol was removed or renamed.

## Highlights

- **Step-level screenshots**: every node accepts a `screenshot` modifier (`name`,
  `label`, `role`, `when` `success`/`failure`/`always`, `full_page`). The runner calls
  the optional provider hook `capture_screenshot(session, ScreenshotRequest)`
  (`supports_screenshots = True`), registers the image in the manifest
  `artifact_index` with `pointer`/`step_id`/`role`/`label` and emits a `screenshot`
  trace event. `ScreenshotRequest` is the only new public provider symbol; the bundled
  browser and cua providers implement the hook and register their PNGs through
  `ActionContext.record_artifact`.
- **Action descriptions and i18n**: `ActionSpec.description` (string or locale map)
  round-trips into `actions.json`; the console Actions view renders and searches it;
  lint rule `FLOW-046` reports referenced Actions without a non-blank description
  (also via `flowwright hook-step-descriptions`). Flow/suite titles and descriptions,
  step/branch descriptions and Action descriptions accept locale maps; the console
  resolves the active English/中文 language (`?lang=zh|en`), and the editor prototype
  edits the active locale without dropping other translations.
- **History pruning**: `flowwright/history.py`, `flowwright prune`
  (`--older-than-days`, `--keep` per kind, `--kind`, `--dry-run`), and console
  `GET /api/history` / `POST /api/history/prune` behind a History → Cleanup tab that
  previews before deleting recognized run/suite/matrix directories under
  `artifact_root`.
- **Console deep links and error banner**: `?flow=`, `?run=`, `?plan=`, `?view=actions`
  and `?view=history&tab=cleanup`, plus a visible in-page fatal error banner.
- **Real-browser console smoke tests** (`tests/test_console_browser.py`) cover Explore
  previews, run-detail screenshots, Action descriptions and History cleanup controls in
  headless Chrome/Chromium/Edge (skipped when no browser is installed).
- **Provider lifecycle hooks for warm hosts**: optional `prepare(session, run)` runs
  once after open and before the first step (reset an adopted/warm host; a failure
  fails the run without executing steps) and `session_report(session)` records
  reused/launched, endpoint/pid, ownership, keep-alive and idle deadline in the
  `provider.session` trace and context outcome. `session_report` is refreshed after
  `provider.close()` and a changed report is emitted as a second `provider.session`
  trace event (`phase: "close"`).
- **HostManager pre-stop guard**: optional `HostDriver.pre_stop(record)` can veto an
  owned-host stop/release/sweep with a reason; `HostRecord` persists `keep_reason` and
  `keep_permanent` (permanent handoffs skip automatic retries) and
  `HostLease.last_release_reason` exposes why a stop-on-release kept the host. External
  hosts stay detach-only and never consult the guard.

## Fixed

- Console Explore flow preview no longer throws `.for is not iterable` when a Flow has
  no named contexts.
- Console History cleanup only removes recognized run/suite/matrix directories under
  `artifact_root`.
- `scripts/check_portability.py` now also lints tests for writes to paths outside
  temp/artifacts directories; `.githooks/pre-push` runs the boundary/portability gates
  and core unittest suite before push.

## Verification

`python scripts/check_release.py --dist dist` builds/checks both `0.4.1` wheels, runs
the full core and extension suites, boundary/portability gates and the wheel-only
external project smoke.
