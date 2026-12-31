[English](suites-reports.md) | [中文](suites-reports.zh-CN.md) · [README](../../README.md)

# Suites, reports and verification

This reference covers verification entries, record/replay/OTel, suite plans,
and reports. See
[invariants.md](../invariants.md) for authoritative rules.

## Verification entry points

Flowwright has four verification levels. Pick the cheapest level that sees the
change. Use a real-app proof only when the behavior is outside the fake executor
or contrib providers.

| What changed | Entry | Evidence |
| --- | --- | --- |
| Flow JSON/YAML, bindings, Action manifest | `flowwright lint`, `flowwright snapshot --check` | diagnostics and snapshot drift |
| Framework code (runner, expressions, evidence) | unit tests and `scripts/check_wheel.py` | unittest output and wheel install check |
| Provider or Action behavior | a provider-driven Flow (`flowwright run`) | evidence manifest, trace, outcome, captures |
| Reproduce a failure without the original process | `flowwright replay` | same recorded outcome |
| Multiple inputs | `flowwright suite` with `axes` | suite summary with `axis_values` |
| Trace in external tooling | `--otel FILE`, `flowwright otel-check FILE` | OTLP/JSON |
| Reports/CI annotations | `--report-dir DIR`, `flowwright report PATH` | JUnit/Markdown/HTML/annotations |
| Commit-time step descriptions | `flowwright lint --staged` | FLOW-035/FLOW-047 diagnostics |
| Localization contract | `flowwright catalog --localization --check`, `flowwright snapshot --check` | localization report and snapshot drift |
| Before landing | package unittest suite plus project gates | one gate result |

Project-specific adapters add their own verification entries. A behavior-level
proof must exercise the user path, not a test-only setter. It must capture the
action, the resulting state and the side effects.

## Record, replay, faults and OTel

`run --record FILE` writes a `flowwright.recording/v1` document. It records
every Action call's evaluated args and its result or failure category. It
includes `timeout` failures and cleanup steps.

`replay` feeds those answers back to the same Flow with a no-op provider. It
needs no engine, build or adapter module. The Flow hash and registry hash must
match. A changed Flow, a diverging Action stream or a different verdict is an
infrastructure error, not a pass.

Replay reconstructs the recorded close outcome and `failure_capture`. It
re-raises a recorded timeout as `ActionTimeout`. It compares
`cleanup_error`/`cleanup_category` as part of the outcome.

Multi-context recordings add `context` to each Action row and a `contexts` list
with per-context close and failure capture. Replay restores each context's
close/capture by session. It fails explicitly when an Action's context or the
context outcomes diverge from the recording.

`run --fault ACTION=CATEGORY[@N]` injects a deterministic failure on one Action
occurrence. Use it to exercise retry and exit classification.

`run --otel FILE` writes the trace as OTLP/JSON. `otel-check FILE` validates
ids, parent links, timestamps, status and attributes without a collector.
`timeout`, `provider.abort` and `provider.capture_failure` appear as span
events on the active step or flow span. These events carry `flow.reason` and
`flow.failure_capture` attributes. The span status is `error`.

## Suites

A suite (`flowwright.suite/v1`) is a standalone JSON document. It selects
runnable Flows and declares suite-level configuration and lifecycle.

### Suite document fields

```json
{
  "schema": "flowwright.suite/v1",
  "id": "sample.headless",
  "title": "Sample headless suite",
  "tags": ["smoke"],
  "flows": ["sample.ui.*"],
  "exclude": ["sample.ui.windowed"],
  "flow_suite": "sample/control",
  "flow_tags": ["smoke"],
  "defaults": {
    "provider": "sample",
    "target": {"project": "SampleApp"},
    "timeout_s": 120
  },
  "variables": {"marker": "shared"},
  "environment": {"FLOWWRIGHT_MODE": "headless"},
  "axes": [{"name": "lang", "values": ["py", "cpp"]}],
  "setup": ["suite.boot"],
  "teardown": ["suite.shutdown"],
  "skip": ["sample.ui.slow"],
  "xfail": ["sample.ui.known"],
  "quarantine": ["sample.ui.flaky"]
}
```

Flow documents may carry `suite` and `tags` metadata for selection.

- `flows` is a list of Flow-id glob patterns.
- `exclude` removes matches.
- `flow_suite` matches the Flow `suite` field.
- `flow_tags` requires every listed tag.
- Every selected Flow and every setup or teardown match must be runnable.
- An include pattern that matches nothing is an error.

### Axes and case expansion

An optional `axes` list has entries of the form `{"name": ..., "values": [...]}`.
It expands every selected Flow through the stable Cartesian product of axis
values. Cases use the identifier `flow_id#index`.

Axis values merge into Flow `inputs` in this order. Suite `variables` are lowest,
axis values are next, and CLI inputs are highest.

`variables` are base Flow inputs. Axis values or CLI inputs override them.
`environment` applies to the runner process and inherited subprocesses for the
suite run. It is restored afterwards.

`--flow`/`--tag`/`--flow-suite` filters apply to selected Flows before
expansion. Test-plan runs apply filters to their selected plan flows. Filters
apply before axes expansion. Setup and teardown still run for a filtered suite.

`defaults` fills a missing `run.provider`/`run.timeout_s` and merges `target`.
Flow target keys win. A reusable Flow without a `run` block can be selected
directly by a suite when `defaults.provider` is set. Without that fallback, the
suite rejects it before execution.

### Lifecycle and modifiers

Setup Flows run in order, once, before selected Flows. Teardown Flows run once
afterwards, even when setup or a selected Flow fails. Every executed Flow,
including setup and teardown, gets its own provider session and artifact
directory.

If a setup Flow does not pass, the remaining setup Flows stop. Selected Flows
are recorded as skipped with reason `setup failed`. Teardown still runs.
Setup and teardown run once around all expanded cases.

`skip`/`xfail`/`quarantine` patterns match either the Flow id or the expanded
cell id. Modifier precedence is skip, then xfail, then quarantine.

- Skipped Flows do not run.
- An xfail failure becomes `xfailed` (exit 0).
- An xpass becomes `xpassed` (exit 1).
- A quarantined failure becomes `quarantined` (exit 0).
- A quarantined failure preserves the original flow outcome.

`flowwright suite --repeat N` retries failed cases up to N times. It marks a
case that only passes on a later attempt as `flaky`. `--flake-budget RATIO`
turns a flake rate above the budget into exit code 1. It records `repeat`,
`flake_budget`, `flake_rate`, per-entry `attempts` and totals.

### Summary

The suite summary records top-level `axes`. Each axis entry carries
`id`/`index`/`axis_values`. Reports render the same cell id and `inputs`/axis
values.

`flowwright suite` writes `summary.json` with entry rows. Entry rows include
role, effective status/exit code, original flow status, tags, cleanup/failure
fields and artifacts. The command returns the maximum effective entry exit
code.

### Metadata filters and API compatibility

`suite` and `catalog` accept flow metadata filters:

- `--flow GLOB` matches the Flow id.
- `--tag TAG` is repeatable; all listed tags are required.
- `--flow-suite GLOB` matches the Flow `suite` field. `--suite GLOB` is an
  alias on `catalog`.

`catalog` derives its flow rows and coverage from the filtered Flows. Displayed
rows and coverage agree. It lists workspace suites with selected Flows,
lifecycle Flows and modifiers.

Test-plan collections and results use `/api/collections`, `/api/test-plans` and
`/api/test-plans/<run>`. The console exposes `/api/suites`. It shows
suite/tag/requirement pills and metadata in flow detail, filters flow search on
them, and summarizes declared suites on its overview. See [console.md](console.md).

## Reports and CI annotations

`run`, `replay` and `suite` accept `--report-dir DIR`. It
writes `junit.xml`, `summary.md`, `summary.html` and `annotations.txt` after the
command. stdout keeps its normal JSON payload.

`flowwright report PATH` renders the same outputs later. `PATH` can be a run
evidence directory, a suite summary JSON, or its directory.

- `--junit FILE`, `--markdown FILE`, `--html FILE` and `--report-dir DIR` write
  files.
- `--annotations github` prints GitHub Actions workflow commands to stdout.
- With no output option, the command prints the Markdown summary.
- `--workspace FILE` selects a custom redaction policy.
- The report command's exit code mirrors the input verdict.

JUnit groups cases by provider or suite role. `failed`/`xpassed` become
`<failure>`. `error` becomes `<error>`. `skipped`/`xfailed`/`quarantined` become
`<skipped>`. Durations come from trace timestamps or recorded row timings.

Markdown and HTML include totals, inputs, error category/message, cleanup and
soft failures, failure capture, per-context close/capture/artifact paths, and
artifact paths. HTML is a self-contained escaped page.

GitHub annotations emit `::error` for failures/errors and `::warning` for flaky
passes. They escape `%`, newlines, `:` and `,`. All report output passes through
the workspace redactor.
