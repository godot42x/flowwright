# Workspace reference

[English](workspace.md) | [中文](workspace.zh-CN.md) · [README](../../README.md)

Use this reference for the Workspace document, workspace commands, evidence policies, coverage policy, localization policy and Flow source formats. For contrib Providers, contrib Actions and external Extension packages, see [extensions.md](extensions.md).

## Commands

Commands print JSON or requested reports to stdout. Exit codes:

- `0`: pass.
- `1`: assertion failure or finding.
- `2`: usage, configuration, IO or infrastructure failure.

```bash
flowwright fmt --check path/to/flow.flow.json
flowwright fmt path/to/flow.flow.yaml
flowwright lint path/to/flow.flow.json --workspace path/to/flowwright.workspace.json
flowwright lint path/to/flows --workspace path/to/flowwright.workspace.json --json
flowwright lint --staged --workspace path/to/flowwright.workspace.json
flowwright catalog --workspace path/to/flowwright.workspace.json --actions
flowwright snapshot --workspace path/to/flowwright.workspace.json --out path/to/actions.json
flowwright snapshot --workspace path/to/flowwright.workspace.json --out path/to/actions.json --check
flowwright catalog --workspace path/to/flowwright.workspace.json
flowwright catalog --workspace path/to/flowwright.workspace.json --coverage
flowwright catalog --workspace path/to/flowwright.workspace.json --coverage --check
flowwright catalog --workspace path/to/flowwright.workspace.json --localization
flowwright catalog --workspace path/to/flowwright.workspace.json --localization --check
flowwright catalog --graph example.flow --workspace path/to/flowwright.workspace.json
flowwright run example.flow --workspace path/to/flowwright.workspace.json --artifacts artifacts/flowwright
flowwright run example.flow --workspace path/to/flowwright.workspace.json \
  --record artifacts/flowwright/example.recording.json --otel artifacts/flowwright/example.otel.json
flowwright replay artifacts/flowwright/example.recording.json \
  --workspace path/to/flowwright.workspace.json --artifacts artifacts/flowwright-replay
flowwright suite path/to/suite.json --workspace path/to/flowwright.workspace.json \
  --artifacts artifacts/flowwright-suite --report-dir artifacts/flowwright-reports
flowwright report artifacts/flowwright/<run-dir> --report-dir artifacts/flowwright-reports
flowwright report artifacts/flowwright/<run-dir> --annotations github
flowwright adapter-template path/to/new-adapter --id my-adapter
flowwright otel-check artifacts/flowwright/example.otel.json
flowwright prune --workspace path/to/flowwright.workspace.json --older-than-days 14 --keep 5 --dry-run
flowwright prune --workspace path/to/flowwright.workspace.json --keep 10
flowwright console --workspace path/to/flowwright.workspace.json --port 8765 --open
```

### Command roles and flags

| Command | Purpose | Flags and rules |
| --- | --- | --- |
| `fmt` | Canonicalize JSON or YAML Flow source in its own format. | `PATH...`, `--check`, `--stdout`. `--check` does not write and exits 1 if a file would change. YAML formatting rewrites the document and does not preserve comments. |
| `lint` | Validate Flow source, bindings and references from static data. | `PATH...`, `--workspace`, `--actions` (repeatable), `--root` (repeatable), `--no-format`, `--require-step-descriptions`, `--json`. `--staged` runs the commit-hook check on staged new or modified Workspace Flows with `--workspace` and reports `FLOW-035`, `FLOW-046` and `FLOW-047`. Lint applies workspace `localization.required_locales` and reports `FLOW-047`. Lint never imports project code. |
| `snapshot` | Build or check the Action snapshot from the code registry. | `--workspace`, `--out`, `--source MODULE`, `--check`. `--check` exits 1 when the file is stale. Generation and `--check` exit 1 when Action descriptions miss workspace `localization.required_locales`. |
| `catalog` | Print the read-only Flow and Action inventory. | `--workspace`. `--actions` (with optional repeatable `--manifest`) prints the merged Action manifest snapshot. `--coverage` prints coverage; add `--check` to exit 1 on coverage problems. `--localization` prints the localization policy report for Flows, suites and Actions; add `--check` to exit 1 on localization problems. `--graph FLOW` prints one Flow static graph as JSON. |
| `run` | Run a Flow with its Provider and write Evidence. | `FLOW`, `--workspace`, `--artifacts`, `--record FILE`, `--otel FILE`, `--allow-danger ACTION`. |
| `replay` | Reproduce an Action stream without the original engine. | `RECORDING`, `--workspace`, `--artifacts`, `--otel FILE`. |
| `suite` | Run selected Flows in a Suite test plan. | `suite`, `--workspace`, `--artifacts`, `--report-dir`. |
| `report` | Render reports or CI annotations from Evidence or a summary. | `PATH`, `--report-dir`, `--annotations github`. |
| `adapter-template` | Write a runnable adapter starter. | `DIR`, `--id ID`. |
| `otel-check` | Validate an OTLP/JSON trace document. | `FILE`. |
| `prune` | Delete recognized run and Suite result directories. | `--workspace`, `--artifacts`, `--older-than-days DAYS`, `--keep N`, `--kind KIND` (repeatable), `--dry-run`. Pruning only removes recognized directories directly under the resolved `artifact_root`. |
| `console` | Serve the local Workspace Console and execution queue. | `--workspace`, `--host`, `--port`, `--open`. |

## Workspace document

A Workspace is a JSON document. It lists Flow roots, Providers, Action sources, Suite sources and the artifact root.

```json
{
  "schema": "flowwright.workspace/v1",
  "roots": ["flows"],
  "actions": [
    {
      "manifest": "flowwright.actions.json",
      "module": "flowwright.contrib.registry",
      "factory": "create_registry"
    }
  ],
  "providers": [
    {
      "id": "process",
      "module": "flowwright.contrib.process_provider",
      "factory": "create_provider",
      "descriptor": "providers/process.provider.json"
    }
  ],
  "suites": ["suites/*.suite.json"],
  "artifact_root": "artifacts/flowwright",
  "redaction": {
    "keys": ["password", "token"],
    "patterns": ["(?i)Bearer\\s+(?P<secret>[A-Za-z0-9._~+/=-]+)"],
    "replacement": "[REDACTED]"
  },
  "evidence": {
    "keep_runs": 20,
    "max_trace_events": 5000,
    "max_log_bytes": 262144,
    "max_value_bytes": 16384
  },
  "coverage": {
    "required": ["file.*", "http.*"],
    "waivers": [
      {
        "action": "http.assert_status",
        "reason": "covered by the project API suite",
        "owner": "qa",
        "expires": "2027-03-31"
      }
    ]
  },
  "localization": {
    "required_locales": ["zh-CN", "en"]
  }
}
```

| Field | Location | Purpose |
| --- | --- | --- |
| `schema` | `flowwright.workspace.json` | Workspace schema: `flowwright.workspace/v1`. |
| `roots` | `flowwright.workspace.json` | Flow root directories. |
| `actions` | `flowwright.workspace.json` | Action source entries with `manifest`, `module` and `factory`. |
| `providers` | `flowwright.workspace.json` | Provider entries with `id`, `module`, `factory`, optional `descriptor` and optional `capabilities`. |
| `providers[].capabilities` | `flowwright.workspace.json` | Optional requirement vocabulary for capabilities that the Provider declares. |
| `suites` | `flowwright.workspace.json` | Optional Suite paths or globs for catalog and Console Suite views. |
| `artifact_root` | `flowwright.workspace.json` | Default Evidence root. |
| `redaction` | `flowwright.workspace.json` | Optional evidence redaction policy. |
| `evidence` | `flowwright.workspace.json` | Optional evidence retention and truncation policy. |
| `coverage` | `flowwright.workspace.json` | Project-owned coverage policy. |
| `localization` | `flowwright.workspace.json` | Optional required-locale policy for localized titles, step/branch descriptions and Action descriptions. |
| `extensions` | `flowwright.workspace.json` | Optional Extension collection block. See [extensions.md](extensions.md). |

The Action manifest is a snapshot, not a second registration mechanism. Lint reads the snapshot instead of importing project code. This keeps static tools and the executor consistent about each Action. All static tools (`lint`, `catalog` and Console) read `actions.json` snapshots and Workspace metadata only. `flowwright snapshot` builds the snapshot from the code registry named by the Workspace. Commit the snapshot and keep it current with a drift check. Do not edit `actions.json` by hand. If a Flow fails lint or snapshot `--check`, regenerate the snapshot from the registry. Keep Action `args` and `result` schemas identical to runtime behavior.

`providers[].descriptor` is optional. It references a `flowwright.provider/v1` document. The JSON Schema is `schemas/provider.schema.json`. The descriptor is a static JSON document with:

- `id`.
- `capabilities`.
- A JSON Schema for `run.target`.
- An optional JSON Schema for factory `options`.
- Optional `api_version` and `min_api_version` compatibility declarations.

Workspace loading validates the descriptor. It checks that descriptor `id` matches the Provider entry `id`, that entry options match the schema and that the API declaration accepts this build. Descriptor capabilities merge with entry capabilities. Lint reports `FLOW-038` when `run.target` violates the declared Provider target schema. Runtime validates the same target and raises an `environment` error before Provider lifecycle.

The contrib process descriptor ships inside the package at `flowwright/contrib/process.provider.json`. Point `descriptor` at a copy or an installed path.

Provider descriptors and Extension manifests accept optional `api_version` and `min_api_version` fields. Omission stays accepted for older adapters. Loading rejects incompatible declarations with `ConfigurationError`. Update the declaration when relying on a changed public API. Do not bypass the check. See [API version policy](../api-version-policy.md). Additive public changes keep `flowwright.API_VERSION`. Breaking changes bump it.

## Adapter SDK helpers

`flowwright.sdk` supplies these adapter helpers:

- `check_provider_contract` checks a Provider against its descriptor. It checks required lifecycle methods, capabilities and a sample target.
- `ProviderConformanceMixin` supplies reusable unittest cases for adapter test suites.
- `flowwright adapter-template DIR --id ID` writes a runnable starter. The starter contains a descriptor, Provider, Action registry, committed `actions.json`, standalone `workspace.json`, `workspace.fragment.json`, minimal Flow, smoke Suite with an input axis, conformance test and README.
- The starter README documents the install → lint → snapshot → run → Suite → report path. It also documents host ownership, external attach and single-instance conflict conventions. It does not contain engine-specific or debugger-specific cases.

Run the conformance mixin in project adapter tests.

## Evidence policies

`redaction` and `evidence` are optional Workspace Evidence policies.

When `redaction` is omitted, Flowwright keeps built-in credential redaction. The defaults cover common key names, `Bearer` and `Basic` patterns, `password=...` and URL userinfo patterns. Custom `keys` and `patterns` replace the defaults. A pattern may name the `secret` group to replace only that span. `redaction.replacement` sets the replacement text, for example `[REDACTED]`. `redaction.enabled: false` turns redaction off.

When `evidence` is omitted, Flowwright applies no retention or truncation limits. Policy fields:

- `evidence.keep_runs` keeps the newest N matching run directories.
- `evidence.max_trace_events` caps the written trace and adds a `trace.truncated` marker.
- `evidence.max_log_bytes` bounds Provider and Action log excerpts.
- `evidence.max_value_bytes` spools oversized redacted trace detail values to `trace-values/<sha256>.json`.

For a spooled value, the trace keeps a `{"$artifact", "size", "sha256"}` reference. Spooling does not change bindings or Action behavior. `manifest.json` and `failure-bundle.json` list spill files under `trace_values` with reference counts. Configure `evidence.max_value_bytes` for live runs with large state snapshots. This keeps trace lines bounded and indexes spill files.

## Coverage policy

`coverage` is the project-owned coverage policy. Action manifests do not carry waivers. An Action manifest may mark an Action `required: true`.

`coverage.required` adds Action name or glob patterns with `fnmatchcase`. These patterns apply on top of manifest `required` Actions. `coverage.waivers` holds time-bounded entries:

| Field | Meaning |
| --- | --- |
| `action` | Action name or glob. |
| `reason` | Waiver reason. |
| `owner` | Waiver owner. |
| `expires` | Expiry date in `YYYY-MM-DD` format. |

A matching waiver keeps a required Action out of `required_uncovered` until its `expires` date has passed.

Coverage output includes `required`, `required_uncovered`, `waived`, `expired_waivers` and `unmatched_required`. `unmatched_required` contains required patterns that match no known Action.

`catalog --coverage --check` exits 1 when `required_uncovered`, `expired_waivers` or `unmatched_required` is non-empty. It exits 0 otherwise. Without `--check`, `catalog --coverage` only reports inventory. The Console overview and gaps view show waived, expired-waiver and unmatched-pattern counts.

## Localization policy

`localization` is the optional project-owned required-locale contract. `localization.required_locales` is a non-empty list of locale tags such as `["zh-CN", "en"]`. Tags are matched case-insensitively; `_` and `-` are equivalent. Normalized duplicates are rejected when the workspace loads. Without `localization`, plain-string descriptions and any non-blank locale remain valid.

When `localization.required_locales` is set, every localized field must include each required locale as a non-blank entry:

- Every Flow declares `title` and `description` locale maps.
- Every Flow step description declares a locale map, including nested `then`/`else`/`steps`/`finally` and parallel branch steps. Parallel branch object `description` is checked when present.
- Every Workspace Suite declares `title` and `description` locale maps.
- Every Action snapshot `description` is a locale map.

Enforcement surfaces:

- `lint` with `--workspace` and `lint --staged` report `FLOW-047` for missing required locales or missing required localized fields. `FLOW-035` still reports other missing step descriptions; `FLOW-046` reports Actions without descriptions.
- `flowwright catalog --workspace FILE --localization --check` scans all workspace Flows, suites and Action snapshot descriptions and exits 1 when any problem is reported. Without `--check`, it prints the report (`schema: flowwright.localization/v1`) and exits 0.
- `snapshot` generation and `--check` exit 1 when registry Action descriptions miss a required locale.
- Console editor saves apply the workspace policy and reject nonconforming Flow documents.

## Lint error codes

| Code | Rule |
| --- | --- |
| `FLOW-001` | Flow source syntax error. Diagnostics include line and column. |
| `FLOW-002` | Flow source is not in canonical form. |
| `FLOW-035` | Step or branch description is missing or blank. |
| `FLOW-038` | `run.target` violates the declared Provider target schema. |
| `FLOW-040` | A `mutate` or `destructive` Action is under `retry` or `wait` without genuine idempotence. |
| `FLOW-044` | A forbidden Action or argument matches `ActionSpec.metadata`. |
| `FLOW-045` | A runtime-derived or paired argument violates `ActionSpec.metadata`. |
| `FLOW-046` | A referenced Action has no description. |
| `FLOW-047` | A localized field misses a locale required by workspace `localization.required_locales`, or a required localized field is missing. |

Descriptions accept a string or a locale map, for example `{"zh-CN": "...", "en": "..."}`. `FLOW-035` and `FLOW-046` require at least one non-blank locale. When workspace `localization.required_locales` is set, every required locale must be present and Flow/suite titles and descriptions are required (`FLOW-047`). `fmt`, graph, `flow_hash` and lint keep the map intact. Every registered Action sets `ActionSpec.description`. The snapshot stores it as `description`. The Console Actions view renders and searches descriptions.

## Flow source formats

Flow files accept JSON and YAML:

- `*.flow.json`
- `*.flow.yaml`
- `*.flow.yml`

Both formats decode into the same JSON-compatible document. Schema validation, lint, catalog, runner, Evidence and `flow_hash` are shared. Existing JSON Flows need no migration.

YAML uses a strict YAML 1.2 core-style scalar subset:

- Only `true` and `false` are booleans. `yes`, `no`, `on` and `off` stay strings.
- Dates stay strings.
- Keys must be strings.
- Duplicate keys are rejected.
- Non-JSON values and tags are rejected. Examples: `.inf`, `.nan`, `!!timestamp`, `!!binary`.

Source syntax errors report line and column as `FLOW-001`. A runnable example is `tests/fixtures/run/fake.flow.yaml`.

`flowwright fmt` canonicalizes each source in its own format with the same key order. Formatting YAML rewrites the document and does not preserve comments. `FLOW-002` checks canonical form for both formats. Workspace, Action manifest snapshots, recordings and Evidence remain JSON.
