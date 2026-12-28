# Extensions reference

[English](extensions.md) | [中文](extensions.zh-CN.md) · [README](../../README.md)

Use this reference for contrib Providers, contrib Actions and external Extension packages. For the Workspace document and workspace commands, see [workspace.md](workspace.md).

## Contrib Providers and Actions

Flowwright core ships only stdlib generic adapters under `flowwright.contrib`. Core provides the local process Provider and Flow-level file, process, http, time, log and image Actions. Third-party driver bridges live in the separate `flowwright-extensions` package. Core does not import or register them.

### Process Provider

Provider `process` uses module `flowwright.contrib.process_provider` and descriptor `flowwright/contrib/process.provider.json`.

The target requires `command`. `command` is a string or a string list. Optional target fields are `args`, `cwd`, `env` and `stop_grace_s`.

The Provider starts one process with `stdin=DEVNULL`. It captures combined stdout and stderr to a temporary log. It exposes wait, signal and log helpers. It stops the process group on `close` or `abort`. `capture_failure` writes a redacted and truncated `failure.log` excerpt.

### Action registry

Action registry `flowwright.contrib.registry` uses factory `create_registry` and version `flowwright-contrib-5`. It registers only these generic Actions:

- `file.*`: `file.exists` (report), `file.read_text`, `file.read_json`, `file.write_text` (guarded), `file.glob` and `file.assert_contains`. Relative paths resolve from the process working directory. `heatmap` outputs go under artifacts.
- `process.*`: `process.exit_code`, `process.wait` (bounded timeout with cancel/deadline), `process.signal`, `process.log_text` and `process.log_contains` (literal or regex, optional wait).
- `http.*`: `http.request` and `http.assert_status` via `urllib`. They return status, lower-case headers, text body and parsed JSON. The 4xx and 5xx responses return as results unless asserted.
- `time.*`: `time.sleep` (cooperative with cancel/deadline) and `time.now`.
- `log.*`: `log.count`, `log.tail` and `log.assert_contains` over text files.
- `image.assert_baseline`: stdlib PNG comparison for 8-bit, non-interlaced grayscale, RGB or RGBA PNG. It uses `max_ratio` and `max_delta` budgets and is exact by default. It supports optional `heatmap` output under run artifacts.

Use them in a Workspace without importing project code:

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

Generate the Action manifest:

```bash
flowwright snapshot --workspace path/to/flowwright.workspace.json \
  --source flowwright.contrib.registry --out flowwright.actions.json
```

Copy the shipped process descriptor next to the Workspace. You can also point `descriptor` at the packaged file.

## External Extension packages

Driver-specific bridges belong to the optional `flowwright-extensions` package in `extensions/`. It stays outside the core `flowwright` wheel, default Action registry and core dependency documentation. Core only defines Provider and Action contracts and static Extension manifests. A Workspace chooses which Extensions to collect.

The default Extension directory in a source checkout is the repository `extensions/` directory. A Workspace can specify Extension descriptor collection rules and paths explicitly.

The shipped package contains:

- `flowwright_extensions.browser`: Playwright `browser` Provider and `browser.*` Actions. Dependency: optional `playwright`.
- `flowwright_extensions.cua`: TryCua `cua-driver` `cua` Provider and `cua.*` Actions. Dependency: external CLI, no Python dependency.
- `browser.extension.json` and `cua.extension.json` manifests, Provider descriptors (`browser.provider.json` and `cua.provider.json`) and generated Action snapshots (`browser.actions.json` and `cua.actions.json`).
- `pyproject.toml` for the `flowwright-extensions` distribution and its `playwright` extra, plus its own tests and wheel check.

### Extension collection in a Workspace

To opt in, add an `extensions` block to `flowwright.workspace.json`. Omitting the block leaves the Workspace unchanged.

```json
"extensions": {
  "paths": ["extensions"],
  "include": ["**/*.extension.json"],
  "exclude": []
}
```

All keys are optional.

- `paths` entries resolve relative to the Workspace file. They can also be absolute. An entry can be a directory or a direct Extension manifest file.
- When `paths` is omitted, collection uses the default package-adjacent directory `<flowwright-root>/extensions`. In a source checkout, this is the repository `extensions/` directory. Installed core falls back to the installed `flowwright_extensions` package directory.
- Directory entries use `include` glob patterns. Default: `["*.extension.json", "**/*.extension.json"]`.
- Collection skips matching files when the path relative to the directory matches an `exclude` pattern.
- `paths: []` disables Extension collection explicitly.
- A missing path is a configuration error.
- A directory that matches no Extension descriptors is a configuration error.

Each Extension manifest uses `flowwright.extension/v1`. The JSON Schema is `schemas/extension.schema.json`.

| Field | Rule |
| --- | --- |
| `id` | Unique across collected manifests. |
| `root` | Optional import root relative to the manifest directory. Default: `.`. |
| `providers` | Workspace-shaped entries. `descriptor` paths resolve relative to the manifest directory. |
| `actions` | Workspace-shaped entries. `manifest` paths resolve relative to the manifest directory. |

Extension manifests accept optional `api_version` and `min_api_version` fields. Omission stays accepted for older adapters. Loading rejects incompatible declarations with `ConfigurationError`. See [API version policy](../api-version-policy.md).

Extension collection validates manifests. It adds each `root` to the import path and resolves entries. It merges Providers, descriptors, Action manifests and Action sources into the Workspace. Duplicate Provider ids and Action names fail. Collection includes Extension Action sources in `flowwright snapshot` and `load_action_sources`. Lint reads only static manifests. Flowwright imports Provider and Action code only when it runs or snapshots a Workspace.

Example manifest:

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

Install the Extension package from the checkout when a Workspace uses it:

```bash
python -m pip install "./extensions[playwright]"
python -m playwright install chromium
```

The core distribution does not declare a Playwright extra. Its wheel does not contain browser or CUA descriptors or Action manifests.

## Playwright browser Extension

Provider `flowwright_extensions.browser.browser_provider` uses descriptor `extensions/flowwright_extensions/browser/browser.provider.json`. It requires the Extension package `playwright` extra.

Target fields:

| Field | Rule |
| --- | --- |
| `base_url` | Relative URL base for `browser.goto`. |
| `browser` | `chromium`, `firefox` or `webkit`. Default: `chromium`. |
| `channel` | Optional browser channel. |
| `headless` | Default: `true`. |
| `executable_path` | Optional executable path. |
| `args` | Optional launch arguments. |
| `viewport` | Optional `width` and `height`. |
| `timeout_s` | Action wait timeout. Default: 30s. |
| `startup_timeout_s` | Optional startup timeout. |
| `connect_over_cdp` | Attach to an existing Chromium debugging endpoint. Examples: Tauri, Electron, WebView2 or Chrome. |
| `existing_page` | Default: `true`. Attach to the first existing page for CDP. `false` creates a new context and page. |

Launch a fresh browser or set `connect_over_cdp`. Launch owns its Playwright context. CDP attach leaves the attached page open and only disconnects on close.

All Playwright sync API calls run on one actor worker thread. Parallel Flow branches serialize through that thread. Action deadlines and cancellation become Playwright timeouts. Playwright wait timeouts raise `AssertionFailure`, retryable as assertions. A missing extra, missing browser or crash is an `environment` error.

`abort` closes the owned browser or page. `capture_failure` writes `failure.png` and a redacted, bounded `failure.json` under run artifacts. The JSON contains URL or title, page errors and console tail. Actions return JSON only and never expose Playwright handle objects. `replay` feeds recorded answers without starting a browser.

Actions use the `browser.*` prefix. Each locator action takes exactly one target type:

- `selector`.
- `role`, with optional `name` and `exact`.
- `label`, with optional `exact`.
- `text`, with optional `exact`.
- `test_id`.

Action list:

- `browser.goto` (`url`, `wait_until`: `load`, `domcontentloaded`, `networkidle` or `commit`) and `browser.page_info`.
- `browser.wait_for` (`state`: `attached`, `detached`, `visible` or `hidden`), `browser.click` (`button`, `click_count`), `browser.fill`, `browser.press` (page or target), `browser.hover` and `browser.select_option`.
- `browser.text` (`trim`), `browser.attribute` (`attribute`) and `browser.count`.
- `browser.screenshot` (`path` relative to artifacts, `full_page`), `browser.console` (`level`, `limit`) and `browser.assert_clean` (`max_console_errors`, `max_page_errors`; writes `browser-console.log`).

The Extension manifest registers the `browser` Provider and `browser.*` Action source. Use `"extensions": {}` for the default checkout directory, or set an explicit `extensions.paths` entry. Commit the Extension Action snapshot as `browser.actions.json` and check it against the registry.

Model-driven CUA or computer-use agent loops are not Provider dependencies. Their nondeterministic decisions are unsuitable for gates. Keep committed Flows on deterministic `browser.*`, `cua.*` or app-specific white-box Actions. `browser` covers web and CDP-exposed WebView surfaces. It does not replace app-specific Providers.

## cua-driver desktop Extension

Provider `flowwright_extensions.cua.cua_provider` uses descriptor `extensions/flowwright_extensions/cua/cua.provider.json`. It drives desktop applications through the external TryCua `cua-driver` CLI and its MCP JSON-RPC tool server. There is no Python package dependency.

Executable resolution order:

1. `run.target.command`, as a string or string list.
2. `FLOWWRIGHT_CUA_COMMAND`.
3. `cua-driver` on `PATH`.
4. `~/.local/bin/cua-driver`, or `cua-driver.exe` on Windows.

A missing executable is an `environment` error.

Target fields:

| Field | Rule |
| --- | --- |
| `command` | Optional command override. String or string list. |
| `env` | Extra environment for the daemon and MCP process. |
| `socket` | Explicit daemon socket or named-pipe endpoint. |
| `start_daemon` | Default: `true`. |
| `permissions_gate` | Default: `false`. |
| `session` | Stable public session label. Flowwright generates a `flowwright-...` id when omitted. |
| `pid` | Default process. |
| `window_id` | Default window. |
| `timeout_s` | Per-Action budget. Default: 30s. |
| `startup_timeout_s` | Default: 15s for daemon, MCP initialization and `start_session`. |

By default, a session owns a private daemon. The daemon uses a per-session socket or pipe under the session temporary directory. `cua-driver serve --socket ... --no-permissions-gate` starts it. `cua-driver mcp --socket ...` connects to it. `close` ends the session, closes the MCP process and stops the owned daemon. A private endpoint isolates sessions from a user daemon. It also avoids the cua-driver permission gate UI. Set `permissions_gate: true` only when you intend to use that gate.

With an explicit `socket` and `start_daemon: false`, the Provider attaches to a running daemon. It uses the default cua-driver endpoint when `socket` is omitted. It fails with an `environment` error when no daemon runs. It never stops an external daemon. OS permissions still follow the caller macOS TCC attribution. Use `cua.check_permissions` with `prompt: false` for read-only inspection.

Each Provider session keeps one persistent, serialized `cua-driver mcp` child. The child speaks newline-delimited JSON-RPC on stdout and stdin: `initialize`, `notifications/initialized` and `tools/call`. Stderr goes to the session log. Parallel Flow Actions queue behind one session lock. Flowwright auto-sends the session label only to tools whose input schema accepts `session`.

Action deadlines, cancellation and Provider `abort` terminate the MCP process tree. This includes child processes of an in-flight tool call. The next normal Action reports the unavailable session. `capture_failure` and `close` may start a fresh MCP process to recover Evidence and end the daemon session.

Per-Action `pid` and `window_id` overrides switch processes and windows within one Flow. Changing `pid` without naming `window_id` drops the default window. Desktop input coordinate Actions accept `scope: desktop` without `pid`, `window_id` or element targeting. These Actions are `cua.click`, `cua.drag`, `cua.type_text`, `cua.press_key`, `cua.hotkey` and `cua.scroll`.

`cua.state` calls `get_window_state` and returns its structured result. The result includes `snapshot_id`, `elements` and `tree_markdown`. It caches `snapshot_id` per `(pid, window_id)`. Later `element_index` Actions inject it automatically. Explicit `snapshot_id` and `element_token` remain available. A failed state call forgets the cached snapshot.

Actions use the `cua.*` prefix. All return the cua-driver tool structured JSON result.

- Inspection and session tools: `cua.health_report`, `cua.check_permissions`, `cua.list_apps`, `cua.list_windows`, `cua.accessibility_tree`, `cua.screen_size`, `cua.desktop_state` (writes a screenshot to `path` or `cua-<step>.png` under artifacts), `cua.clipboard_read` and `cua.clipboard_write` (exactly one of `text`, `image_path` or `file_path`).
- Window and app management: `cua.launch_app` (`bundle_id` or `name`, optional `urls`, `additional_arguments`, `creates_new_application_instance`, `webkit_inspector_port`), `cua.kill_app` (danger `destructive`; Flows need `--allow-danger`), `cua.bring_to_front`, `cua.set_window_frame`, `cua.invoke_menu` (`path` list) and `cua.move_cursor`.
- State and verification: `cua.state` (`query`, `max_elements`, `max_depth`, optional `screenshot` and `path`) and `cua.wait` (`verify_state` with 1–8 `expect` predicates, `timeout_ms` 0–10000, `stable_samples` 1–5, optional `screenshot` and `path`; any status other than `satisfied` raises `AssertionFailure`).
- Input: `cua.click` (`element_index`, `element_token` or `snapshot_id`; or `x` and `y`; plus `button`, `count`, `modifier`, `action`, `delivery_mode`, `from_zoom`, `scope`), `cua.double_click`, `cua.right_click`, `cua.drag`, `cua.type_text`, `cua.press_key`, `cua.hotkey`, `cua.set_value` and `cua.scroll`.

Screenshots use cua-driver `screenshot_out_file` for `get_window_state` and `get_desktop_state`. For `verify_state`, the driver extracts the MCP image content block into the requested artifact path. Both paths validate the PNG. They attach a `screenshot` object with path, dimensions, scale and MIME type. Input Actions have `external` effects. The runtime has no model or agent loop. Committed Flows stay deterministic `cua.*` Actions. You can record, replay and collect them as ordinary Flowwright Evidence.

Tool-level `isError` results keep the MCP connection alive. They map to Flowwright categories:

| Condition | Category |
| --- | --- |
| Code contains `not_found`, `stale`, `mismatch` or `unsatisfied`. Examples: `window_id_not_found`, `stale_snapshot`. | `assertion` |
| `invalid_*`, `missing_field`, `unknown_field` or unknown-tool errors. | `infrastructure` |
| Nested refusals such as `protected_resource_scope_invalid`, and other tool or permission failures. | `environment` |
| JSON-RPC errors or malformed MCP output. | `infrastructure` |
| Terminated or crashed MCP processes, and missing or unreadable screenshots. | `environment` |

`capture_failure` writes a redacted, bounded `failure.json` and `failure.png`. It uses the last `pid` and `window_id` state, or falls back to `get_accessibility_tree`. It writes evidence even after an abort triggers a fresh MCP connection.

The Extension manifest registers the `cua` Provider and `cua.*` Action source. Use `"extensions": {}` or an explicit `extensions.paths` entry. Check the committed `cua.actions.json` snapshot against the registry. The model or agent loop stays outside the runtime. Committed Flows use deterministic `cua.*` Actions. You can record, replay and collect them as ordinary Flowwright Evidence.
