# Flowwright agent quickstart

This is the task-oriented path for an agent integrating a project with Flowwright: install,
create a workspace, add a provider and Actions, write and lint a Flow, run it, wrap it in a
suite, inspect failure evidence, add multiple contexts, and handle single-instance host
conflicts. The [README](../README.md) is the full reference; [AGENTS.md](../AGENTS.md) is
the short invariant map.

## 1. Install and verify the tool

Use Python 3.12 or 3.13. Flowwright is a private repository; do not install the
`flowwright` name from PyPI. From a checkout, install the package (`python -m pip
install .`), or build a wheel and install the local file (`python -m pip wheel . --no-deps
-w dist` then `python -m pip install dist/flowwright-*.whl`). The console script and
module entry are equivalent:

```sh
flowwright --help
python -m flowwright --help
```

From a source checkout, verify the core and optional extension suites and packaging gates
before changing framework code:

```sh
python -m unittest discover -s tests -t . -q
PYTHONPATH=.:extensions python -m unittest discover -s extensions/tests -t . -q
python scripts/check_release.py
```

## 2. Start from the adapter starter

```sh
flowwright adapter-template adapter --id demo-adapter
cd adapter
flowwright lint flows --workspace workspace.json
flowwright snapshot --workspace workspace.json --out actions.json --check
flowwright run flows/demo_adapter.smoke.flow.json --workspace workspace.json \
  --input value=hello --artifacts artifacts
flowwright suite suites/smoke.suite.json --workspace workspace.json \
  --artifacts artifacts --report-dir artifacts/reports
flowwright report artifacts/suite-demo-adapter.smoke-*/summary.json \
  --report-dir artifacts/report-check
python -m unittest test_conformance.py
```

The generated directory is both a minimal runnable workspace and a merge fragment
(`workspace.fragment.json`) for an existing project. Read its `README.md` for the file
map, the generated provider/Action skeleton and the host ownership conventions. It does
not encode engine-, debugger- or editor-specific behavior; implement those in the
project adapter and extension.

## 3. Workspace and provider/Action registration

A workspace (`flowwright.workspace/v1`) resolves all relative paths from the workspace
file's directory:

```json
{
  "schema": "flowwright.workspace/v1",
  "roots": ["flows"],
  "providers": [{
    "id": "demo",
    "descriptor": "demo.provider.json",
    "path": ".",
    "module": "demo_provider",
    "factory": "create_provider"
  }],
  "actions": [{
    "manifest": "actions.json",
    "path": ".",
    "module": "demo_actions",
    "factory": "create_registry"
  }],
  "suites": ["suites/*.suite.json"],
  "artifact_root": "artifacts"
}
```

- Optional `localization.required_locales` (for example `["zh-CN", "en"]`) enables the
  multilingual contract: `lint`, `lint --staged`, `snapshot` and
  `catalog --localization --check` enforce `FLOW-047` for Flow/suite metadata, step
  descriptions and Action descriptions. Omit it to keep plain-string descriptions valid.
- `descriptor` is `flowwright.provider/v1` (JSON Schema file described by
  `provider.schema.json`): declare `id`, `capabilities`, `target` schema and optional
  `options` schema. The provider `capabilities` set must cover descriptor capabilities.
  Declare `api_version` (and `min_api_version` for a supported range) so workspace loading
  rejects adapters incompatible with the installed core API; omitting both is accepted for
  older adapters. Extension manifests accept the same optional fields.
- Implement `BaseProvider` lifecycle hooks (`setup`, `open`, `close`; optionally
  `build`, `abort`, `capture_failure`, `check_requirement`). Return `CloseOutcome(True)`
  for a clean close; report cleanup failures through the supported outcome fields.
- Register Actions in an `ActionRegistry` with `args_schema`, `result_schema`, `effects`,
  `danger` and optional `providers`. `providers` restricts an Action to named contexts;
  destructive Actions require `--allow-danger ACTION` at run/suite time.
- Generate the committed snapshot from code instead of editing it:

```sh
flowwright snapshot --workspace flowwright.workspace.json --out actions.json
flowwright snapshot --workspace flowwright.workspace.json --out actions.json --check
```

Rule: lint, catalog and the console read only the snapshot and never import
project modules; keep the registry and snapshot byte-identical for CI.

## 4. Write a Flow and lint it

A minimal runnable Flow (`*.flow.json` or canonical `*.flow.yaml`/`*.flow.yml`):

```json
{
  "schema": "flowwright.flow/v1",
  "id": "demo.smoke",
  "run": {
    "provider": "demo",
    "target": {"endpoint": "local"},
    "requirements": ["demo"]
  },
  "inputs": {
    "type": "object",
    "additionalProperties": false,
    "required": ["value"],
    "properties": {"value": {"type": "string"}}
  },
  "steps": [
    {
      "call": "demo.echo",
      "args": {"value": "${inputs.value}"},
      "bind": "result",
      "assert": {
        "value": "${result.value}",
        "eq": "${inputs.value}",
        "message": "echo returns its input"
      }
    }
  ],
  "finally": []
}
```

1. Run `flowwright fmt <flow>` (or `fmt --check`) because lint enforces canonical key
   order/spacing.
2. Run `flowwright lint <flow-or-dir> --workspace flowwright.workspace.json`. Lint checks
   schema, step shapes, bindings, Action references, target schemas, requirements,
   multi-context/action compatibility, call cycles and dangerous-action declarations.
3. Use `flowwright catalog --graph <flow> --workspace ...` and `flowwright catalog --workspace ...`
   when you need the static graph, selection metadata or Action coverage.
4. Reach for `wait` when a real-time system needs condition-based polling
   (`wait.call` + `wait.until` + `wait.timeout_s`, with wall/provider clock, backoff and
   jitter) rather than sleeping inside an Action. `retry.when` sees the Flow environment
   and failed binding too. Mark read-only Actions `idempotent=True`; lint rejects
   retrying/waiting on non-idempotent mutating/destructive Actions (`FLOW-040`).
5. Split a long scenario into reusable Flows with explicit `inputs`/`outputs` and compose
   them with `call_flow`. A reusable Flow has no `run` block; its parent (or a suite
   `defaults.provider`) supplies execution settings.

## 5. Run and inspect failure evidence

```sh
flowwright run flows/demo.smoke.flow.json --workspace flowwright.workspace.json \
  --input value=hello --artifacts artifacts
flowwright run flows/demo.smoke.flow.json --workspace flowwright.workspace.json \
  --record artifacts/demo.recording.json --otel artifacts/demo.otel.json
flowwright replay artifacts/demo.recording.json --workspace flowwright.workspace.json \
  --artifacts artifacts-replay
```

Outcome fields/exit codes: `0` passed, `1` assertion failure, `2` infrastructure/config/
timeout error. A failing run leaves an evidence directory containing `outcome.json`
(verdict, error category, cleanup error, soft failures, contexts), `manifest.json`,
`trace.jsonl` (step/assert/retry/timeout/context/cleanup/failure-capture events) and
provider artifacts. Read `outcome.json` first, then `trace.jsonl`; use
`flowwright report <evidence-dir> --report-dir reports` or `--annotations github` for a
human/CI summary. `--fault ACTION=CATEGORY[@N]` exercises retry/classification paths.
Failure capture hooks write bounded evidence before `finally`, and soft assertions are
reported as `soft_failures` without hiding the primary failure.
Use `ActionContext.record_artifact(name, path, role=..., label=...)` for screenshots/logs/
state dumps so the file is hashed into `manifest.json` `artifact_index`; provider
`capture_failure` metadata also receives `pointer`/`context`/`action`/`args`/`last_result`
and may return a structured `artifacts` list. Set `evidence.max_value_bytes` in the
workspace to spill oversized trace values into `trace-values/` instead of MB-long lines.

## 6. Suites, axes and reports

A suite (`flowwright.suite/v1`) is the one test-plan document. It selects runnable Flows
with id globs/metadata/tags and owns defaults, variables, environment, lifecycle and
modifiers:

```json
{
  "schema": "flowwright.suite/v1",
  "id": "demo.smoke",
  "tags": ["smoke"],
  "flows": ["demo.*"],
  "axes": [{"name": "value", "values": ["hello", "world"]}],
  "defaults": {"timeout_s": 30},
  "variables": {"value": "hello"},
  "environment": {"DEMO_MODE": "test"},
  "setup": ["demo.boot"],
  "teardown": ["demo.stop"],
  "skip": ["demo.slow"],
  "xfail": ["demo.known-failure"],
  "quarantine": ["demo.flaky"]
}
```

- `axes` expands every selected Flow into stable `flow_id#index` cases; inputs merge as
  suite variables < axis values < CLI `--input`.
- `setup`/`teardown` run once around all expanded cases in order; setup failure marks
  remaining cases skipped with reason `setup failed`, and teardown still runs.
- Modifier precedence is skip → xfail → quarantine; patterns match Flow id or cell id.
  Every executed Flow, including lifecycle, gets its own provider session and evidence
  directory.
- Run with metadata filters (`--flow`, `--flow-suite`, `--tag`) before expansion:

```sh
flowwright suite suites/smoke.suite.json --workspace flowwright.workspace.json \
  --artifacts artifacts --report-dir artifacts/reports --annotations github
flowwright report artifacts/suite-*/summary.json --report-dir artifacts/report-check
```

`flowwright suite --repeat N --flake-budget 0.05` marks later-passing cases as `flaky`,
records per-attempt rows and fails the suite when `flake_rate` exceeds the budget.
Reusable Flows without `run` can be listed directly when `defaults.provider` is set.

The suite summary records top-level `axes`, each cell's `id`/`index`/`axis_values` and
effective status/exit code. Reports (JUnit/Markdown/HTML/annotations) carry axis values,
modifiers/reasons, contexts and cleanup/failure fields.

## 7. Multi-context Flows

Use named contexts when one Flow spans several application sessions/providers (for example
an application plus a browser or files):

```json
{
  "schema": "flowwright.flow/v1",
  "id": "demo.multi",
  "run": {
    "default_context": "app",
    "contexts": {
      "app": {"provider": "demo", "target": {"endpoint": "local"}, "requirements": ["demo"]},
      "files": {"provider": "process"}
    }
  },
  "steps": [
    {"call": "demo.echo", "context": "app", "args": {"value": "hello"}},
    {"call": "process.run", "context": "files", "args": {"command": ["true"]}}
  ]
}
```

Contexts open in declaration order and close in reverse; each gets an independent
provider session. `capture_failure` runs for every opened context before `finally` with
named artifacts under `artifacts/contexts/<name>/`. Run/lint output and reports retain
context labels; Action `providers` restrictions are enforced for named contexts (legacy
`run.provider`/`run.target` stays the implicit `default` context).

## 8. Host ownership and single-instance conflicts

For a slow or single-instance resource (editor, game client, daemon), do not start/kill
processes ad hoc in provider hooks. Implement `HostDriver` and use `HostManager`:

```python
from flowwright.hosting import HostManager

manager = HostManager.for_scope("project", driver, project_root=project_root)
lease = manager.acquire("editor", spec={"mode": "headless"}, lease_ttl_s=120)
try:
    session = lease.session
    ...
finally:
    lease.release(keep_alive=True)
```

- `host_registry_directory("project", project_root=...)` uses
  `<project_root>/.flowwright/hosts`; `"machine"` uses `<home>/.flowwright/hosts`; derive
  keys from canonical resource identity (normalized project/path/profile/port), not
  checkout-relative names.
- `HostRecord.ownership` is `owned` when `HostManager` started the host, `external` when
  `HostDriver.discover` found an already-running instance. Return
  `HostDiscovery(pid, data, adoptable=True)` to adopt/attach a compatible external host.
- If an external instance exists but is not adoptable, return `adoptable=False` (or let
  discovery report the occupant); `HostManager` raises `HostConflictError` with
  `key`/`pid`/`reason` before starting a duplicate. Surface that error to the operator;
  never kill the occupant to force a run.
- `release(keep_alive=False)`, `stop`, idle/expired `sweep` and stale-record cleanup call
  `driver.detach(record)` for external hosts and `driver.stop` only for owned hosts. An
  external instance remains alive under its own owner's control.
- `HostManager` renews the `starting` reservation while `driver.start` is still blocked,
  so a cold launch longer than `lease_ttl_s` does not let a concurrent caller reclaim the
  record and start a duplicate; keep `startup_timeout_s`, `lease_ttl_s` and `idle_ttl_s`
  proportionate to the host's real start time.
- Keep business reset/navigation in Flow steps; the registry only book-keeps identity,
  cross-process lease/conflicts and idle lifetime.

## 9. Adapter validation and extensions

- Keep `test_conformance.py` (generated `ProviderConformanceMixin`) in project tests and
  run it with the project test runner. It validates descriptor/provider contract and
  sample target.
- Optional external adapters live in `flowwright-extensions` and are opted in via the
  workspace `extensions` block (`paths`/`include`/`exclude`, extension manifest schema).
  Core ships only generic contrib process/file/http/time/log/image Actions and providers.
- Before handoff, run `flowwright lint`, `snapshot --check`, one real `run`, one `suite`
  with `--report-dir`, and `flowwright report` against that summary; retain the evidence
  directory and report paths in the handoff note.
