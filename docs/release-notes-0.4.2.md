# Flowwright 0.4.2

0.4.2 collects the Console React migration, Console service layer, Instances view,
lease owner identity, live execution visibility, the matrix compatibility removal,
the CLI command merge, bilingual documentation, and repository tidy work.

This release contains a breaking public API change. `API_VERSION` changes from `"5"` to
`"6"`. See [api-version-policy.md](api-version-policy.md) for the policy and the
0.4.2 decision.

## Highlights

- **Console React frontend and service split**: `web/` is the shipped React + TypeScript
  + Vite Console. `flowwright/console/` provides routed HTTP handlers, workspace and
  history queries, a managed worker subprocess for executions, and instance-worker hooks.
  The old single-file frontend and `/next` route are removed. `/editor` keeps the
  prototype editor assets.
- **Console views**: Explore, Run, Run detail, Compare, History (Runs, Test plan results,
  Cleanup), Test plan result detail, Actions and Instances work through deep links,
  English/中文 switching and theme controls.
- **Instances and leases**: `GET /api/instances` and
  `POST /api/instances/start|stop|sweep` use provider hooks in a separate worker process.
  `format_lease_owner` and `parse_lease_owner` record origin, PID, Flow id and batch
  position. Lease tokens are never exposed.
- **Live execution visibility**: progress snapshots show phase and total timing, idle
  time, call path, localized step descriptions, running step timeline, per-Flow metadata
  and recent trace events.
- **Matrix removal and CLI merge**: matrix input, the `matrix` command, the `matrix`
  schema, matrix history classification, matrix UI branches, `/api/matrices` and
  `/api/suite-results` endpoints, and `legacy_matrix` fields are removed.
- **Documentation**: `README.md` follows ASD-STE100 style and links to
  `README.zh-CN.md`. Seven reference topics live under `docs/reference/` in English and
  Chinese. `AGENTS.md` shrinks to 101 lines; detailed rules live in `docs/invariants.md`.
- **Repository gates**: `.githooks/pre-commit` rejects new staged files over 5,000
  estimated tokens (about 20 KB). Files already over the limit at HEAD, lockfiles,
  generated snapshots, build artifacts and binary assets are skipped.

## Breaking changes

- `flowwright.matrix` and `flowwright.cli.execute_matrix` are removed from the public
  API. `flowwright/schemas/matrix.schema.json` is removed.
- The `flowwright matrix` command and `*.matrix.json` inputs are removed. Use a
  `flowwright.suite/v1` document with `axes` instead.
- Console `/api/matrices` and `/api/suite-results` endpoints are removed. Use
  `/api/test-plans` and `/api/test-plans/<name>`.
- CLI commands `hook-step-descriptions`, `actions`, `coverage` and `graph`, the
  `inventory` alias and `--list-actions` are removed.
- `API_VERSION` changes from `"5"` to `"6"`. An adapter that declares exact
  `api_version: "5"` is rejected. Update it to `"6"` or declare a `min_api_version`
  range. The bundled browser/cua extension manifests declare `api_version: "6"` with
  `min_api_version: "4"`.

## CLI changes

- `flowwright lint --staged --workspace FILE` replaces
  `flowwright hook-step-descriptions`.
- `flowwright catalog --workspace FILE` prints the inventory.
- `flowwright catalog --actions` prints the merged Action manifest snapshot. Use
  `--manifest` for manifests without a workspace.
- `flowwright catalog --coverage` prints coverage. Add `--check` where coverage problems
  exist.
- `flowwright catalog --graph FLOW --workspace FILE` prints one Flow graph.
- The command set is: `fmt`, `lint`, `snapshot`, `catalog`, `run`, `suite`, `report`,
  `adapter-template`, `otel-check`, `prune`, `console`, `replay`.

## Verification

- Core unit and real-browser Console tests pass:
  `python -m unittest discover -s tests -t .`.
  The browser suite covers Explore, Run, Run detail, Compare, History tabs and Cleanup,
  Test plan result detail, Actions and Instances in headless Chrome. A separate browser
  smoke checks the `/editor` prototype page.
- Extension tests pass:
  `PYTHONPATH=.:extensions python -m unittest discover -s extensions/tests -t .`.
- Boundary and portability gates pass with their self-tests.
- Wheel checks pass for `flowwright-0.4.2` and `flowwright_extensions-0.4.2`:
  `python scripts/check_release.py --dist dist`.
