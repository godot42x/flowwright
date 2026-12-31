# Flowwright i18n coverage

This document records which user-facing text accepts localized text
(`{"zh-CN": "...", "en": "..."}`) and which surfaces resolve it. The rule is:
**localize descriptions/titles, not runtime protocol values or identifiers**. Protocol
names, Action names, field names and type names stay verbatim.

Resolution rules are implemented in `flowwright/i18n.py` and mirrored in
`web/src/i18n/index.ts` (React Console) / `console_assets/editor.js` (prototype editor):

1. exact language match (`zh-CN`, `zh-cn`, case-insensitive; `_` = `-`);
2. base language (`zh`, `en`);
3. same base prefix (`zh-TW` for `zh`);
4. `default`;
5. first non-blank entry.

Chinese is the default language when no locale is requested.

## Supported localized fields

| Document | Field | Schema | Runtime/static handling |
|---|---|---|---|
| Flow | `title`, `description` | `localizedText` | catalog/console/editor; `fmt`/lint/hash preserve maps |
| Flow step (any nesting kind) | `description` | `localizedText` | catalog graph rows and step lists; `FLOW-035` (`--require-step-descriptions`) accepts any non-blank locale |
| Parallel branch object | `description` | `localizedText` | schema accepts it; graph/step UI does not currently render branch-object descriptions (see gaps) |
| Suite | `title`, `description` | `localizedText` | catalog, collection/test-plan views and reports summary data |
| Action manifest | `ActionSpec.description` (snapshot `description`) | `localizedText` | Actions view renders/searches all locales; `FLOW-046` requires a non-blank locale |

Notes:

- `fmt` keeps locale-map key order and does not rewrite values.
- `lint` treats a map as present when at least one locale is non-blank; blank-only maps
  are reported as missing (`FLOW-035` / `FLOW-046`).
- Workspace `localization.required_locales` makes the contract explicit: each listed
  locale must be present and non-blank on Flow/suite `title` and `description`, all step
  descriptions, present parallel branch-object descriptions and Action snapshot
  descriptions. Flow and suite titles/descriptions are required. `lint` and
  `lint --staged` report `FLOW-047`; `catalog --localization --check` and `snapshot`
  audit the workspace and Action registry; Console editor saves apply the policy.
  Without `localization`, plain strings and any non-blank locale remain valid.
- Static tools read the `actions.json` snapshot; they never import project code.

## Console surfaces

| Surface | Localized content | Status |
|---|---|---|
| Flow tree / search | Flow `title`, `description` (search across all locales) | covered |
| Explore preview hero | Flow `title`, `description` | covered |
| **Flow graph** | SVG node headline = localized step `description`, tooltip = localized description, fallback assertion/action/flow only when no description | covered + real-browser test |
| Steps panel | localized step `description` | covered |
| Actions view | localized `ActionSpec.description`, search across locales | covered |
| Test plan / suite result tables | localized suite `title` | covered |
| Instances view | instance kinds, owners/leases, launch/prewarm, adopt/stop/detach/sweep controls | covered (zh/en) + browser smoke |
| Top bar, nav, panels, controls | React UI chrome via `t()` + `ZH` map in `web/src/i18n/zh.ts` | covered; literal gaps enforced by `tests/test_i18n.py` |
| Flow editor (`/editor`) | localized Flow `title`/`description` and step `description` fields | field content covered; prototype chrome remains English (gap) |
| Runtime traces/errors/reports | assertion/wait/await messages, provider errors, artifact labels | not localized (schema fields are strings; see gaps) |

## Audit results (2026-12-27)

- Flowwright React Console: 517 `ZH` entries; all literal `t("...")` calls in
  `web/src/**/*.ts{,x}` resolve against `web/src/i18n/zh.ts`; the real-browser tests
  verify graph labels switch between Chinese step description and English description
  and do not fall back to the plain `assert.message`, and that Actions/History/Plan
  detail UI switches languages. The old `console_assets/app.js` / `index.html` files and
  `data-i18n*` hooks were removed in the React cutover.
- GhostTown workspace (`Tools/flowwright`): 12 Flows / 91 steps, 3 suites, 30 Actions —
  all titles, Flow/step descriptions, suite titles/descriptions and Action descriptions
  are `zh-CN` + `en` maps; 0 missing or plain-string descriptions. Assertion messages
  (69 occurrences) remain plain English strings as expected for runtime messages.
- No branch-object descriptions are currently authored in GhostTown.

## Known gaps / candidates

1. **Runtime messages**: `assert.message`, `assert.checks[].message`,
   `await.message`, `wait.message` are `string` in the schema and are resolved only at
   execution time. Localizing them needs an explicit run-locale policy (trace/outcome
   storage + console/report resolution), not just a schema change.
2. **Artifact/evidence labels**: `evidence.label`, `screenshot.label` and
   `record_artifact(label=...)` are strings displayed in manifests and history views.
3. **Branch-object descriptions**: accepted by the schema but not represented as graph
   nodes; either render them as branch annotations or drop them from the documented
   surface.
4. **Prototype editor chrome**: `/editor` fields edit the active locale correctly, but
   buttons/status/diagnostics remain English. It has no in-page language toggle (it
   follows `flowwright.console.lang` / browser language).
5. **Reports and CLI diagnostics**: JUnit/Markdown/HTML reports and CLI errors are
   English by design; Flow `id` is used as the report name rather than localized title.
6. **Graph flow references**: `flow:<id>` nodes show the referenced Flow id, not the
   target Flow's localized title (could be enriched when a workspace index is
   available).

## Verification

```sh
# Pure-Python + static coverage checks (no browser required)
python -m unittest tests.test_i18n tests.test_localization -v

# Workspace localization gate
flowwright catalog --workspace flowwright.workspace.json --localization --check

# Real-browser smoke (skipped if no Chromium/Chrome/Edge is installed)
python -m unittest tests.test_console_browser -v
```

`tests/test_console_browser.py::test_explore_language_switch_and_graph_labels` and
`test_actions_view_shows_localized_descriptions` assert the graph SVG label text itself
for both languages, plus Flow title/description and step-list text, and localized
Action descriptions/search text.
