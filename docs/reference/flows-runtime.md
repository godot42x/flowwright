[English](flows-runtime.md) | [中文](flows-runtime.zh-CN.md) · [README](../../README.md)

# Flows and Runtime Reference

This page documents Step IR, orchestration, descriptions, runtime, expressions,
assertions, retry, `wait` and schema subsets. See [hosting.md](hosting.md) and
[invariants.md](../invariants.md).

## Step IR and orchestration primitives

A step is a tagged node. `kind` names its payload key. The kinds are `call`, `select`,
`if`, `foreach`, `parallel`, `call_flow`, `wait`, `let`, `expect` and `await`. An optional
`id` anchors the node in traces, failure context, evidence and graph rows.

Modifiers (`assert`, `retry`, `timeout_s`, `continue_on_failure`, `finally`, `evidence`,
`screenshot`) are runner-level semantics and work for any provider. Legacy Steps without `kind` remain readable. `fmt` writes the canonical
form with explicit `kind` and `id`.

### Step nodes

- `assert` accepts the legacy single-check object or `checks: [...]`. Each check may set
  its own `message`/`soft`. Failures name the failing check index.
- `expect` nodes run assertion checks without calling an Action.
- `let` nodes bind an evaluated expression or literal:
  `{"kind": "let", "let": "x", "value": "${a + 1}"}`.
- `parallel` branches may be objects `{"id", "steps", "outputs": [{"from", "to"}]}`.
  The runner joins branch outputs after all branches succeed. List branches remain
  valid.
- `call_flow` accepts canonical `outputs: [{"from": "childOutput", "to": "parentVar"}]`
  and the legacy object map. Reusable Flows may declare local `finally` cleanup. It runs
  on return or failure. Lint checks member access against declared output schemas
  (`FLOW-034`).
- `wait` polls a read-only/idempotent Action. See [Wait](#wait).
- `await` waits for a provider event:
  `{"kind": "await", "await": {"event", "filter", "timeout_s", "bind", "fallback"}}`.
  Providers opt in with `supports_events = True` and `await_event(session, EventRequest)`.
  Without events, a polling `fallback` (`call`, `args`, `until`, optional poll/backoff
  settings) reuses `wait` semantics. Lint reports `FLOW-043` for an event-only `await`
  against a provider that does not declare `events`.

### Node-level modifiers

- Node-level `finally` runs after the node and its retries, whether the node passed or
  failed.
- `continue_on_failure: true` records a `continued_failures` entry and continues. The
  runner never continues on timeouts. Final verdicts report the highest category seen.

### Evidence annotations

`evidence` annotations apply to steps or Flows. Fields are `name`, `label`, `role`,
`when` (`success`/`failure`/`always`), `state`, `capture`, `bind` and `provider`.

- The runner writes `<name>.flowwright-state.json` into artifacts.
- It registers it in `artifact_index` as `<name>.flowwright-state` with the step id.
- `capture` may call an Action. `bind` saves the capture result into the Flow environment.
  Without a capture, `bind` saves the state document.
- `provider: true` uses the optional `capture_evidence(session, EvidenceRequest)` hook
  (`supports_evidence = True`).
- Runner state recording never requires provider support.

### Screenshot annotations

`screenshot` annotations apply to any step. Fields are `name`, `label`, `role`, `when`
(`success`/`failure`/`always`, default `always`) and `full_page`.

- The runner captures a PNG at the step boundary.
- The runner registers it in manifest `artifact_index` with `pointer`, `step_id`, `role`
  and `label`.
- The trace records a `screenshot` event with dimensions when available.
- `name` defaults to the step `id` or a pointer-derived name such as `steps-1`. Lists
  append `-2`, `-3`, and so on.
- Providers opt in with `supports_screenshots = True` and
  `capture_screenshot(session, ScreenshotRequest)`. Write the image to `request.path`,
  or return bytes, a path, or a metadata mapping.
- Failure captures run before `failure` evidence and never mask the original error.
- Browser and cua extensions implement the hook. GhostTown maps it to live PIE
  screenshots.
- Action-level screenshots (`browser.screenshot`, `cua.state`, `cua.wait`,
  `cua.desktop_state`, `ghosttown.pie.screenshot`) also call
  `ActionContext.record_artifact`, so they appear in the same index.

### Action descriptions and metadata

`ActionSpec.description` (snapshot `description`) documents each Action. Accept a string
or a locale map such as `{"zh-CN": "读取数据", "en": "Read data"}`. `lint` emits `FLOW-046`
when a referenced Action snapshot has no non-blank text in any locale. The commit hook
covers this rule too. Workspace `localization.required_locales` requires each listed
locale (`FLOW-047`); `snapshot` and `catalog --localization --check` enforce it. The
console Actions view shows the active-language description and searches every locale.

Localized titles and descriptions:

- Fields: Flow `title`/`description`, step/branch `description`, suite
  `title`/`description` and Action `description`.
- Each field accepts a plain string or a language-tag map, e.g.
  `{"zh-CN": "...", "en": "..."}`. `default` is also accepted.
- Resolution order: active language, base language (`zh` matches `zh-CN`, `en-US` matches
  `en`), `default`, first non-blank value.
- Workspace `localization.required_locales` requires its locales and Flow/suite
  `title`/`description` (`FLOW-047`); `catalog --localization --check` audits the
  workspace.
- The console resolves values in JavaScript for English/中文. This includes the
  language toggle and `?lang=zh|en`.
- `fmt`, `catalog --graph`, `lint` (`FLOW-035`, `FLOW-046`, `FLOW-047`) and `flow_hash`
  keep the localized map intact.

`ActionSpec.metadata` (snapshot `metadata`) drives generic lint rules:

| Metadata field | Rule |
| --- | --- |
| `dynamic_args` | Required `${...}` expressions. |
| `optional_dynamic_args` | Optional `${...}` expressions. |
| `paired_args` | Emits `FLOW-044`. |
| `forbidden`, `forbidden_arg_substrings` | Emit `FLOW-045`. |

### Suite declarations

Suites also support explicit `cases` (`flow`, `id`, `variables`, `inputs`),
`axis_mode: "zip"` for synchronized axes, `sample: {"size", "seed"}` for deterministic
subset expansion, and `groups` (`flows`, `setup`/`teardown`, `variables`, `environment`).

## Step descriptions

Every step declares a `description` string in both JSON and YAML. Use it to state what
the step does, why it exists, and what outcome the following assertion expects.
`assert.message` remains the precise failure explanation. `description` belongs to the
IR:

- `fmt` emits it first in each step.
- `catalog --graph` carries it on the step node.
- The console renders it under the step.

`FLOW-035` reports every step whose `description` is missing, non-string, or blank.
This includes nested `then`/`else`/`steps`/`parallel.branches`. Enable it with
`flowwright lint --require-step-descriptions`. Workspace `localization.required_locales`
adds `FLOW-047`; `lint --staged` applies both.

The pre-commit `flow-step-descriptions` row lint-checks staged blobs of newly added or
edited workspace Flows under workspace roots with this rule enabled. Untouched legacy
Flows are outside the row's diff. The row does not description-lint them or ask for
backfill. Pure renames are skipped. Editing a Flow brings its whole file under
`FLOW-035`. Add descriptions for its steps in the same change. Top-level `finally` steps
follow the same description rule.

The core CLI provides `flowwright lint --staged`. It accepts `--workspace FILE`;
the default is `flowwright.workspace.json` at the git top-level. It discovers staged
Flow blobs with git and filters to workspace roots. It runs the same lint, including
provider capability and descriptor target metadata. It never imports project Action code.

Example:

```sh
# .githooks/pre-commit
flowwright lint --staged --workspace flowwright.workspace.json || exit 1
```

Exit codes: 0 for no relevant staged Flows or a clean lint, 1 for diagnostics, 2 for
git/workspace/usage failures.

## Runtime lifecycle

`FlowRunner` owns the provider lifecycle and executes the Step AST against an injected
`ActionRegistry`. The test double lives in `fake.py`:

```python
from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.runner import FlowRunner

runner = FlowRunner(
    FakeActionRegistry(),
    {"fake": FakeProvider()},
    flows={"login": reusable_flow_document},
)
result = runner.run(flow_document)
assert result.passed, result.error
```

`result.trace` is an in-memory event tuple. `result.exit_code` is 0 for pass, 1 for
assertion failure, 2 for environment/infrastructure errors.

`flowwright run` executes a Flow with the provider named by its `run` block. It writes
`manifest.json`, `trace.jsonl` and `outcome.json` under the artifact root. The manifest
carries `flow_hash` (normalized AST + referenced Flows + registry version) and
`registry_hash`. Action evidence (screenshots, census JSON, image summaries) lands in the
same run directory.

A failed run writes `failure-bundle.json` (`flowwright.failure-bundle/v1`). It holds the
verdict, `failure_capture`, `soft_failures`, trace truncation metadata and the artifact
listing.

Actions register named evidence with `ActionContext.record_artifact(name, path, role=...,
label=...)`. The runner verifies that the file stays inside the artifacts directory. It
records size, SHA-256, `role`, `label`, `context` and `pointer`. The collected entries are
written to `manifest.json` as `artifact_index` and repeated in `failure-bundle.json`.
`capture_failure` may return a structured `artifacts` list with relative paths. The
runner hashes and merges those files into the same index after path-containment checks.

Redaction and retention apply uniformly to evidence, recordings, OTel documents,
suite summaries, provider/action logs and console reads. Structured mappings are
redacted by sensitive key. Strings are redacted by text patterns. The console re-redacts
files on read, even for older runs written before the policy existed. Artifact policies
live in the workspace `redaction`/`evidence` blocks. Provider failure capture receives
the active redactor and log byte limit through `FailureContext`.

### Cleanup, failure capture and lifecycle hooks

A runnable Flow may declare top-level `finally` steps. They run after the main sequence
attempt, whether it passed or failed. They use the same environment and run before
`provider.close`. A cleanup failure is recorded as `cleanup_error`/`cleanup_category`. It
does not replace an earlier failure. Reusable Flows cannot declare `finally` (`FLOW-036`).

Providers may implement the optional `capture_failure(session, failure)` hook. On
failure, the runner invokes it while the session is open, before `finally`. It records a
`provider.capture_failure` trace event and stores a returned metadata mapping as
`failure_capture` in the outcome. Hook errors are traced without masking the Flow error.

Providers may also implement optional warm-session lifecycle hooks:

- `prepare(session, run)` runs once after `open` and before the first Flow step. It resets
  an adopted or warm host to a known starting state. An exception fails the run before
  any step executes.
- `session_report(session)` supplies provider-owned metadata. Examples are reused vs
  launched, endpoint/pid, ownership and keep-alive/idle information. The runner records
  it in the `provider.session` trace event and the context outcome.

Providers without these hooks keep previous behavior. Project providers implement
these hooks for their resources. `abort` stops an owned process tree or session.
`capture_failure` writes bounded evidence into the run artifact directory and returns
metadata. `FailureContext` carries the last reached `pointer`, `context`, `action`,
redacted/bounded `args`, `last_result`, error/category, artifact directory, redactor and
log limit. Providers can capture the actual failure moment instead of post-failure state
only. A mocked or custom provider can implement either hook independently.

### Timeouts and cancellation

`run.timeout_s` bounds the whole run. A step's `timeout_s` bounds that step's subtree,
including its retries. The effective deadline is the earliest active budget. Actions
receive:

- `ActionContext.deadline`: a monotonic timestamp.
- `ActionContext.cancel`: a `threading.Event`, also exposed as `cancelled`.
- `remaining_s`.
- `check_active()`.

On deadline expiry or run cancel, the runner sets `cancel`. It calls the
provider's optional `abort(session, reason)` hook once and records a `provider.abort`
trace. It fails with an `ActionTimeout`: status `error`, exit code 2, category `timeout`,
plus one `timeout` trace event. A provider's `abort` hook should terminate the process or
session. An error raised by `abort` is traced without masking the timeout.

When a deadline is active, blocking Actions run on a daemon worker with the remaining
budget. An Action that cannot observe `cancel` or `check_active()` cannot stall the run.
After a timeout or cancellation, `finally` runs under a fresh `cancel` event. It has a
bounded 30-second grace budget, unless a cleanup step declares its own shorter
`timeout_s`.

### Requirements and dangerous Actions

A Flow may declare `run.requirements`: a list of lowercase capability tokens matching
`^[a-z0-9][a-z0-9._:-]*$`. Before `provider.build`, the runner checks each name. It uses
the provider's optional `check_requirement(requirement, run)` hook or the provider's
`capabilities` set. `BaseProvider` satisfies names in `capabilities` and rejects others.
Each check emits a `requirement` trace event. An unmet requirement is an `environment`
error (exit 2) before any provider lifecycle starts. When a workspace provider entry
declares `capabilities`, lint reports `FLOW-037` for requirements outside that set.

A `danger: destructive` Action is refused unless the run passes `--allow-danger <name>`.
Provider-specific target, locking and control-channel rules belong to the adapter.

### Multi-context Flows

A Flow may declare `run.contexts`: an ordered map of named contexts such as `ue`, `web`
or `files`. Each context carries its own `provider`, optional `target` and optional
`requirements`. `run.default_context` picks the default; otherwise the first declared
context is the default. A `call` step selects a context with `context`, else the default context. Legacy `run.provider`/`run.target` remains valid as an implicit
context named `default`.

All contexts resolve providers and requirements before any lifecycle starts. They open
in declaration order and close in reverse order. A provider reused by several contexts
gets an independent session in each. The same provider `run` block also receives
`context` for named contexts.

On failure, `capture_failure` runs for every opened context before `finally`. Named
evidence lives under `artifacts/contexts/<name>/`. Timeout and cancel abort every opened
context. For named contexts, the runner checks `call` Actions against the Action's
declared `providers`. Lint rejects unknown context references, invalid targets and
provider-incompatible Actions (`FLOW-039`).

## Expressions

`${...}` interpolation uses a deliberately small CEL-like subset. It never uses `eval`.
It supports `null`/booleans/numbers/strings, variables, member and index access, unary
`not`/`!`/`-`, arithmetic `+ - * / %`, comparisons `== != < <= > >= in`, boolean
`&& || and or`, and functions `size`, `contains`, `startsWith`, `endsWith`, `lower`,
`upper` and `matches`.

A whole-string `${...}` keeps its value type. Mixed strings render interpolated pieces as
text. Unknown variables, missing fields, type-invalid operators and division by zero are
evaluation errors. There is no ternary, lambda, custom-function, method-definition or
arbitrary external call surface.

Lint infers expression types from Flow `inputs`/`outputs` and Action result schemas. It
reports `FLOW-034` when a known type conflicts with the expected position:

| Position | Expected type |
| --- | --- |
| `if`, `select.where`, `retry.when` | Boolean |
| `select.from`, `foreach` | Array |
| Action arguments | Action schema types |
| Flow/`call_flow` inputs/outputs | Declared schemas |
| Assertion predicate `regex` | String |
| Assertion predicate `in_range` | Number |
| Assertion ordering comparisons | Number or string |
| Assertion `contains` | String, array or map |

Unknown schemas and untyped values stay permissive.

## Assertions

Assertions accept `"soft": true`. Failed soft assertions record failed `assert` trace
events, mark the containing step failed, and continue execution. The runner collects them
in `RunResult.soft_failures` (also `outcome.json`/recordings).

If no hard failure occurs, the run ends as an assertion failure with all soft messages
combined. A later hard, cleanup or close failure takes precedence. Soft failures remain
recorded.

## Retry

`retry` accepts:

- `attempts`
- `timeout_s`
- `backoff_ms`
- Optional `on`: a non-empty subset of `assertion`/`environment`/`infrastructure`.
- Optional `when`: a `${...}` boolean over `error.category`, `error.message`, `attempt`,
  the current Flow environment and the failed attempt's binding.

Failures outside `on` or `when` are re-raised immediately unchanged. Matching failures
retry until attempts or timeout is exhausted. `ActionTimeout` is never retried and
cancels the run. A step `timeout_s` bounds the whole retry subtree and caps backoff waits.
Non-retried failures emit a `retry.stop` trace event with the reason (`category`,
`predicate` or `timeout`).

## Wait

A `wait` step polls a read-only/idempotent Action until an expression becomes true:

```json
{
  "wait": {
    "call": "app.job_state",
    "args": {"id": "${job}"},
    "bind": "state",
    "until": "${state.done == true}",
    "timeout_s": 30,
    "poll_ms": 250,
    "max_backoff_ms": 2000,
    "jitter": 0.2,
    "clock": "provider",
    "message": "job finishes"
  }
}
```

`wait` supports fixed or exponentially backed-off polling with deterministic jitter. It
uses wall-clock time or `provider.clock(session)` time. A timeout is an assertion failure.
`wait` keeps the last successful sample bound for diagnostics and `finally`. It records
`wait.start`, `wait.success` and `wait.timeout` trace events.

Actions declare `idempotent` in `ActionSpec` and the snapshot. Lint reports `FLOW-040`
when `retry` or `wait` repeats a non-idempotent `mutate`/`destructive` Action. Polling a
read-only external Action is allowed. A mutating Action must opt in explicitly.

## Schema subset

Inline Action args/result, Flow inputs/outputs and provider descriptor target/options
schemas use the strict draft 2020-12 subset in `schema.py`. The subset accepts
metadata (`$schema`/`$id`/`title`/`description`), local `$ref`/`$defs`
(current-document JSON Pointer only), `type`, `const`, `enum`, `required`,
`properties`, `additionalProperties`, `items` (single schema), `minItems`/`maxItems`,
`uniqueItems`,
`minLength`/`maxLength`, `pattern`, `minimum`/`maximum` with exclusive variants,
`allOf`/`anyOf`/`oneOf`/`not`, and `if`/`then`/`else`.

Keyword value shapes are checked: `type` entries, unique `required`, non-negative bounds
and compiled `pattern` via Python `re`. JSON Schema `format` is an annotation only and is
not supported here.

`validate_subschema` rejects every other keyword instead of silently ignoring it.
Examples are `format`, `patternProperties`, `prefixItems`, `contains`,
`minProperties`/`maxProperties`, `dependentRequired`, `unevaluated*` and remote refs.
Action authors hit this boundary eagerly. `validate_subschema` is called by:

- `ActionRegistry.register`
- Manifest loading and `flowwright snapshot`
- Provider descriptors
- Flow lint

The runner repeats the Flow input/output check before the provider lifecycle and
`call_flow`. Runtime validation never guesses at an unsupported keyword. Shipped schemas remain
standard JSON Schema. Flowwright implements only this subset.
