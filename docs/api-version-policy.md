# API version and configuration surface policy

This document records how Flowwright versions its public adapter API and why the
configuration surface is split across the existing JSON documents.

## Public API versions

`flowwright.API_VERSION` (`flowwright.api.API_VERSION`) versions the stable Python surface
listed in `flowwright.PUBLIC_MODULES` / `flowwright.PUBLIC_SYMBOLS`.

- **Additive changes keep the current API version.** New optional fields, optional
  provider hooks (`await_event`, `capture_evidence`), new Flow node kinds (`let`,
  `expect`, `await`), new optional schema properties and new error categories that do not
  break existing callers stay on the current version. Adapters built for API 5 continue
  to load without declaring a new version.
- **Breaking changes bump the API version.** Removing or renaming a public module/symbol,
  changing an existing symbol's required arguments or return contract, changing the
  meaning of an existing Flow field or Action metadata field, or rejecting documents that
  previously validated requires a new API version.
- **Adapters declare a range, not a point, when they support compatibility.** A provider
  descriptor or extension manifest may declare `api_version` (upper bound),
  `min_api_version` (oldest supported version) or both (`[min_api_version, api_version]`).
  Omitting both keeps the adapter loadable on any API build (legacy compatibility).
  New adapters should declare `api_version: "<current>"` and a `min_api_version` only
  when they intentionally rely on older behaviour.
- **Deprecation flow.** A breaking change is introduced with a new API version; the
  previous version stays documented in `CHANGELOG.md` and in the compatibility tests for
  at least one minor release. Deprecated public symbols are announced in the CHANGELOG
  one release before removal.

0.4.0 adds Flow IR fields and optional provider hooks only, so `API_VERSION` remains
`"5"`. 0.4.1 adds the step `screenshot` modifier (`ScreenshotRequest` and the optional
`capture_screenshot` hook), optional provider lifecycle hooks (`prepare`,
`session_report`), the optional `HostDriver.pre_stop` guard, `ActionSpec.description`
including locale maps, and the history-pruning/console additions; all of these are
additive or optional and keep `API_VERSION` at `"5"`. 0.4.2 removes the `flowwright.matrix`
public module and the `flowwright.cli.execute_matrix` export, removes the `flowwright
matrix` command and legacy matrix input support, and removes the legacy matrix and
suite-results console endpoints. This is a breaking public-surface change, so
`API_VERSION` changes from `"5"` to `"6"`. By owner decision the private repository keeps
no matrix compatibility layer. Acceptance of adapters with an exact
`api_version: "5"` declaration is intentionally removed; update them to `"6"` or to a
`min_api_version` range. The bundled browser/cua extension manifests declare
`api_version: "6"` with `min_api_version: "4"`. The 0.2.0 → 0.3.0 bump from 4 to 5
happened before this policy was written; it is not repeated for additive-only releases.
After 0.4.2, the optional workspace `localization.required_locales` policy, the
`flowwright.localization` public module, the `FLOW-047` lint rule and
`catalog --localization` are additive; workspaces that omit `localization` keep the
previous behavior, so `API_VERSION` stays at `"6"`.

## Configuration surface

The workspace keeps separate documents because each one has a different owner and
lifecycle:

| Document | Owner | Why it stays separate |
| --- | --- | --- |
| `flowwright.workspace.json` (`workspace/v1`) | project integrator | Lists roots, providers, action sources, suites, evidence/redaction policy. |
| provider descriptor (`provider/v1`) | provider author | Static target/options schemas and API compatibility; validated without importing code. |
| extension manifest (`extension/v1`) | extension package author | Lets a package ship providers/actions without editing the project workspace. |
| Action snapshot (`actions/v1`) | generated, committed | Lets `lint` and consoles inspect Actions without importing project code; drift checked by `snapshot --check`. |
| Flow (`flow/v1`) | test author | Task document; schema + lint catch shape, binding and type problems statically. |
| Suite (`suite/v1`) | test planner | Test-plan selection, axes/cases, lifecycle, groups and modifiers. |
| Recording (`recording/v1`) | generated evidence | Records Action answers for replay without a provider. |

Low-risk consolidation is intentionally limited:

- Action snapshots are still generated from the provider/Action registry so the static
  and runtime views cannot disagree; they are not hand-maintained.
- Provider descriptors and extension manifests remain optional for projects that only
  use `fake` or contrib Actions; minimal workspaces need only `schema`, `roots` and
  `artifact_root`.
- Descriptor `capabilities` merge with workspace entry capabilities; duplicating a
  capability in both places is allowed but not required.

New configuration fields must be optional, validated by the shipped schema and covered
by a workspace/loader test before they are documented.
