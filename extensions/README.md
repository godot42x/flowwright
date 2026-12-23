# Flowwright extensions

Optional external adapters for Flowwright workspaces. This directory is the separate
`flowwright-extensions` package, not part of the core `flowwright` wheel or its default
`flowwright.contrib.registry`. Flowwright core owns the Flow layer and the
Provider/Action/extension contracts; this package owns concrete third-party driver
bridges so a workspace can opt in without turning core into a general computer-use or
browser-use wrapper.

## Contents

```text
flowwright_extensions/
  _common.py
  browser/
    browser.extension.json       extension manifest (flowwright.extension/v1)
    browser.provider.json        browser provider descriptor
    browser.actions.json         committed browser Action manifest snapshot
    browser_provider.py          Playwright-backed provider
    browser_actions.py           browser.* Actions + create_registry
    playwright_driver.py         serialized Playwright worker
  cua/
    cua.extension.json            extension manifest (flowwright.extension/v1)
    cua.provider.json             cua-driver provider descriptor
    cua.actions.json              committed cua Action manifest snapshot
    cua_provider.py               cua-driver provider
    cua_actions.py                cua.* Actions + create_registry
    cua_driver.py                 cua-driver MCP/daemon transport
tests/
  test_browser.py, test_cua.py, test_extensions.py, helpers.py
scripts/check_wheel.py
```

## Workspace collection

A workspace opts in with `extensions`:

```json
{
  "schema": "flowwright.workspace/v1",
  "roots": ["flows"],
  "extensions": {
    "paths": ["extensions"],
    "include": ["**/*.extension.json"],
    "exclude": []
  }
}
```

Extension manifests accept optional `api_version` and `min_api_version` dotted-integer
declarations (`flowwright.api.check_api_compatibility` semantics); omission stays
backward compatible, while workspace loading rejects a manifest whose declared range does
not include the core build. The bundled browser and cua manifests declare the current API
version.

Rule resolution:

- Omitting `extensions` collects no extensions.
- Omitting `paths` uses the core package-adjacent default
  `<flowwright-root>/extensions` (the repository `extensions/` directory in a source
  checkout; installed core falls back to the installed `flowwright_extensions` package
  directory).
- Explicit `paths` resolve relative to the workspace file; each may be a directory or a
  direct `*.extension.json` file.
- Directory `include` defaults to `["*.extension.json", "**/*.extension.json"]`;
  `exclude` globs are matched against paths relative to the directory.
- Missing paths and directories matching no manifests are configuration errors;
  `paths: []` explicitly disables collection.

An extension manifest (`flowwright.extension/v1`, schema
`flowwright/schemas/extension.schema.json`) declares:

- `id`: unique across collected manifests;
- `root`: import root relative to the manifest directory (default `.`);
- `providers`: workspace-shaped provider entries whose `descriptor` resolves relative to
  the manifest directory;
- `actions`: workspace-shaped Action sources whose `manifest` resolves relative to the
  manifest directory.

The workspace loader validates each manifest, adds `root` to the import path, merges
provider entries, descriptors, Action manifests and Action sources into the workspace
catalog, and rejects duplicate provider ids or Action names. Lint still reads static
manifests only; provider and Action modules are imported only for `run`, `snapshot` and
explicit factory loads. Extension Action sources are included in `flowwright snapshot`
and `load_action_sources`.

The shipped manifests register:

- `browser.extension.json`: provider `browser`, module
  `flowwright_extensions.browser.browser_provider`, factory `create_provider`, descriptor
  `browser.provider.json`; Action source
  `flowwright_extensions.browser.browser_actions.create_registry` with manifest
  `browser.actions.json` (14 Actions).
- `cua.extension.json`: provider `cua`, module
  `flowwright_extensions.cua.cua_provider`, factory `create_provider`, descriptor
  `cua.provider.json`; Action source
  `flowwright_extensions.cua.cua_actions.create_registry` with manifest `cua.actions.json`
  (26 Actions).

## Boundary

Flowwright core must not import this package, and the core wheel must not ship these
manifests or descriptors. Flows call deterministic `browser.*` / `cua.*` Actions through
the workspace extension entries; interactive agent exploration still uses native
computer-use/browser-use/app tools, not a step-level Flowwright command. The CI and
packaging gates (`scripts/check_boundary.py`, `scripts/check_portability.py`, packaging
tests and the separate extension tests/wheel check) enforce this split.

## Install and verify

```bash
python -m pip install "./extensions[playwright]"
python -m playwright install chromium
```

From the repository root, build both wheels into the same directory so the extension
wheel check installs the real core wheel beside it:

```bash
python -m pip install . "extensions[playwright]"
python -m pip wheel . --no-deps -w dist
python -m pip wheel ./extensions --no-deps -w dist
python extensions/scripts/check_wheel.py dist
```

Extension tests run from `extensions/` with `Flowwright` importable from the parent
checkout (`PYTHONPATH=.. python -m unittest discover -s tests -t .`).
The browser live test is gated by `FLOWWRIGHT_PLAYWRIGHT_LIVE=1`. The cua-driver live
read-only test is gated by `FLOWWRIGHT_CUA_LIVE=1`; both are skipped in ordinary tests.
