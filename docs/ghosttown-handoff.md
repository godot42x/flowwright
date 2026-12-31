# GhostTown 0.4.2 integration checklist

This checklist takes a GhostTown checkout from wheels to a first real UE feature Flow
using Flowwright 0.4.2. UE-specific providers, editor/PIE/blueprint/config operations and
local debugger tooling (including lldb/cdb wrappers) stay in the GhostTown extension and
local tools; Flowwright core provides the framework contracts only.

## 1. Install and verify

1. Install both wheel artifacts built from the `0.4.2` release tree into the project/CI
   Python environment: `flowwright-0.4.2-py3-none-any.whl` and
   `flowwright_extensions-0.4.2-py3-none-any.whl` (the latter brings browser/cua optional
   bridges; only the core wheel is required if those are not used).
2. Verify:
   ```sh
   flowwright --version                 # flowwright 0.4.2
   python -c "import flowwright; print(flowwright.API_VERSION)"  # 6
   ```
3. Record the Flowwright API version (`6`) and wheel hashes with the integration commit.

## 2. Scaffold and declare compatibility

1. Run `flowwright adapter-template ghosttown-adapter --id ghosttown` in a scratch
   directory, or use it as a starting point for the GhostTown AgentBridge extension.
2. Merge `workspace.fragment.json` into GhostTown's workspace (or use the generated
   standalone `workspace.json` for the smoke path). Declare `api_version: "6"` in the
   provider descriptor and extension manifest; add `min_api_version` if a supported range
   is intended.
3. Keep project Actions in a registry with schemas and `actions.json` snapshots; run
   `flowwright snapshot --workspace ... --out actions.json --check` in CI. Declare
   runtime-derived/paired argument and forbidden-command constraints in Action
   `metadata` (`FLOW-044`/`FLOW-045`) instead of project-side text scans. Keep local UE
   commands, editor/PIE launch details, debugger helpers and machine-specific tools inside
   the extension/provider rather than core or Flow files.
4. Declare `localization.required_locales` (for example `["zh-CN", "en"]`) in the
   workspace, then run `flowwright lint flows --workspace flowwright.workspace.json`,
   `flowwright catalog --workspace flowwright.workspace.json --localization --check` and
   the adapter conformance tests. `FLOW-047` enforces the required locales on Flow/suite
   metadata, step descriptions and Action descriptions.

## 3. First real UE feature Flow

1. Add a GhostTown-owned provider (or extension) that owns/starts/attaches to UE host
   resources and exposes deterministic Actions for the feature under test.
2. Model the feature as a Flow with explicit expected assertions and cleanup:
   - Use `run.contexts` when the journey spans the UE editor/PIE/blueprint/config plus
     desktop/browser/files; set `default_context`, per-context `target`/`requirements` and
     step `context`.
   - Keep business reset/navigation in Flow steps; record meaningful evidence through
     declarative `evidence` annotations (state + optional `capture` Action/`provider`
     hook) and `capture_failure`.
   - Use `let`/`expect`/`assert.checks` for computed values and multi-check assertions;
     use `await` with a polling `fallback` when a provider has no event source; use
     `call_flow` outputs (`from`/`to`) and reusable Flow `finally` for stage reuse.
   - Approve any `danger: destructive` Actions explicitly with `--allow-danger` rather than
     weakening them.
3. Run `flowwright run <flow> --workspace ... --artifacts artifacts` and inspect the
   evidence directory (`outcome.json`, `manifest.json`, `trace.jsonl`, context artifacts).
4. Record a deterministic playing path (`--record` / `flowwright replay`) for any failure
   that needs offline reproduction.

## 4. Suite, axes and reports

1. Put the feature Flows in a `flowwright.suite/v1` test plan with `axes` (`cartesian`
   or `zip`, optional deterministic `sample`), explicit `cases`, `groups` with per-group
   lifecycle/environment when needed, `defaults`, `variables`, `environment`, and
   setup/teardown once around the cases; use skip/xfail/quarantine only for known tracked
   conditions.
2. Run `flowwright suite plan.suite.json --workspace ... --artifacts artifacts
   --report-dir reports --annotations github` and attach `junit.xml`, `summary.md`,
   `summary.html` and annotations to CI.
3. Use `flowwright report <suite-summary.json> --report-dir <dir>` for later rendering and
   verify axis values, modifiers, contexts and lifecycle entries appear in reports.

## 5. Console, evidence and host conflicts

1. Build the React Console frontend once (`cd web && npm ci && npm run build`; Node/npm
   are build-time tools only) then start
   `flowwright console --workspace flowwright.workspace.json --port 8765` and check
   Explore (flow/plan/tag filters, graph preview, runnable vs reusable Flows), Run
   (manual batch + approvals for the current Flow), Instances (registered/discovered
   hosts, lease owner with PID/Flow/batch position, launch/prewarm, adopt, stop/detach and
   sweep-idle), History (Runs, Test plan results and Cleanup) and Actions. `/editor` serves the prototype schema-driven Flow editor
   (loopback-only writes, `*.flow.json` within workspace roots, lint-gated canonical
   save; nested branch bodies remain JSON text in this prototype). The console is
   loopback-only; do not expose it publicly.
2. On failures inspect `outcome.json` first, then `trace.jsonl`, then provider artifacts;
   confirm per-context close/capture entries under `artifacts/contexts/<name>/` and soft
   failures/cleanup errors.
3. For editor/host single-instance conflicts implement `HostDriver` and use `HostManager`:
   - choose project scope (`<project>/.flowwright/hosts`) or machine scope
     (`<home>/.flowwright/hosts`) via `HostManager.for_scope`/`host_registry_directory`;
   - return `HostDiscovery(pid, data, adoptable=True)` to adopt an existing compatible
     host, or `adoptable=False` so `HostConflictError` rejects a duplicate launch;
   - never kill an external occupant; external dispose paths only `driver.detach`;
   - surface `HostConflictError(key/pid/reason)` to the operator with the occupied host
     instructions;
   - optionally implement provider instance hooks (`instances_snapshot`,
     `instances_start`, `instances_stop`, `instances_sweep`) so the Console Instances view
     can list and manage the host alongside HostManager records; console-side calls run
     in `python -m flowwright.console.instance_worker`, never inside the long-running
     console process.
4. Verify two concurrent Flowwright processes against the same host key wait/reuse or
   report busy/conflict cleanly, and that an owned host stops while an external host stays
   alive after release/sweep.

## 6. Acceptance gates before handoff

- [ ] Core/extension wheels installed from artifacts; versions/API version verified.
- [ ] Workspace/provider descriptor/extension manifest declare API compatibility `"6"`.
- [ ] Adapter template smoke path lint → snapshot --check → run → suite → report passes in
      the project environment.
- [ ] First real UE feature Flow has assertions, evidence, cleanup and failure capture;
      review `outcome.json`/`trace.jsonl`/context artifacts with the feature owner.
- [ ] Suite/report bundle published by CI with axes/exits; console reviewed locally.
- [ ] Host conflict scenario (external adoptable, non-adoptable conflict, concurrent
      processes, release/detach) exercised and documented in the adapter README.
- [ ] Known limits accepted: single-machine serial execution, no mobile/provider expansion
      in core, no distributed/cloud/container scheduling, UE/debugger/local tools owned by
      GhostTown.

## Known limits for this handoff

- Execution is single-machine and serial; no distributed/cloud/container scheduling.
- Mobile/Android/iOS and additional browser capabilities are future extension work.
- UE editor/PIE/blueprint/config details, local debugger tooling and UE host specifics
  are GhostTown extension responsibilities; Flowwright core remains provider-agnostic.
- `0.4.2` wheels are published in the GitHub release `v0.4.2` (tag `v0.4.2`).
