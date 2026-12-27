# Flowwright

Flowwright is the Flow runner and static validator. A Flow is the only case unit:
a `*.flow.json`, `*.flow.yaml` or `*.flow.yml` document with steps and, when it is
directly runnable, a `run` block. JSON and YAML decode into the same Flow document, so
project capabilities registered as Actions through a manifest snapshot do not care which
source format wrote the Flow; the core does not know the engine, images, logs, UI or
project paths.

Agent start here: [AGENTS.md](AGENTS.md) gives the shortest path and invariants;
[docs/agent-quickstart.md](docs/agent-quickstart.md) gives task recipes for workspace,
provider/Action, Flow, suite, failure evidence, multi-context and host-conflict work.
Current release: 0.4.1 with API 5 ([release notes](docs/release-notes-0.4.1.md);
[API version policy](docs/api-version-policy.md);
[GhostTown handoff checklist](docs/ghosttown-handoff.md); [CHANGELOG.md](CHANGELOG.md)).

The `flowwright` console script (also available as `python -m flowwright`) exposes
`fmt`/`lint`/`hook-step-descriptions`/`actions`/`snapshot`, `catalog`/`coverage`/`graph`,
`run`, `replay`, `matrix`, `suite`, `report`, `adapter-template`, `otel-check`, and
`console`. The standalone package's runtime dependencies are only Python 3.12/3.13 and
PyYAML (building the React Console frontend additionally uses Node/npm as a build-time
tool); project capabilities are registered through workspace-discovered adapters, the
bundled generic contrib Actions, or an optional external extension package.

## Commands

```bash
flowwright fmt --check path/to/flow.flow.json
flowwright fmt path/to/flow.flow.yaml
flowwright lint path/to/flow.flow.json --workspace path/to/flowwright.workspace.json
flowwright lint path/to/flows --workspace path/to/flowwright.workspace.json --json
flowwright hook-step-descriptions --workspace path/to/flowwright.workspace.json
flowwright actions --workspace path/to/flowwright.workspace.json
flowwright snapshot --workspace path/to/flowwright.workspace.json --out path/to/actions.json
flowwright snapshot --workspace path/to/flowwright.workspace.json --out path/to/actions.json --check
flowwright catalog --workspace path/to/flowwright.workspace.json
flowwright coverage --workspace path/to/flowwright.workspace.json
flowwright coverage --check --workspace path/to/flowwright.workspace.json
flowwright graph example.flow --workspace path/to/flowwright.workspace.json
flowwright run example.flow --workspace path/to/flowwright.workspace.json --artifacts artifacts/flowwright
flowwright run example.flow --workspace path/to/flowwright.workspace.json \
  --record artifacts/flowwright/example.recording.json --otel artifacts/flowwright/example.otel.json
flowwright replay artifacts/flowwright/example.recording.json \
  --workspace path/to/flowwright.workspace.json --artifacts artifacts/flowwright-replay
flowwright suite path/to/suite.json --workspace path/to/flowwright.workspace.json \
  --artifacts artifacts/flowwright-suite --report-dir artifacts/flowwright-reports
# legacy matrix compatibility input (same suite plan engine; shard/merge wrapper):
flowwright matrix --workspace path/to/flowwright.workspace.json --matrix path/to/matrix.json \
  --artifacts artifacts/flowwright-matrix --shard 1/2
flowwright matrix --workspace path/to/flowwright.workspace.json --matrix path/to/matrix.json \
  --suite path/to/suite.json --artifacts artifacts/flowwright-matrix
flowwright matrix --merge shard-1.json shard-2.json --out merged.json
flowwright report artifacts/flowwright/<run-dir> --report-dir artifacts/flowwright-reports
flowwright report artifacts/flowwright/<run-dir> --annotations github
flowwright adapter-template path/to/new-adapter --id my-adapter
flowwright otel-check artifacts/flowwright/example.otel.json
flowwright prune --workspace path/to/flowwright.workspace.json --older-than-days 14 --keep 5 --dry-run
flowwright prune --workspace path/to/flowwright.workspace.json --keep 10
flowwright console --workspace path/to/flowwright.workspace.json --port 8765 --open
```

A workspace lists the Flow roots, providers, Action sources and the artifact root:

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
  }
}
```

The Action manifest is a snapshot, not a second registration mechanism. Lint reads it
instead of importing project code, so the static tool and the executor cannot disagree
about what an Action is. `flowwright snapshot` builds the snapshot from the code registry
named by the workspace; the file is committed and a drift check keeps it current.
`providers[].capabilities` and `suites` are optional: capabilities are the provider's
declared requirement vocabulary, and suite paths/globs feed catalog/console suite views.
A provider entry may also reference a `descriptor` (`flowwright.provider/v1`, JSON Schema
in `schemas/provider.schema.json`): a static JSON document with `id`, `capabilities`, the
JSON Schema for `run.target`, optional JSON Schema for factory `options`, and optional
`api_version`/`min_api_version` compatibility declarations (see Adapter API contract).
Workspace loading validates the descriptor, that its `id` matches the entry, that entry
options match its schema and that the API declaration accepts this build; descriptor
capabilities are merged with entry capabilities. Lint
reports `FLOW-038` when a Flow's `run.target` violates the declared provider target schema,
and runtime validates the same target (an `environment` error before provider lifecycle).
The contrib process descriptor ships inside the package at
`flowwright/contrib/process.provider.json`; a workspace points `descriptor` at a copy or
installed path.

Adapter SDK helpers live in `flowwright.sdk`: `check_provider_contract` checks a provider
against its descriptor (required lifecycle methods, capabilities, sample target),
`ProviderConformanceMixin` supplies reusable unittest cases for adapter test suites, and
`flowwright adapter-template DIR --id ID` writes a runnable starter: descriptor, provider,
Action registry, committed `actions.json`, standalone `workspace.json` plus
`workspace.fragment.json`, minimal Flow, smoke suite with an input axis, conformance test
and README. The starter README documents the install → lint → snapshot → run → suite →
report path and the host ownership/external attach/single-instance conflict conventions
(without engine- or debugger-specific cases). Project adapters should run the mixin in
their own tests.

`redaction` and `evidence` are optional evidence policies: omission keeps the built-in
credential redaction (common key names and `Bearer`/`Basic`, `password=...`, URL userinfo
patterns) and no retention/truncation limits. `redaction.enabled: false` turns redaction
off; custom `keys`/`patterns` replace the defaults (a pattern may name the `secret` group
to replace only that span). `evidence.keep_runs` keeps the newest N matching run
directories, `max_trace_events` caps the written trace with a `trace.truncated` marker,
`max_log_bytes` bounds provider/action log excerpts, and `max_value_bytes` spools oversized
redacted trace detail values to `trace-values/<sha256>.json` while leaving a
`{"$artifact", "size", "sha256"}` reference in the trace; bindings and Action behavior are
unchanged, and `manifest.json`/`failure-bundle.json` list the spill files under
`trace_values` with reference counts.

`coverage` is the project-owned coverage policy; Action manifests do not carry waivers
(they may mark an Action `required: true`). `coverage.required` adds Action name/glob
patterns (`fnmatchcase`) on top of manifest `required` Actions. `coverage.waivers` holds
time-bounded entries with `action` (name or glob), `reason`, `owner` and `expires`
(`YYYY-MM-DD`); a matching waiver keeps a required Action out of
`required_uncovered` until its `expires` date has passed. Coverage output includes
`required`, `required_uncovered`, `waived`, `expired_waivers` and `unmatched_required`
(required patterns matching no known Action). `coverage --check` exits 1 when
`required_uncovered`, `expired_waivers` or `unmatched_required` is non-empty and 0
otherwise; without `--check` the command only reports inventory. The console overview
and gaps view surface waived, expired-waiver and unmatched-pattern counts.

## Generic contrib providers and Actions

Flowwright core ships only stdlib generic adapters under `flowwright.contrib`: the local
process provider and Flow-level file/process/http/time/log/image Actions. Third-party
driver bridges live in the separate `flowwright-extensions` package described under
"External extension packages"; they are not imported or registered by core.

- Provider `process` (`flowwright.contrib.process_provider`, descriptor
  `flowwright/contrib/process.provider.json`): target requires `command` (string or string
  list) with optional `args`, `cwd`, `env` and `stop_grace_s`. It starts one process with
  `stdin=DEVNULL`, captures combined stdout/stderr to a temporary log, exposes wait/signal/
  log helpers, stops the process group on `close`/`abort`, and `capture_failure` writes a
  redacted/truncated `failure.log` excerpt.
- Action registry `flowwright.contrib.registry` (`create_registry`, version
  `flowwright-contrib-5`) registers only the generic Actions below:
  - `file.*`: `file.exists` (report), `file.read_text`, `file.read_json`,
    `file.write_text` (guarded), `file.glob`, `file.assert_contains`; relative paths
    resolve from the process working directory, while `heatmap` outputs under artifacts.
  - `process.*`: `process.exit_code`, `process.wait` (bounded timeout + cancel/deadline),
    `process.signal`, `process.log_text`, `process.log_contains` (literal or regex,
    optional wait).
  - `http.*`: `http.request` and `http.assert_status` via `urllib` (status, lower-case
    headers, text body and parsed JSON; 4xx/5xx return as results unless asserted).
  - `time.*`: `time.sleep` (cooperative with cancel/deadline) and `time.now`.
  - `log.*`: `log.count`, `log.tail`, `log.assert_contains` over text files.
  - `image.assert_baseline`: stdlib PNG (8-bit, non-interlaced grayscale/RGB/RGBA)
    comparison with `max_ratio`/`max_delta` budgets, exact-by-default, and optional
    `heatmap` output under the run artifacts.

A workspace can use them without importing project code:

```json
{
  "actions": [{
    "manifest": "flowwright.actions.json",
    "module": "flowwright.contrib.registry",
    "factory": "create_registry"
  }],
  "providers": [{
    "id": "process",
    "descriptor": "path/to/process.provider.json",
    "module": "flowwright.contrib.process_provider",
    "factory": "create_provider"
  }]
}
```

Generate the Action manifest with `flowwright snapshot --workspace ... --source
flowwright.contrib.registry --out flowwright.actions.json`. Copy the shipped process
descriptor next to the workspace or point `descriptor` at the packaged file.

## External extension packages

Driver-specific bridges belong to the optional `flowwright-extensions` package in
`extensions/`, outside the core `flowwright` wheel, default Action registry and
documentation of core dependencies. Flowwright core only defines the Provider/Action
contracts and static extension manifests; a workspace chooses which extensions to
collect. The default extension directory in a source checkout is the repository's `extensions/`
directory, or a workspace can specify extension descriptor collection rules and paths explicitly.

The shipped package contains:

- `flowwright_extensions.browser`: Playwright `browser` provider and `browser.*` Actions
  (optional `playwright` dependency);
- `flowwright_extensions.cua`: TryCua `cua-driver` `cua` provider and `cua.*` Actions
  (external CLI, no Python dependency);
- `browser.extension.json` / `cua.extension.json` manifests, provider descriptors
  (`browser.provider.json` / `cua.provider.json`) and generated Action snapshots
  (`browser.actions.json` / `cua.actions.json`);
- `pyproject.toml` for the `flowwright-extensions` distribution and its `playwright`
  extra, plus its own tests and wheel check.

A workspace opts in with an `extensions` block. Omitting the block leaves the workspace
unchanged.

```json
"extensions": {
  "paths": ["extensions"],
  "include": ["**/*.extension.json"],
  "exclude": []
}
```

All keys are optional. `paths` entries resolve relative to the workspace file (or may be
absolute); an entry may be a directory or a direct extension manifest file. When `paths`
is omitted, collection uses the default package-adjacent directory
`<flowwright-root>/extensions` (in a source checkout the repository's `extensions/`
directory; installed core falls back to the installed `flowwright_extensions` package
directory). Directory entries are scanned with glob patterns from `include` (default
`["*.extension.json", "**/*.extension.json"]`); matching files whose path relative to the
directory matches any `exclude` pattern are skipped. `paths: []` disables extension
collection explicitly; a missing path or a directory matching no extension descriptors is
a configuration error.

Each extension manifest uses `flowwright.extension/v1` (`schemas/extension.schema.json`):
`id` is unique across collected manifests, optional `root` is the import root relative to
the manifest directory (default `.`), and `providers` / `actions` contain workspace-shaped
entries whose `descriptor` / `manifest` paths resolve relative to the manifest directory.
Extension collection validates manifests, adds each `root` to the import path, resolves
entries, merges providers, descriptors, Action manifests and Action sources into the
workspace (duplicate provider ids and Action names fail), and includes extension Action
sources in `flowwright snapshot` / `load_action_sources`. Lint still reads only static
manifests; provider and Action code is imported only when running or snapshotting a
workspace.

```json
{
  "schema": "flowwright.extension/v1",
  "id": "browser",
  "title": "Playwright browser bridge",
  "root": "../..",
  "providers": [{
    "id": "browser",
    "descriptor": "browser.provider.json",
    "module": "flowwright_extensions.browser.browser_provider",
    "factory": "create_provider"
  }],
  "actions": [{
    "manifest": "browser.actions.json",
    "module": "flowwright_extensions.browser.browser_actions",
    "factory": "create_registry"
  }]
}
```

Install the extension package from the checkout when a workspace uses it:

```bash
python -m pip install "./extensions[playwright]"
python -m playwright install chromium
```

The core distribution does not declare a Playwright extra and its wheel does not contain
the browser/CUA descriptors or Action manifests.

### Playwright browser extension

`flowwright_extensions.browser.browser_provider` (descriptor
`extensions/flowwright_extensions/browser/browser.provider.json`) requires the extension
package's `playwright` extra. Target fields: `base_url` (relative URL base for
`browser.goto`), `browser` (`chromium`/`firefox`/`webkit`, default `chromium`), `channel`,
`headless` (default true), `executable_path`, `args`, `viewport` (`width`/`height`),
`timeout_s` (default 30s action wait), `startup_timeout_s`, and either launch a fresh
browser or set `connect_over_cdp` to attach to an existing Chromium debugging endpoint
(Tauri/Electron/WebView2 or Chrome). `existing_page` (default true) attaches to the first
existing page for CDP; false creates a new context/page. Launch owns its Playwright
context; CDP attach leaves the attached page open and only disconnects on close.

All Playwright sync API calls run on one actor worker thread, so parallel Flow branches
serialize through it and Action deadlines/cancellation become Playwright timeouts.
Playwright wait timeouts raise `AssertionFailure` (retryable as assertions), while a
missing extra, missing browser or crash is an `environment` error. `abort` closes the
owned browser/page; `capture_failure` writes `failure.png` and a redacted/bounded
`failure.json` (URL/title, page errors, console tail) under the run artifacts. Actions
return JSON only and never expose Playwright handle objects; `replay` feeds recorded
answers without starting a browser.

Actions (`browser.*`; each locator action takes exactly one target among `selector`,
`role` with optional `name`/`exact`, `label` with optional `exact`, `text` with optional
`exact`, or `test_id`):

- `browser.goto` (`url`, `wait_until`: `load`/`domcontentloaded`/`networkidle`/`commit`),
  `browser.page_info`
- `browser.wait_for` (`state`: `attached`/`detached`/`visible`/`hidden`), `browser.click`
  (`button`, `click_count`), `browser.fill`, `browser.press` (page or target),
  `browser.hover`, `browser.select_option`
- `browser.text` (`trim`), `browser.attribute` (`attribute`), `browser.count`
- `browser.screenshot` (`path` relative to artifacts, `full_page`), `browser.console`
  (`level`, `limit`), `browser.assert_clean` (`max_console_errors`, `max_page_errors`;
  writes `browser-console.log`)

The extension manifest registers the `browser` provider and `browser.*` Action source in
a workspace with `"extensions": {}` (default checkout directory) or an explicit
`extensions.paths` entry; the extension Action snapshot is committed as
`browser.actions.json` and checked against the registry. Model-driven CUA/computer-use
agent loops are not provider dependencies: their nondeterministic decisions are unsuitable
for gates. Keep committed Flows on deterministic `browser.*`, `cua.*` or app-specific
white-box Actions; `browser` covers web and CDP-exposed WebView surfaces without replacing
app-specific providers.

### cua-driver desktop extension

`flowwright_extensions.cua.cua_provider` (descriptor
`extensions/flowwright_extensions/cua/cua.provider.json`) drives desktop applications
through the external TryCua `cua-driver` CLI and its MCP JSON-RPC tool server. There is no
Python package dependency. The executable is resolved from `run.target.command` (string
or string list), then `FLOWWRIGHT_CUA_COMMAND`, then `cua-driver` on PATH, then
`~/.local/bin/cua-driver` (`cua-driver.exe` on Windows); a missing executable is an
`environment` error.

Target fields: `command`, `env` (extra environment for the daemon and MCP process),
`socket` (explicit daemon socket or named-pipe endpoint), `start_daemon` (default true),
`permissions_gate` (default false), `session` (stable public session label; a
`flowwright-...` id is generated when omitted), `pid` (default process), `window_id`
(default window), `timeout_s` (default per-Action budget, 30s) and `startup_timeout_s`
(default 15s for daemon, MCP initialization and `start_session`).

By default a session owns a private daemon on a per-session socket/pipe under its
temporary directory: `cua-driver serve --socket ... --no-permissions-gate` starts it,
`cua-driver mcp --socket ...` connects to it, and `close` ends the session, closes the
MCP process and stops the owned daemon. A private endpoint keeps sessions isolated from
any daemon the user already runs and avoids the cua-driver permission gate UI; set
`permissions_gate: true` only when that gate is intentionally wanted. With an explicit
`socket` and `start_daemon: false`, the provider attaches to an already-running daemon
(using the default cua-driver endpoint when `socket` is omitted), fails with an
`environment` error when none is running, and never stops an external daemon. OS
permissions still follow the caller's macOS TCC attribution; use `cua.check_permissions`
with `prompt: false` for read-only inspection.

Each provider session keeps one persistent, serialized `cua-driver mcp` child speaking
newline-delimited JSON-RPC (`initialize`, `notifications/initialized`, `tools/call`) on
stdout/stdin, with stderr captured to the session log. Parallel Flow Actions queue behind
one session lock. The session label is automatically sent only to tools whose input schema
accepts `session`. Action deadlines, cancellation and provider `abort` terminate the MCP
process tree, including child processes of an in-flight tool call; the next normal Action
reports the unavailable session, while `capture_failure` and `close` may start a fresh MCP
process to recover evidence and end the daemon session.

Per-Action `pid` and `window_id` overrides switch processes and windows within one Flow;
changing `pid` without naming `window_id` drops the default window. Coordinate desktop
input (`cua.click`, `cua.drag`, `cua.type_text`, `cua.press_key`, `cua.hotkey`,
`cua.scroll`) accepts `scope: desktop` without `pid`/`window_id` or element targeting.
`cua.state` calls `get_window_state`, returns its structured result (including
`snapshot_id`, `elements` and `tree_markdown`), and caches `snapshot_id` per
`(pid, window_id)` so later `element_index` Actions inject it automatically; explicit
`snapshot_id` and `element_token` remain available, and a failed state call forgets the
cached snapshot.

Actions (`cua.*`; all return the cua-driver tool's structured JSON result):

- inspection and session tools: `cua.health_report`, `cua.check_permissions`,
  `cua.list_apps`, `cua.list_windows`, `cua.accessibility_tree`, `cua.screen_size`,
  `cua.desktop_state` (writes a screenshot to `path` or `cua-<step>.png` under artifacts),
  `cua.clipboard_read`, `cua.clipboard_write` (exactly one of `text`, `image_path` or
  `file_path`)
- window/app management: `cua.launch_app` (`bundle_id` or `name`, optional `urls`,
  `additional_arguments`, `creates_new_application_instance`, `webkit_inspector_port`),
  `cua.kill_app` (danger `destructive`, so flows need `--allow-danger`),
  `cua.bring_to_front`, `cua.set_window_frame`, `cua.invoke_menu` (`path` list),
  `cua.move_cursor`
- state and verification: `cua.state` (`query`, `max_elements`, `max_depth`, optional
  `screenshot`/`path`), `cua.wait` (`verify_state` with 1–8 `expect` predicates,
  `timeout_ms` 0–10000, `stable_samples` 1–5, optional `screenshot`/`path`; any status
  other than `satisfied` raises `AssertionFailure`)
- input: `cua.click` (`element_index`/`element_token`/`snapshot_id` or `x`/`y`, `button`,
  `count`, `modifier`, `action`, `delivery_mode`, `from_zoom`, `scope`),
  `cua.double_click`, `cua.right_click`, `cua.drag`, `cua.type_text`, `cua.press_key`,
  `cua.hotkey`, `cua.set_value`, `cua.scroll`

Screenshots are written by cua-driver's `screenshot_out_file` argument for
`get_window_state`/`get_desktop_state`; for `verify_state` the driver extracts the MCP
image content block into the requested artifact path. Both paths validate the PNG and
attach a `screenshot` object with path, dimensions, scale and MIME type. Input Actions are
`external` effects; no model/agent loop is part of the runtime, so committed Flows stay
deterministic `cua.*` Actions that can be recorded, replayed and accumulated as ordinary
Flowwright evidence.

Tool-level `isError` results keep the MCP connection alive and map to Flowwright
categories: codes containing `not_found`, `stale`, `mismatch` or `unsatisfied` (for
example `window_id_not_found`, `stale_snapshot`) are `assertion` failures; `invalid_*`,
`missing_field`, `unknown_field` and unknown-tool errors are `infrastructure`; nested
refusals such as `protected_resource_scope_invalid` and other tool/permission failures are
`environment`. JSON-RPC errors and malformed MCP output are `infrastructure`; terminated
or crashed MCP processes and missing/unreadable screenshots are `environment`.
`capture_failure` writes a redacted, bounded `failure.json` (using the last `pid`/
`window_id` state, or falling back to `get_accessibility_tree`) and `failure.png`, even
after an abort triggers a fresh MCP connection.

The extension manifest registers the `cua` provider and `cua.*` Action source in a
workspace with `"extensions": {}` or an explicit `extensions.paths` entry; the committed
`cua.actions.json` snapshot is checked against the registry. The model/agent loop stays
outside the runtime: committed Flows use deterministic `cua.*` Actions and can be
recorded, replayed and accumulated as ordinary Flowwright evidence.

## Flow source formats

Flow files accept JSON and YAML: `*.flow.json`, `*.flow.yaml`, `*.flow.yml`. Both decode
into the same JSON-compatible document, so schema validation, lint, catalog, runner,
evidence and `flow_hash` are shared; existing JSON Flows need no migration. YAML uses a
strict YAML 1.2 core-style scalar subset: only `true`/`false` are booleans (`yes`, `no`,
`on`, `off` stay strings), dates stay strings, keys must be strings, and duplicate keys
or non-JSON values and tags (`.inf`, `.nan`, `!!timestamp`, `!!binary`, ...) are rejected.
Source syntax errors report line and column as `FLOW-001`. A runnable example is
`tests/fixtures/run/fake.flow.yaml`.

`flowwright fmt` canonicalizes each source in its own format with the same key order;
formatting YAML rewrites the document and does not preserve comments. `FLOW-002` checks
canonical form for both formats. Workspace, matrix, Action manifest snapshots, recordings
and evidence remain JSON.

## Step IR and orchestration primitives

A step is a tagged node: `kind` names its payload key (`call`, `select`, `if`,
`foreach`, `parallel`, `call_flow`, `wait`, `let`, `expect`, `await`), an optional
`id` anchors the node in traces, failure context, evidence and graph rows, and
modifiers (`assert`, `retry`, `timeout_s`, `continue_on_failure`, `finally`,
`evidence`, `screenshot`) are runner-level semantics that work for any provider without
requiring provider support. Legacy Steps without `kind` remain readable; `fmt` writes
the canonical form with explicit `kind`.

- `assert` accepts the legacy single-check object or `checks: [...]`; each check may
  set its own `message`/`soft`, and failures name the failing check index.
- `expect` nodes run assertion checks without calling an Action; `let` nodes bind an
  evaluated expression or literal (`{"kind": "let", "let": "x", "value": "${a + 1}"}`).
- `parallel` branches may be objects `{"id", "steps", "outputs": [{"from", "to"}]}`
  whose outputs are joined into the parent environment after all branches succeed;
  list branches remain valid.
- `call_flow` accepts canonical `outputs: [{"from": "childOutput", "to": "parentVar"}]`
  in addition to the legacy object map, and reusable Flows may declare local `finally`
  cleanup that runs on return or failure. Lint checks member access against declared
  output schemas (`FLOW-034`).
- Node-level `finally` runs after the node (and retries) whether it passed or failed;
  `continue_on_failure: true` records a `continued_failures` entry and continues
  (timeouts are never continued). Final verdicts report the highest category seen.
- `await` waits for a provider event (`{"kind": "await", "await": {"event", "filter",
  "timeout_s", "bind", "fallback"}}`). Providers opt in with `supports_events = True`
  and `await_event(session, EventRequest)`; without events a polling `fallback`
  (`call`, `args`, `until`, optional poll/backoff settings) reuses `wait` semantics.
  Lint reports `FLOW-043` for an event-only `await` against a provider that does not
  declare `events`.
- `evidence` annotations on steps or Flows (`name`, `label`, `role`, `when`
  (`success`/`failure`/`always`), `state`, `capture`, `bind`, `provider`) write a
  `<name>.flowwright-state.json` document into artifacts and register it in
  `artifact_index` as `<name>.flowwright-state` with the step id; `capture` may call an
  Action and `bind` saves the capture result (or the state document when no capture is
  configured) into the Flow environment; `provider: true` uses an optional
  `capture_evidence(session, EvidenceRequest)` hook (`supports_evidence = True`).
  Runner-level state recording never requires provider support.
- `screenshot` annotations on any step (`name`, `label`, `role`, `when`
  (`success`/`failure`/`always`, default `always`), `full_page`) capture a PNG at the
  step boundary and register it in the manifest `artifact_index` with `pointer`,
  `step_id`, `role` and `label`; the trace also records a `screenshot` event with
  dimensions when available. `name` defaults to the step `id` (or a pointer-derived
  name such as `steps-1`) and lists append `-2`, `-3`, ... Providers opt in with
  `supports_screenshots = True` and `capture_screenshot(session, ScreenshotRequest)`:
  write the image to `request.path` (or return bytes/path/a metadata mapping). Failure
  captures are attempted before `failure` evidence and never mask the original error;
  browser and cua extensions implement the hook, and GhostTown maps it to live PIE
  screenshots. Action-level screenshots (`browser.screenshot`, `cua.state`,
  `cua.wait`, `cua.desktop_state`, `ghosttown.pie.screenshot`) also call
  `ActionContext.record_artifact` so they appear in the same index.
- `ActionSpec.description` (snapshot `description`) documents each Action; a string or a
  locale map such as `{"zh-CN": "读取数据", "en": "Read data"}` is accepted. `lint` emits
  `FLOW-046` when a Flow references an Action whose snapshot has no non-blank text in
  any locale, so the commit hook covers it as well. The console Actions view shows the
  description for the active UI language and searches every locale.
- **Localized titles and descriptions.** Flow `title`, Flow `description`, step/branch
  `description`, suite `title`/`description` and Action `description` accept either a
  plain string or an object mapping language tags to strings (for example
  `{"zh-CN": "...", "en": "..."}`; `default` is also accepted). Resolution prefers the
  active language, then its base language (`zh` matches `zh-CN`, `en-US` matches `en`),
  then `default`, then the first non-blank value. The console resolves these values in
  JavaScript for the selected English/中文 language (including the language toggle and
  `?lang=zh|en` deep-link parameter), and `fmt`, `catalog graph`, `lint` (`FLOW-035`,
  `FLOW-046`) and `flow_hash` keep the localized map intact.
- `ActionSpec.metadata` (snapshot `metadata`) drives generic lint rules: `dynamic_args`
  (required `${...}` expressions), `optional_dynamic_args`, `paired_args` (`FLOW-044`),
  and `forbidden` / `forbidden_arg_substrings` (`FLOW-045`).
- Suites can declare explicit `cases` (`flow`, `id`, `variables`, `inputs`),
  `axis_mode: "zip"` for synchronized axes, `sample: {"size", "seed"}` for deterministic
  subset expansion, and `groups` with per-group `flows` patterns, `setup`/`teardown`,
  `variables` and `environment`.

## Step descriptions

Every step declares a `description` string in both JSON and YAML. Use it to say what the
step does, why it exists, and what outcome the following assertion expects;
`assert.message` remains the precise failure explanation. `description` belongs to the
IR: `fmt` emits it first in each step, `catalog graph` carries it on the step node, and
the console renders it under the step.

`FLOW-035` reports every step whose `description` is missing, non-string, or blank,
including nested `then`/`else`/`steps`/`parallel.branches`. Direct lint enables it with
`flowwright lint --require-step-descriptions`. The pre-commit `flow-step-descriptions`
row runs Flow lint on staged newly added or edited workspace Flows (under workspace
roots) from their staged blobs with this rule enabled. Untouched legacy Flows are outside
this row's diff and are not description-linted or asked to backfill descriptions; pure
renames are skipped. Editing a Flow brings its whole file under `FLOW-035`, so add
descriptions for its steps in the same change. Top-level `finally` steps follow the same
description rule.

The generic check ships in the core CLI as `flowwright hook-step-descriptions`
(`--workspace FILE`, `--root DIR`; defaults to `flowwright.workspace.json` at the git
top-level and the current git repository). It discovers staged Flow blobs with git,
filters them to the workspace roots, runs the same lint including provider capability and
descriptor target metadata, and never imports project Action code. Other projects can
install it in their own commit hook without project tooling:

```sh
# .githooks/pre-commit
flowwright hook-step-descriptions --workspace flowwright.workspace.json || exit 1
```

Exit codes are 0 for no relevant staged Flows or a clean lint, 1 for diagnostics and 2 for
git/workspace/usage failures.

## Verification entry points

Flowwright is verified at four levels. Pick the cheapest one that can see the change;
a real-app proof is only needed when the behavior lives outside the fake executor or
contrib providers.

| What changed | Entry | Evidence |
| --- | --- | --- |
| Flow JSON/YAML, bindings, Action manifest | `flowwright lint`, `flowwright snapshot --check` | diagnostics and snapshot drift |
| Framework code (runner, expressions, evidence) | unit tests and `scripts/check_wheel.py` | unittest output and wheel install check |
| Provider or Action behavior | a provider-driven Flow (`flowwright run`) | evidence manifest, trace, outcome, captures |
| Reproduce a failure without the original process | `flowwright replay` | same recorded outcome |
| Multiple inputs | `flowwright suite` with `axes` | suite summary with `axis_values` |
| Sharded legacy matrices | `flowwright matrix` with `--shard` / `--merge` | matrix-compatible summary |
| Trace in external tooling | `--otel FILE`, `flowwright otel-check FILE` | OTLP/JSON |
| Reports/CI annotations | `--report-dir DIR`, `flowwright report PATH` | JUnit/Markdown/HTML/annotations |
| Commit-time step descriptions | `flowwright hook-step-descriptions` | FLOW-035 diagnostics |
| Before landing | package unittest suite plus project gates | one gate result |

Project-specific adapters add their own verification entries; a behavior-level proof
should exercise the user path, not a test-only setter, and should capture the action plus
the resulting state and side effects.

## Runtime (Step 2)

`FlowRunner` owns the provider lifecycle and executes the Step AST against an injected
`ActionRegistry`. The Step 2 test double lives in `fake.py`:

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

`result.trace` is an in-memory tuple of events; `result.exit_code` is 0 for pass, 1 for an
assertion failure and 2 for environment/infrastructure errors.

`flowwright run` executes a Flow with the provider named by its `run` block and writes
`manifest.json`/`trace.jsonl`/`outcome.json` under the artifact root. The manifest carries
`flow_hash` (normalized AST + referenced Flows + registry version) and `registry_hash`.
Action evidence (screenshots, census JSON, image summaries) lands in the same run
directory, so one outcome names everything it was judged on. A failed run also writes
`failure-bundle.json` (`flowwright.failure-bundle/v1`) with the verdict, `failure_capture`,
`soft_failures`, trace truncation metadata and the artifact file listing.
Actions register named evidence with `ActionContext.record_artifact(name, path, role=...,
label=...)`; the runner verifies that the file stays inside the artifacts directory and
records size, SHA-256, `role`, `label`, `context` and `pointer`. The collected entries are
written to `manifest.json` as `artifact_index` (and repeated in `failure-bundle.json`).
`capture_failure` may return a structured `artifacts` list with relative paths; those
files are hashed and merged into the same index after path-containment checks.

Redaction and retention apply uniformly to evidence, recordings, OTel documents, matrix/
suite summaries, provider/action logs and console reads: structured mappings are redacted
by sensitive key, and strings by the text patterns. Console re-redacts files on read even
when an older run wrote them before the policy existed. The artifact policies live in the
workspace `redaction`/`evidence` blocks (see above); provider failure capture receives the
active redactor and log byte limit through `FailureContext`.

A runnable Flow may declare top-level `finally` steps. They run after the main sequence
attempt, whether it passed or failed, with the same environment and before
`provider.close`; a cleanup failure is recorded as `cleanup_error`/`cleanup_category` and
does not replace an earlier failure. Reusable Flows cannot declare `finally` (`FLOW-036`).
Providers may implement the optional `capture_failure(session, failure)` hook; on failure
the runner invokes it while the session is still open (before `finally`), records a
`provider.capture_failure` trace event and stores a returned metadata mapping as
`failure_capture` in the outcome. Hook errors are traced without masking the Flow error.

Providers may also implement optional warm-session lifecycle hooks. `prepare(session,
run)` runs once after `open` and before the first Flow step, so an adopted or warm host
can be reset to a known starting state; an exception fails the run before any step
executes. `session_report(session)` supplies provider-owned metadata (for example reused
vs launched, endpoint/pid, ownership and keep-alive/idle information) that is recorded in
the `provider.session` trace event and the context outcome. Providers without these hooks
keep their previous behavior.

`run.timeout_s` bounds the whole run and a step's `timeout_s` bounds that step's subtree,
including its retries. The effective deadline is the earliest active budget. Actions
receive `ActionContext.deadline` (a monotonic timestamp), `ActionContext.cancel` (a
`threading.Event`, also exposed as `cancelled`), `remaining_s` and `check_active()`.
When a deadline expires or the run is cancelled, the runner sets `cancel`, calls the
provider's optional `abort(session, reason)` hook once (`provider.abort` trace), and fails
with an `ActionTimeout`: status `error`, exit code 2, category `timeout`, plus one `timeout`
trace event. A provider's `abort` hook should terminate the process or session; an error
raised by it is traced without masking the timeout. When a deadline is active, blocking
Actions run on a daemon worker with the remaining budget so an Action that cannot observe
`cancel` or `check_active()` cannot stall the run. After a timeout or cancellation,
`finally` runs under a fresh `cancel` event with a bounded 30-second grace budget (unless
a cleanup step declares its own shorter `timeout_s`).

Project providers implement these hooks for their own resources; `abort` stops an
owned process tree or session, and `capture_failure` writes bounded evidence into the run
artifact directory and returns metadata. `FailureContext` carries the last reached
`pointer`, `context`, `action`, redacted/bounded `args` and `last_result` in addition to
the error/category, artifact directory, redactor and log limit, so providers can capture
the actual failure moment instead of only post-failure state. A mocked or custom provider
can implement either hook independently.

A Flow may declare `run.requirements`, a list of lowercase capability tokens
(`^[a-z0-9][a-z0-9._:-]*$`). Before `provider.build`, the runner checks each name through
the provider's optional `check_requirement(requirement, run)` hook or the provider's
`capabilities` set; `BaseProvider` satisfies names in `capabilities` and rejects others.
Each check emits a `requirement` trace event; an unmet requirement is an `environment`
error (exit 2) before any provider lifecycle starts. When a workspace provider entry
declares `capabilities`, lint reports `FLOW-037` for requirements outside that set. A
`danger: destructive` Action is refused unless the run passes `--allow-danger <name>`;
provider-specific target, locking and control-channel rules belong to the adapter.

A Flow may declare `run.contexts`, an ordered map of named contexts such as `ue`, `web`
or `files`, each carrying its own `provider`, optional `target` and optional
`requirements`; `run.default_context` picks the default (otherwise the first declared).
A `call` step selects a context with `context`, falling back to the default context.
Legacy `run.provider`/`run.target` remains valid as an implicit context named `default`.
All contexts resolve providers and requirements before any lifecycle starts, open in
declaration order, close in reverse order, and a provider reused by several contexts gets
an independent session in each. The same provider `run` block also receives `context`
for named contexts. On failure, `capture_failure` runs for every opened context before
`finally`, with named evidence under `artifacts/contexts/<name>/`; timeout and cancel
abort every opened context. For named contexts, `call` Actions are checked against the
Action's declared `providers`, and lint rejects unknown context references, invalid
targets and provider-incompatible Actions (`FLOW-039`).

## Hosted instances

Providers that start slow hosts (an editor, a game client, a browser) can keep the host
across Flows and across CLI processes through `flowwright.hosting`. A provider implements
`HostDriver` (`start`, `probe`, `stop`, `attach`, and optional `discover`/`detach`) and
opts in when a Flow requests it; `HostManager` stores a JSON registry and a cross-process
file lock in one directory. Records hold the key, a spec fingerprint, pid, driver data,
ownership (`owned` or `external`), timestamps, idle lifetime and the current lease.
`acquire(key, spec=..., fingerprint=...)` reserves a free or expired record, probes a
matching ready host outside the lock, reuses it, or starts a replacement; a mismatched
fingerprint or failed probe replaces the record. Before starting a fresh host it calls
`driver.discover(key, spec)`: a `HostDiscovery(pid, data, adoptable=True)` is adopted as
an external record (`lease.external`/`lease.owned` expose ownership), while
`adoptable=False` raises `HostConflictError` with `key`/`pid`/`reason` and never starts a
duplicate process. External records only call `driver.detach(record)` on
`release(keep_alive=False)`, `stop`, idle/expired `sweep` and replacement; only owned
hosts are terminated through `driver.stop`. `HostLease` renews its lease while the Flow
runs, and `HostManager` also renews a `starting` reservation while `driver.start` blocks,
so a slow host cannot lose its lease before `HostLease` exists. `release(keep_alive=...)`
either leaves the host idle or disposes it; an idle or expired lease is swept by later
operations. `HostManager.stop(key)` disposes one host and refuses an active lease unless
`force=True`. Business reset and page navigation remain
Flow responsibilities; the registry only prevents concurrent clients and keeps hosts
alive between Flows. Before stopping an owned host (explicit stop, release with
`keep_alive=False`, idle/expired sweep or replacement), `HostManager` consults the
optional `HostDriver.pre_stop(record)` guard. A non-empty reason keeps the record with
`keep_reason`; returning `(reason, True)` also sets `keep_permanent` so automatic sweeps
stop retrying, while `HostLease.last_release_reason` exposes why a stop-on-release kept
the host. External hosts are detached and never consult the guard.

`format_lease_owner(...)` / `parse_lease_owner(...)` (both public) build and parse the
lease owner label stored in the registry (`lease_owner`): `cli:pid=<pid>:flow=<flow_id>`
for CLI runs, `console:pid=<worker_pid>:job=<job_id>:flow=<index>/<total>:<flow_id>` for
the active Flow in a serial console batch, `suite:pid=<pid>:job=<suite_id>:flow=<flow_id>`
for suites, and `console:pid=<pid>:manual` for a manual prewarm. A lease is acquired and
released per Flow, so every item of a serial batch gets its own lease; between items the
host stays idle without an active lease.

`host_registry_directory("project", project_root=...)` resolves
`<project_root>/.flowwright/hosts` for workspace-local isolation;
`host_registry_directory("machine", home=...)` resolves
`<home>/.flowwright/hosts` for one user-wide registry shared across checkouts (`explicit`
overrides either). `HostManager.for_scope(scope, driver, ...)` constructs a manager from
that choice. Keys in a shared machine or multi-workspace registry must be derived from
canonical resource identity (normalized absolute project/path, data profile or port),
not from checkout-relative or process-local names.

```python
from flowwright.hosting import HostManager

manager = HostManager.for_scope("project", my_driver, project_root=project_root)
lease = manager.acquire("editor", spec={"mode": "headless"}, lease_ttl_s=120)
try:
    session = lease.session
    ...
finally:
    lease.release(keep_alive=True)  # later Flows reuse the host until idle_ttl_s
```

`flowwright.process_control.terminate_process_id` stops a process launched with
`new_process_group_kwargs` by pid when the original `Popen` handle lives in another CLI
process.

## Record, replay, test plan compatibility, OTel (Step 7)

`run --record FILE` writes a `flowwright.recording/v1` document: every Action call's
evaluated args plus its result or failure category, including `timeout` failures and
cleanup steps. `replay` feeds those answers back to the same Flow with a no-op provider,
so no engine, build or adapter module is needed. The Flow hash and registry hash must
match; a changed Flow, a diverging Action stream or a different verdict is an
infrastructure error, not a pass. Replay reconstructs the recorded close outcome and
`failure_capture`, re-raises a recorded timeout as `ActionTimeout`, and compares
`cleanup_error`/`cleanup_category` as part of the outcome. Multi-context recordings add
`context` to each Action row and a `contexts` list with per-context close and failure
capture; replay restores each context's close/capture by session and fails explicitly
when an Action's context or the context outcomes diverge from the recording.

`run --fault ACTION=CATEGORY[@N]` injects a deterministic failure on one Action
occurrence, for exercising retry and exit classification. `run --otel FILE` writes the
trace as OTLP/JSON; `otel-check FILE` validates ids, parent links, timestamps, status and
attributes without a collector. `timeout`, `provider.abort` and `provider.capture_failure`
appear as span events (with `flow.reason` / `flow.failure_capture` attributes) on the
active step or flow span, whose status is `error`.

Suite `axes` is the primary way to expand one Flow plan over inputs (see Suites). A legacy
matrix document (`flowwright.matrix/v1`) remains accepted by `flowwright matrix` as a
compatibility input: it is expanded into the same suite cases and delegated to the same
plan engine, so setup/teardown, skip/xfail/quarantine, defaults, variables, environment,
evidence layout, contexts and reports behave identically to a suite. The matrix wrapper
adds only the legacy v1 summary shape plus shard/merge/repeat/flake-budget: each cell gets
its own evidence directory; cell rows and attempt rows carry `error_category`,
`cleanup_error`, `cleanup_category` and `failure_capture` in addition to the evidence
`outcome.json`. `--shard I/N` selects cells by their stable index; `--repeat N` marks a
cell that only passes on a later attempt as flaky, and `--flake-budget R` turns a flake
rate above the budget into exit 1. `matrix --merge` recombines shard summaries and rejects
duplicate cells or summaries from another matrix. Python callers can run the same legacy
input through `flowwright.matrix.execute_matrix(..., on_cell=callback)`; the callback sees
`"start"` before each cell and `"end"` with the result row after it, which lets a project
runner add its own per-cell policy (such as desktop notices) without copying the loop.
Prefer suites with `axes` for new plans; keep matrix only where shard/merge or the legacy
summary schema is still consumed.

## Suites

A suite (`flowwright.suite/v1`) is a standalone JSON document that selects runnable
Flows and declares suite-level configuration and lifecycle:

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

Flow documents may carry `suite` and `tags` metadata for selection. `flows` is a list of
Flow-id glob patterns; `exclude` removes matches; `flow_suite` matches the Flow `suite`
field; `flow_tags` requires every listed tag. Every selected Flow and every setup or
teardown match must be runnable, and an include pattern that matches nothing is an
error. An optional `axes` list (`{"name": ..., "values": [...]}`) expands every selected
Flow through the stable Cartesian product of axis values into cases identified by
`flow_id#index`; axis values merge into Flow `inputs` (suite variables < axis values <
CLI inputs). Setup and teardown run once around all expanded cases, setup failure skips
every remaining case while teardown still runs, and `skip`/`xfail`/`quarantine` patterns
match either the Flow id or the expanded cell id. The summary records top-level `axes`
and each axis entry carries `id`/`index`/`axis_values`; reports render the same cell id
and `inputs`/axis values. `--flow`/`--tag`/`--flow-suite` filters apply to selected Flows
before expansion. `defaults` fills a missing `run.provider`/`run.timeout_s` and merges `target`
(Flow target keys win). A reusable Flow without a `run` block can therefore be selected
directly by a suite when `defaults.provider` is set; without that fallback it is rejected
before execution. `flowwright suite --repeat N` retries failed cases up to N times and
marks a case that only passes on a later attempt as `flaky`; `--flake-budget RATIO` turns a
flake rate above the budget into exit code 1 while recording `repeat`, `flake_budget`,
`flake_rate`, per-entry `attempts` and totals. `variables` are base Flow inputs overridden
by axis values or CLI inputs; `environment` is applied to the runner process (and
inherited subprocesses) for the suite run and restored afterwards.

Setup Flows run in order once before selected Flows; teardown Flows run once afterwards
even when setup or a selected Flow fails. Every executed Flow, including setup and
teardown, gets its own provider session and artifact directory. If a setup Flow does not
pass, the remaining setup Flows stop, selected Flows are recorded as skipped with reason
`setup failed`, and teardown still runs. Modifier precedence is skip, then xfail, then
quarantine: skipped Flows do not run; an xfail failure becomes `xfailed` (exit 0) while an
xpass becomes `xpassed` (exit 1); a quarantined failure becomes `quarantined` (exit 0) with
the original flow outcome preserved. `flowwright suite` writes `summary.json` with entry
rows (role, effective status/exit code, original flow status, tags, cleanup/failure fields,
artifacts) and returns the maximum effective entry exit code.

A legacy matrix document references a suite via its `"suite"` field (relative to the
matrix file) or CLI `--suite FILE`. The unified plan engine intersects that suite's
selected Flows with the matrix `flows` list (preserving matrix order), takes axes from the
matrix when it declares `axes` and otherwise from the suite, and applies the suite's
setup/teardown, skip/xfail/quarantine, defaults, variables and environment to every
expanded cell. Only the shard/merge/repeat/flake-budget wrapper and legacy summary/cell
shape remain specific to `matrix`; there is no separate matrix lifecycle. To migrate an
existing matrix document, move its `flows` and `axes` into a `flowwright.suite/v1`
document (alongside the referenced suite's lifecycle and defaults), run it with
`flowwright suite`, and keep `flowwright matrix` only for compatibility consumers.

`suite`, legacy `matrix`, `catalog`/`inventory` and `coverage` accept flow metadata
filters: `--flow GLOB` (Flow id), `--tag TAG` (repeatable, all required), and
`--flow-suite GLOB` (`--suite GLOB` alias on catalog/coverage) for the Flow `suite` field.
Test-plan runs (suite, and the legacy matrix compatibility wrapper) apply them to their
selected plan flows (setup/teardown still run for a filtered suite; filters apply before
axes expansion); `catalog` and `coverage` derive their flow rows and coverage from the
filtered Flows so displayed rows and coverage agree. `catalog` lists workspace suites with
selected Flows, lifecycle Flows and modifiers; the console exposes `/api/suites`, shows
suite/tag/requirement pills and metadata in flow detail, filters flow search on them, and
summarizes declared suites on its overview. Test-plan collections and results use
`/api/collections`, `/api/test-plans` and `/api/test-plans/<run>`; legacy matrix inputs are
still discovered as test plans with `legacy_matrix: true` and remain runnable. The older
`/api/matrices` and `/api/suite-results` endpoints stay as compatibility views.

## Reports and CI annotations

`run`, `replay`, legacy `matrix` and `suite` accept `--report-dir DIR`, which writes
`junit.xml`, `summary.md`, `summary.html` and `annotations.txt` after the command while
stdout keeps its normal JSON payload. `flowwright report PATH` renders the same outputs
later from a run evidence directory or a test-plan summary JSON (suite, or legacy matrix
compatibility summary) or its directory; `--junit FILE`, `--markdown FILE`, `--html FILE` and `--report-dir DIR` write
files, `--annotations github` prints GitHub Actions workflow commands to stdout, and with
no output option it prints the Markdown summary. The report command's exit code mirrors
the input verdict. `--workspace FILE` selects a custom redaction policy.

JUnit groups cases by provider or suite role: `failed`/`xpassed` become `<failure>`,
`error` becomes `<error>`, and `skipped`/`xfailed`/`quarantined` become `<skipped>`;
durations come from trace timestamps or recorded row timings. Markdown and HTML include
totals, inputs, error category/message, cleanup and soft failures, failure capture,
per-context close/capture/artifact paths, and artifact paths; HTML is a self-contained
escaped page. GitHub annotations emit `::error`
for failures/errors and `::warning` for flaky passes, with `%`, newlines, `:` and `,`
escaped. All report output passes through the workspace redactor.

## Console

`flowwright console` serves a local single-page workbench: Flows and their static graph,
the Action snapshot, every evidence run under `artifact_root` (manifest/outcome, trace
events, screenshots and other files), and a human-triggered execution view. The browser
UI is a React + TypeScript + Vite app in `web/`, built into `web/dist/` and served by the
Python server; build it before starting the console with
`cd web && npm ci && npm run build`. Node/npm are build-time tools only — the running
console needs neither Node nor any CDN, and the server itself uses only the standard
library (Flow YAML decoding uses PyYAML). It binds loopback by default and refuses paths
outside a run directory.

The workbench is split into four top-level modes: Explore (preview Flows, groups and
graphs), Run (select and monitor a batch), History (runs and test plan results) and
Actions (the Action registry snapshot). Explore shows total Flow, test-plan, tag and run
counts, then a filterable TreeView beside the selected Flow's preview. Test plans come
from workspace-declared suites plus `suites/` directories under the workspace roots and
path, discovered as `*.suite.json` and legacy `*.matrix.json` (`/api/collections`, where
legacy matrix entries are unified as plans with `legacy_matrix: true`); tags, collection membership, runnable-only, selected-only and
text filters combine. Collections use a compact select instead of wrapping chip rows,
empty tag groups are omitted, and tree rows are dense single-line entries with small
indentation. Grouping supports dot-separated Flow id namespace, tag and collection;
every group with children or direct Flows can collapse, checkboxes are tri-state
(selecting all selectable descendants, indeterminate ancestors), toolbar actions select
shown, invert shown or clear, and reusable Flows are shown in a separate
`Reusable flows (not directly runnable)` section without run checkboxes and with their
callers (`Called by: ...`) while remaining previewable. The preview shows a
Flow's top-down graph, steps, details, raw document, quick batch selection and a
single-Flow Run button. The graph layout consumes sequential `next`, `branch`, `finally`
and `call_flow` edges instead of a root fan-out; each node shows a readable headline
(step description, assertion message fallback, or action), the actual call signature
with an argument summary (`action(key=value, ...)`), and its pointer/bind, with the full
text in a tooltip and repeated in the step list. Named-context Flows show their contexts
in preview badges/details, and graph and step rows label each step's context.

The Run mode has explicit selection, live and completed phases. A person selects
runnable Flows in the same filtered tree, reviews the serial queue, explicitly approves
destructive Actions when needed, and starts one batch. While running, the live view
shows the current Flow, its call path through reused Flows, a phase strip with total Flow
elapsed, current-phase elapsed and time since the last trace event (with a stalled
warning when no new event arrives for 8 seconds), the active step's localized description,
pointer/context/action/elapsed time, a step timeline, a per-Flow progress summary and
recent trace events. Parallel active steps and per-Flow batch state remain visible, and
a Stop control cancels the batch. Each Flow runs in a server-managed worker subprocess
(`python -m flowwright.console.worker`) that loads the workspace with the
Flowwright runtime library, streams redacted trace events over stdout JSONL, and writes
normal evidence under `artifact_root`. The server consumes those messages to build
per-item progress snapshots (resolving pointers against workspace Flow metadata,
including `/flows/<id>/steps/...` pointers emitted by `call_flow`) and exposes them
through `GET /api/executions` / `GET /api/executions/<id>`; cancel terminates the worker
process tree. The console process never imports project provider modules and remains the
long-running authority for queue, job, progress and cancellation state. The Instances
view (`?view=instances`) shows registered and discovered hosts across workspace providers.
`GET /api/instances` merges HostManager's file registry (including stale records and
owner metadata, never lease tokens) with a provider snapshot produced by a subprocess
(`python -m flowwright.console.instance_worker`) loading workspace providers, so the
console process itself still never imports project code. Workspace providers can
implement optional `instances_snapshot()`, `instances_start(*, key=None, spec=None)`,
`instances_stop(key, *, force=False)` and `instances_sweep()` hooks; the view exposes
launch/prewarm, adopt discovered external instances, stop/detach and sweep-idle controls
through `POST /api/instances/start`, `POST /api/instances/stop` and
`POST /api/instances/sweep` (JSON body, loopback-only; `HostBusyError` and
`HostConflictError` return 409). External instances are detach-only and owned stops go
through `HostDriver.pre_stop`; the bundled Unreal adapter implements these hooks for UE
Editor hosts, and browser/packaged-game providers can opt in with the same contract and a
`HostDriver`. Lease owner labels include origin, PID and Flow identity (for example
`console:pid=4321:job=<job_id>:flow=2/5:<flow_id>`); because leases are per Flow, the UI
shows the current worker PID, batch job id, queue position and Flow id. `POST /api/executions` (JSON body `flows` plus optional `approvals`)
validates against the workspace inventory and allows only one active batch;
`POST /api/executions/<id>/cancel` stops the running child and cancels pending items.
Mutating endpoints require a loopback client, `Content-Type: application/json`, bounded
JSON bodies and explicit destructive approvals; execution is unavailable without an
`artifact_root`. History presents Runs, Test plan results and Cleanup in separate
tabs with detail and compare pages. Cleanup calls `GET /api/history` and
`POST /api/history/prune` (JSON body `older_than_days`, `keep`, optional `kinds`,
`dry_run`): it previews matching run/suite/matrix result directories under
`artifact_root`, then deletes them only after confirmation; the same logic is exposed
as `flowwright prune` (`--older-than-days`, `--keep`, `--kind`, `--dry-run`). Actions
groups the registry by Action namespace into collapsible groups (collapsed by default),
with search across names/descriptions/arguments/effects/providers, expand/collapse
all, and compact cards showing each Action's description; multi-family namespaces such
as `rpg` also expose collapsible subgroups. The top-bar Edit link opens the separate
`/editor` prototype; the main console itself has no embedded inline Flow editing. Deep
links (`?flow=ID`, `?run=NAME`, `?view=actions`, `?view=instances`,
`?view=history&tab=cleanup`, `?plan=ID`, `?view=matrix&plan=ID`,
`?view=compare&left=NAME&right=NAME`) open a specific view directly. The topbar exposes a
theme button that cycles System → Light → Dark (persisted in
`flowwright.console.theme`; System follows the OS color scheme) and a language button
that toggles English/中文 (persisted in `flowwright.console.lang`, defaulting to the
browser language). Theme colors are CSS variables on `:root`/`:root[data-theme="light"]`;
React components translate through the shared `ZH` dictionary in
`web/src/i18n/zh.ts`, rerendering the current view and history detail on language
switch. The old single-file `console_assets/app.js` frontend and the temporary `/next`
preview path were removed; only the React build is served at `/`.

A run detail also shows a Screenshots panel grouped from manifest screenshot/image
artifacts (with pointer, step id, context and label, falling back to unindexed image
files), per-context outcome rows (provider, close, failure capture and evidence path)
when contexts are named, includes a context column on trace events, and
exposes a recording when one is stored in the run directory or named by the manifest
inside the workspace, and OTel spans either from an OTel JSON artifact or
derived from the trace (`/api/runs/<name>/otel` returns the full document and structural
validation problems). Matrix summary directories (`/api/matrices`, `/api/matrices/<name>`)
and suite result directories (`/api/suite-results`, `/api/suite-results/<name>`) have
their own tables; nested matrix/suite cell runs can be opened by their directory name.
two runs can be compared via `/api/runs/compare?left=NAME&right=NAME` or the run page's
compare control: verdicts, flow/registry hashes, trace-kind event counts, the first
normalized event difference (timestamps ignored) and artifact file-set/size changes.
All console JSON and text/JSON/JSONL file reads pass through the workspace redactor.

`flowwright catalog` derives coverage, reachability and danger closures from the same
workspace roots; `flowwright graph` emits sequential execution edges (`next`, `branch`,
`finally`, `call_flow`) and step pointers that match the runner's trace (`/steps/0`,
`/steps/3/then/0`, `/steps/4/parallel/branches/0/0`).

## Expressions, assertions, retry and schema subsets

`${...}` interpolation uses a deliberately small CEL-like subset, never `eval`. It
supports `null`/booleans/numbers/strings, variables, member and index access, unary
`not`/`!`/`-`, arithmetic `+ - * / %`, comparisons `== != < <= > >= in`, boolean
`&& || and or`, and the functions `size`, `contains`, `startsWith`, `endsWith`, `lower`,
`upper`, `matches`. A whole-string `${...}` keeps its value type; mixed strings render
interpolated pieces as text. Unknown variables, missing fields, type-invalid operators
and division by zero are evaluation errors. There is no ternary, lambda, custom-function,
method-definition or arbitrary external call surface.

Lint infers expression types from Flow `inputs`/`outputs` and Action result schemas and
reports `FLOW-034` when a known type conflicts with the expected position: `if`,
`select.where` and `retry.when` booleans, `select.from`/`foreach` arrays, Action argument
types, Flow/call_flow input/output schemas, and assertion predicates (`regex` needs a
string, `in_range` a number, ordering comparisons a number or string, `contains` a
string/array/map). Unknown schemas and untyped values stay permissive rather than guessing.

Assertions accept `"soft": true`; failed soft assertions record failed `assert` trace
events, mark the containing step failed, continue execution, and are collected in
`RunResult.soft_failures` (also `outcome.json`/recordings). If no hard failure occurs, the
run ends as an assertion failure with all soft messages combined; a later hard/cleanup/
close failure takes precedence while soft failures remain recorded.

`retry` accepts `attempts`, `timeout_s`, `backoff_ms`, optional `on` (non-empty subset of
`assertion`/`environment`/`infrastructure`) and optional `when` (`${...}` boolean over
`error.category`, `error.message`, `attempt`, the current Flow environment and the failed
attempt's binding). Failures outside `on` or `when` are
re-raised immediately unchanged; matching failures retry until attempts/timeout is
exhausted. `ActionTimeout` is never retried and cancels the run; a step `timeout_s`
bounds the whole retry subtree, capping backoff waits. Non-retried failures emit a
`retry.stop` trace event with the reason (`category`, `predicate`, or `timeout`).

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

`wait` supports fixed or exponentially backed-off polling with deterministic jitter,
wall-clock or `provider.clock(session)` time, timeout as an assertion failure, and keeps
the last successful sample bound for diagnostics/`finally`. It records `wait.start`,
`wait.success` and `wait.timeout` trace events. Actions declare
`idempotent` in `ActionSpec`/the snapshot; lint reports `FLOW-040` when `retry` or `wait`
repeats a non-idempotent `mutate`/`destructive` Action. Polling a read-only external Action
is allowed, while a mutating Action must opt in explicitly.

Inline Action args/result, Flow inputs/outputs and provider descriptor target/options
schemas are validated by the strict draft 2020-12 subset in `schema.py`. The subset
accepts `$schema`/`$id`/`title`/`description` metadata, local `$ref`/`$defs`
(current-document JSON Pointer only; sibling keywords still apply alongside `$ref`),
`type`, `const`, `enum`, `required`, `properties`, `additionalProperties`, `items`
(single schema, not tuple arrays), `minItems`/`maxItems`, `uniqueItems`,
`minLength`/`maxLength`, `pattern`, `minimum`/`maximum` with exclusive variants,
`allOf`/`anyOf`/`oneOf`/`not`, and `if`/`then`/`else`. Keyword value shapes are checked
(`type` entries, unique `required`, non-negative bounds, compiled `pattern` via Python
`re`); JSON Schema `format` is an annotation only and is not supported here.

Every other keyword (`format`, `patternProperties`, `prefixItems`, `contains`,
`minProperties`/`maxProperties`, `dependentRequired`, `unevaluated*`, remote refs, ...)
is rejected by `validate_subschema` instead of silently ignored, and malformed keyword
values are rejected too. Action authors hit this boundary eagerly:
`ActionRegistry.register`, manifest loading/`flowwright snapshot`, provider descriptors
and Flow lint (with the runner repeating the Flow input/output check before the provider
lifecycle and before `call_flow`) all call `validate_subschema`; runtime validation never
guesses at an unsupported keyword. The shipped schemas remain standard JSON Schema
documents and can be validated by a full external validator, but Flowwright itself only
implements this subset.

## Adapter API contract

`flowwright.API_VERSION` (`flowwright.api.API_VERSION`, currently `"5"`) versions the
stable Python surface for project adapters, external extension packages and embedded
project runners. `flowwright.PUBLIC_MODULES` and `flowwright.PUBLIC_SYMBOLS` are the
machine-readable contract; `tests/test_public_api.py` freezes them and proves every
declared symbol imports. Changes to this surface update the API version and contract
test; modules outside the list are implementation details.

Adapters can declare compatibility in provider descriptors and extension manifests with
optional dotted-integer `api_version` (the target/upper API version) and
`min_api_version` (the oldest supported API version): omission keeps older adapters
working; `api_version` alone requires that exact API version; `min_api_version` alone
accepts every newer API version; both declare an inclusive `[min_api_version,
api_version]` range. Workspace loading rejects an incompatible descriptor or extension
with a `ConfigurationError` naming the file, adapter id and required/current version;
`flowwright.api.check_api_compatibility(api_version, min_api_version)` exposes the same
check for adapter tests. A Flowwright API version bump should accompany any public module
or symbol change; the bundled browser/CUA extension manifests declare the current API.

| Group | Public modules and key symbols |
|---|---|
| API compatibility | `flowwright.api.check_api_compatibility`, `flowwright.API_VERSION` |
| Execution entries | `flowwright.matrix.execute_matrix` (legacy matrix compatibility input; `flowwright.cli.execute_matrix` is the alias), `flowwright.cli.main`, `flowwright.cli.execute_suite`, `flowwright.suite.Suite`, `SuiteCase`, `load_suite`, `resolve_suite`, `expand`, `effective_flow`, `merge_inputs`, `modifier_for`, `suite_environment` |
| Action/provider authoring | `flowwright.actions` (`ActionContext`, `ActionRegistry`, `ActionSpec`), `flowwright.provider` (`Provider`, `BaseProvider`, `CloseOutcome`, `FailureContext`), `flowwright.errors`, `flowwright.sdk` (`ProviderConformanceMixin`, `check_provider_contract`), `flowwright.trace` |
| Workspace and static tools | `flowwright.workspace` (`Workspace`, `ActionCatalog`, `load_workspace`, `load_provider`, `load_action_registry`, `load_action_sources`, `DEFAULT_EXTENSION_ROOT`), `flowwright.source`, `flowwright.fmt`, `flowwright.lint`, `flowwright.hooks`, `flowwright.schema`, `flowwright.coverage` |
| Hosted instances | `flowwright.hosting` (`HostManager`, `HostLease`, `HostDriver`, `HostRecord`, `HostEndpoint`, `HostDiscovery`, `HostError`, `HostBusyError`, `HostConflictError`, `host_registry_directory`, `format_lease_owner`, `parse_lease_owner`, ownership/scope constants, `HOSTS_SCHEMA`) |
| Runtime and evidence helpers | `flowwright.runner.FlowRunner`, `flowwright.fake`, `flowwright.artifacts`, `flowwright.redaction`, `flowwright.process_control` (`terminate_process_id`, process-group helpers), `flowwright.image`, `flowwright.web_driver` |

`flowwright.matrix.execute_matrix(workspace, matrix, ..., on_cell=callback)` executes a
legacy matrix document as a suite plan from Python and returns its compatibility summary; the `on_cell` hook gets `"start"` before and
`"end"` with the result row after each cell. `flowwright.cli.execute_matrix` re-exports
the same function object.

## Layout

```text
AGENTS.md         concise agent invariants, commands and traps
docs/             agent-quickstart.md task recipes and setup guidance
flowwright/
  cli.py          fmt / lint / hook-step-descriptions / actions / snapshot / catalog /
                  coverage / graph / run / replay / matrix / suite / report /
                  adapter-template / otel-check / prune / console
  console/        HTTP routing, workspace/history queries, managed execution and
                  instance workers, registry/instance service (provider hooks stay in
                  workspace providers, never imported by the console process)
  console_assets/ editor.html, editor.js, editor.css (prototype editor only; no external assets)
  ../web/         React + TypeScript + Vite Console source (build output web/dist, no runtime Node)
  recording.py    Action-stream recorder, no-engine replayer, outcome checks
  faults.py       deterministic per-Action fault registry
  matrix.py       legacy matrix compatibility input, sharding, summary merge, flake budget
  suite.py        suite/test-plan loader, axes, selection/filters, defaults/env, modifiers
  otel.py         OTLP/JSON exporter and structural validator
  source.py       Flow source discovery and strict JSON/YAML decoding
  fmt.py          canonical JSON/YAML serializer shared with lint's format check
  lint.py         schema, step shape, bindings, Action references, call graph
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
  history.py      artifact result scanning and safe run/suite/matrix pruning
  reports.py      JUnit XML, Markdown, HTML and GitHub annotation renderers
  descriptor.py   provider descriptor loader and target/options schema validation
  sdk.py          adapter contract checks, conformance mixin and template scaffold
  ir.py           canonical Step IR: node kinds, stable ids and output mappings
  image.py        stdlib PNG reader, luminance stats and screenshot diff
  web_driver.py   stdlib Chrome DevTools driver, profiles, metrics and cleanup
  contrib/        process provider + file/process/http/time/log/image generic Actions
  schemas/        flow, actions, workspace, provider, extension, recording, matrix and suite schemas
tests/            unittest suite and fixtures
scripts/          check_boundary.py, check_portability.py, check_wheel.py, check_release.py gates
.github/          CI workflow (Ubuntu/Windows/macOS, Python 3.12/3.13, optional Playwright job)
extensions/       separate flowwright-extensions package (Playwright browser + cua-driver bridges)
  flowwright_extensions/  browser/, cua/, manifest and Action snapshot JSON files
  tests/          extension workspace collection, browser and cua tests
  scripts/        extension wheel check
```

The core package's only mandatory third-party dependency is PyYAML, used to decode YAML
Flow sources. Playwright is an optional extra of the separate `flowwright-extensions`
package and is not needed by Flowwright core.
`schema.py` implements exactly the draft 2020-12 keywords the shipped schemas use. The
schemas themselves remain standard JSON Schema and can be validated by a full
implementation when one is available.

## Cross-platform and stability

Core code uses `pathlib` and `sys.executable` in tests, not POSIX shells. Child process
groups and tree termination live in `flowwright/process_control.py`: POSIX starts a new
session and sends SIGTERM then SIGKILL to the process group; Windows uses
`CREATE_NEW_PROCESS_GROUP` and `taskkill /PID ... /T` (then `/F` when needed) with a
`terminate()` fallback. `web_driver`, the contrib process provider, the external CUA
extension and downstream GUI/Web providers share these helpers. `scripts/check_portability.py`
rejects raw `start_new_session`, `creationflags`, `os.killpg`,
`CREATE_NEW_PROCESS_GROUP` and `taskkill` outside `process_control.py` across core and
the extensions package; `scripts/check_boundary.py` limits core imports to the standard
library, PyYAML and `flowwright` itself. Both gates ship mutation `--self-test`s.

Verified on darwin/arm64: 371 core tests and 57 extension tests (two optional live tests
skipped without Playwright or `cua-driver`; the live read-only check-permissions/
list-apps/list-windows/screen-size smoke ran against local cua-driver 0.21.0 using a
private daemon socket, and left no daemon running) run in roughly 11s and 5s respectively;
the non-live suites are repeat-stable across consecutive runs. Linux, Windows and macOS
branches are exercised by the packaged CI workflow on hosted runners.
`tests/test_stability.py` guards repeated-run trace determinism, a 400-step Flow scale run
and parallel session cleanup; real-app stability stays with legacy `flowwright matrix --repeat`,
replay and smoke Flow entries.

## Packaging and install

This repository is the standalone `flowwright` core package plus the separate
`flowwright-extensions` package under `extensions/`. The core version is declared
statically in `pyproject.toml` and checked against `flowwright/__init__.py` by the
packaging tests; wheels include the schemas, editor prototype assets and the contrib
process descriptor as package data, and the `flowwright` console script dispatches to
`flowwright.cli:main`. The React Console frontend is a source-tree build under `web/`
(`npm ci && npm run build` produces `web/dist/`); Node/npm are only needed for that build
and for development (`npm run dev` proxies `/api` to `FLOWWRIGHT_CONSOLE_URL`, default
`http://127.0.0.1:25331`). `scripts/check_external_project.py dist` is the wheel-only
integration gate: it installs both built wheels into a clean temporary venv (without
source-tree imports), creates a fresh external project from `adapter-template`, and runs
lint → snapshot check → run → suite → report; `scripts/check_release.py --dist dist` runs
both wheel checks plus that gate, and CI invokes it after building wheels. `python -m
flowwright` is equivalent. The supported interpreter range is Python 3.12–3.13; the only
runtime dependency is PyYAML. Release history and the 0.4.1 verification summary live in
[CHANGELOG.md](CHANGELOG.md) and
[docs/release-notes-0.4.1.md](docs/release-notes-0.4.1.md).

```bash
uv build --wheel --out-dir dist
uv build --wheel --out-dir dist extensions
flowwright --version
python scripts/check_wheel.py dist
python extensions/scripts/check_wheel.py dist
```

`scripts/check_wheel.py` inspects the wheel contents and entry point, installs it into a
temporary virtual environment, runs the console script and module entry point, and loads
every schema and packaged resource from the installed copy. `python -m unittest discover
-s tests -t .` runs the same tests when invoked with `PYTHONPATH=.` or from the package
root. Project-specific adapters and Flows live outside this package; each project keeps
its adapter guide alongside its workspace and Flow definitions.

## Verification

From the repository root (or an installed wheel):

```bash
cd web && npm ci && npm run build && cd ..
python scripts/check_release.py
# build both wheels into dist/, then include install checks:
python scripts/check_release.py --dist dist
```

`scripts/check_release.py` builds the React Console frontend first (`npm ci` when
`web/node_modules` is missing, then `npm run build`), then runs the
boundary/portability gates with their mutation self-tests, the core and extension unit
tests, and — when `--dist DIR` names a directory containing both wheels — installs and
checks both wheels. The real-browser smoke tests also run `npm run build` in
`ConsoleBrowserSmokeTests.setUpClass` when npm is available. Core tests include real
headless-browser console smoke tests (`tests/test_console_browser.py`, deep links for
Explore/History/Actions/Cleanup) that discover Chrome/Chromium/Edge locally or through
`FLOWWRIGHT_BROWSER` and skip when no browser is installed. Individual commands remain
available:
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

`.github/workflows/ci.yml` sets up Node 22, runs `npm ci && npm run build` in `web/`,
then runs the boundary and portability gates (including their self-tests), core and
extension unit tests, and both wheel install checks on Ubuntu, Windows and macOS for
Python 3.12 and 3.13, plus the optional Playwright job. It builds
the core and extension wheels into the same `dist` directory so the extension wheel check
runs against the real installed core wheel and default extension discovery.
Project-specific verification belongs to the adapter README of the project adapter in
that project's repository.

Local pre-push hook: enable `.githooks/pre-push` once per clone with
`git config core.hooksPath .githooks` (and optionally point it at a PyYAML-capable
interpreter with `git config flowwright.python <python>`). The hook runs both static
gates and the core unittest suite. `scripts/check_portability.py` also lints `tests/` for
writes to paths that escape temporary/artifacts directories (e.g. root-absolute or
parent-traversed paths) so negative tests return escaped paths without writing them;
such tests otherwise depend on OS write permissions and can fail only on POSIX CI.
