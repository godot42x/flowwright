"""Read-only catalog, static graph and coverage derived from Flow documents.

Nothing here executes a Flow or imports project code. The catalog is the same view the
future console will read, and the graph pointers match the runner's trace pointers.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from . import ir, source
from .errors import ConfigurationError, InputError
from .lint import FlowIndex
from .suite import load_suite, matches_flow_filters, modifier_for, resolve_suite
from .workspace import Workspace

NODE_KEYS = ir.NODE_KINDS


def iter_steps(steps: Any, pointer: str = "/steps") -> Iterator[tuple[str, Mapping[str, Any]]]:
    if not isinstance(steps, list):
        return
    for index, step in enumerate(steps):
        if not isinstance(step, Mapping):
            continue
        step_pointer = f"{pointer}/{index}"
        yield step_pointer, step
        if isinstance(step.get("then"), list):
            yield from iter_steps(step["then"], f"{step_pointer}/then")
        if isinstance(step.get("else"), list):
            yield from iter_steps(step["else"], f"{step_pointer}/else")
        if isinstance(step.get("steps"), list):
            yield from iter_steps(step["steps"], f"{step_pointer}/steps")
        if isinstance(step.get("finally"), list):
            yield from iter_steps(step["finally"], f"{step_pointer}/finally")
        parallel = step.get("parallel")
        if isinstance(parallel, Mapping):
            branches = parallel.get("branches")
            if isinstance(branches, list):
                for branch_index, branch in enumerate(branches):
                    if isinstance(branch, Mapping):
                        yield from iter_steps(
                            branch.get("steps"),
                            f"{step_pointer}/parallel/branches/{branch_index}/steps",
                        )
                    else:
                        yield from iter_steps(branch, f"{step_pointer}/parallel/branches/{branch_index}")


def _flow_step_nodes(document: Mapping[str, Any]):
    yield from iter_steps(document.get("steps", []), "/steps")
    yield from iter_steps(document.get("finally", []), "/finally")


def flow_actions(document: Mapping[str, Any]) -> set[str]:
    actions: set[str] = set()
    for _pointer, step in _flow_step_nodes(document):
        if isinstance(step.get("call"), str):
            actions.add(step["call"])
        wait = step.get("wait")
        if isinstance(wait, Mapping) and isinstance(wait.get("call"), str):
            actions.add(wait["call"])
        await_spec = step.get("await")
        if isinstance(await_spec, Mapping):
            fallback = await_spec.get("fallback")
            if isinstance(fallback, Mapping) and isinstance(fallback.get("call"), str):
                actions.add(fallback["call"])
    return actions


def flow_covers(document: Mapping[str, Any]) -> set[str]:
    run = document.get("run")
    if not isinstance(run, Mapping):
        return set()
    covers = run.get("covers")
    if not isinstance(covers, list):
        return set()
    return {item for item in covers if isinstance(item, str)}


def flow_contexts(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    run = document.get("run")
    if not isinstance(run, Mapping):
        return []
    raw = run.get("contexts")
    if not isinstance(raw, Mapping):
        return []
    rows: list[dict[str, Any]] = []
    for name, entry in raw.items():
        if not isinstance(name, str) or not isinstance(entry, Mapping):
            continue
        requirements = entry.get("requirements")
        rows.append({
            "name": name,
            "provider": entry.get("provider") if isinstance(entry.get("provider"), str) else "",
            "target": dict(entry.get("target", {})) if isinstance(entry.get("target"), Mapping) else {},
            "requirements": [
                item for item in requirements if isinstance(item, str)
            ] if isinstance(requirements, list) else [],
        })
    return rows


def flow_calls(document: Mapping[str, Any]) -> set[str]:
    return {
        step["call_flow"]
        for _pointer, step in _flow_step_nodes(document)
        if isinstance(step.get("call_flow"), str)
    }


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _danger_closure(
    flow_id: str,
    index: FlowIndex,
    workspace: Workspace,
    visiting: set[str] | None = None,
) -> set[str]:
    visiting = set(visiting or ())
    if flow_id in visiting:
        return set()
    visiting.add(flow_id)
    flow = index.get(flow_id)
    if flow is None:
        return set()
    danger: set[str] = set()
    for action in flow_actions(flow.document):
        spec = workspace.catalog.get(action)
        if spec is not None and spec.get("danger", "none") != "none":
            danger.add(action)
    for target in flow.calls:
        danger.update(_danger_closure(target, index, workspace, visiting))
    return danger


def _reachable(index: FlowIndex) -> set[str]:
    reachable: set[str] = set()
    pending = [flow.flow_id for flow in index.flows.values() if flow.has_run]
    while pending:
        flow_id = pending.pop()
        if flow_id in reachable or flow_id not in index.flows:
            continue
        reachable.add(flow_id)
        pending.extend(index.flows[flow_id].calls)
    return reachable


def flow_documents(workspace: Workspace, seed_files: Iterable[Path] = ()) -> dict[str, dict[str, Any]]:
    index = FlowIndex.build(workspace.roots, seed_files)
    return {flow.flow_id: flow.document for flow in index.flows.values()}


def build_inventory(
    workspace: Workspace,
    *,
    flow_patterns: Iterable[str] = (),
    suite_patterns: Iterable[str] = (),
    tags: Iterable[str] = (),
) -> dict[str, Any]:
    index = FlowIndex.build(workspace.roots)
    all_documents = {flow.flow_id: flow.document for flow in index.flows.values()}
    flow_patterns = tuple(flow_patterns)
    suite_patterns = tuple(suite_patterns)
    tags = tuple(tags)
    visible: list[Any] = [
        flow for flow in sorted(index.flows.values(), key=lambda item: item.flow_id)
        if matches_flow_filters(
            flow.document,
            flow.flow_id,
            flow_patterns=flow_patterns,
            suite_patterns=suite_patterns,
            tags=tags,
        )
    ]
    visible_ids = {flow.flow_id for flow in visible}
    flows = []
    direct: dict[str, set[str]] = {}
    covers: dict[str, set[str]] = {}
    for flow in visible:
        document = flow.document
        run = document.get("run") if isinstance(document.get("run"), Mapping) else {}
        requirements = run.get("requirements", []) if isinstance(run, Mapping) else []
        contexts = flow_contexts(document)
        requirement_names = [
            item for item in requirements if isinstance(item, str)
        ] if isinstance(requirements, list) else []
        if contexts:
            requirement_names = list(dict.fromkeys(
                item for context in contexts for item in context["requirements"]
            ))
        actions = flow_actions(document)
        flow_cover = flow_covers(document)
        for action in actions:
            direct.setdefault(action, set()).add(flow.flow_id)
        for action in flow_cover:
            covers.setdefault(action, set()).add(flow.flow_id)
        flows.append({
            "id": flow.flow_id,
            "title": document.get("title"),
            "description": document.get("description"),
            "path": _relative(flow.path, workspace.root),
            "runnable": flow.has_run,
            "suite": document.get("suite"),
            "tags": [
                tag for tag in document.get("tags", [])
                if isinstance(tag, str)
            ] if isinstance(document.get("tags"), list) else [],
            "provider": run.get("provider") if isinstance(run, Mapping) else None,
            "contexts": contexts,
            "default_context": (
                run.get("default_context")
                if isinstance(run, Mapping) and isinstance(run.get("default_context"), str)
                else (contexts[0]["name"] if contexts else None)
            ),
            "requirements": requirement_names,
            "covers": sorted(flow_cover),
            "calls": sorted(set(flow.calls)),
            "actions": sorted(actions),
            "danger": sorted(_danger_closure(flow.flow_id, index, workspace)),
        })
    suites = []
    seen_suites: set[str] = set()
    for suite_file in workspace.suite_files:
        suite = load_suite(suite_file)
        if suite.id in seen_suites:
            raise ConfigurationError(f"duplicate suite id {suite.id!r}")
        seen_suites.add(suite.id)
        plan = resolve_suite(suite, all_documents)
        modifiers = {}
        for flow_id in plan.flows:
            modifier = modifier_for(suite, flow_id)
            if modifier is not None:
                modifiers[flow_id] = modifier
        suites.append({
            "id": suite.id,
            "title": suite.document.get("title"),
            "description": suite.document.get("description"),
            "tags": list(suite.tags),
            "path": _relative(suite.path, workspace.root),
            "flows": list(plan.flows),
            "setup": list(plan.setup),
            "teardown": list(plan.teardown),
            "modifiers": modifiers,
        })
    action_rows = workspace.catalog.snapshot()["actions"]
    used = {action: sorted(direct.get(action, set()) | covers.get(action, set())) for action in workspace.catalog.actions}
    coverage = workspace.coverage_policy.evaluate(workspace.catalog.actions, used)
    unreachable = sorted(
        flow_id for flow_id in set(index.flows) - _reachable(index)
        if flow_id in visible_ids
    )
    return {
        "schema": "flowwright.inventory/v1",
        "workspace": _relative(workspace.path, workspace.root) if workspace.path else None,
        "roots": [_relative(path, workspace.root) for path in workspace.roots],
        "flows": flows,
        "suites": suites,
        "actions": action_rows,
        "coverage": {
            "used": used,
            **coverage,
        },
        "duplicates": sorted(index.duplicates),
        "cycles": sorted(index.cycle_members),
        "unreachable": unreachable,
    }


def _node(
    nodes: list[dict[str, Any]],
    node_id: str,
    kind: str,
    step: Mapping[str, Any] | None = None,
    workspace: Workspace | None = None,
) -> None:
    row: dict[str, Any] = {"id": node_id, "kind": kind}
    if step is not None:
        step_id = ir.step_id(step)
        if step_id is not None:
            row["step_id"] = step_id
        description = step.get("description")
        if isinstance(description, str):
            row["description"] = description
        elif isinstance(description, Mapping):
            row["description"] = dict(description)
        assertion = step.get("assert")
        if isinstance(assertion, Mapping) and isinstance(assertion.get("message"), str):
            row["assert_message"] = assertion["message"]
        args = step.get("args")
        if isinstance(args, Mapping):
            row["args"] = dict(args)
        bind = step.get("bind")
        if isinstance(bind, str):
            row["bind"] = bind
        let_name = step.get("let")
        if isinstance(let_name, str):
            row["bind"] = let_name
        action = step.get("call")
        wait = step.get("wait")
        if isinstance(wait, Mapping):
            action = wait.get("call")
            if isinstance(wait.get("args"), Mapping):
                row["args"] = dict(wait["args"])
            if isinstance(wait.get("bind"), str):
                row["bind"] = wait["bind"]
            if isinstance(wait.get("until"), str):
                row["until"] = wait["until"]
        if isinstance(action, str):
            row["action"] = action
            if workspace is not None:
                spec = workspace.catalog.get(action)
                if spec is not None:
                    row["effects"] = spec.get("effects", [])
                    row["danger"] = spec.get("danger", "none")
        await_spec = step.get("await")
        if isinstance(await_spec, Mapping):
            if isinstance(await_spec.get("event"), str):
                row["event"] = await_spec["event"]
            if isinstance(await_spec.get("bind"), str):
                row["bind"] = await_spec["bind"]
        target = step.get("call_flow")
        if isinstance(target, str):
            row["flow"] = target
        context = step.get("context")
        if isinstance(context, str) and context:
            row["context"] = context
    nodes.append(row)


def build_graph(
    document: Mapping[str, Any],
    workspace: Workspace | None = None,
) -> dict[str, Any]:
    flow_id = document.get("id", "<flow>")
    nodes: list[dict[str, Any]] = [{"id": "$", "kind": "flow", "flow": flow_id}]
    edges: list[dict[str, str]] = []
    called_flows: set[str] = set()

    def walk(steps: Any, pointer: str, entry: str, entry_kind: str = "next") -> str:
        if not isinstance(steps, list):
            return entry
        previous = entry
        previous_kind = entry_kind
        for index, step in enumerate(steps):
            if not isinstance(step, Mapping):
                continue
            node_id = f"{pointer}/{index}"
            kind = ir.step_kind(step) or "invalid"
            _node(nodes, node_id, kind, step, workspace)
            edges.append({"from": previous, "to": node_id, "kind": previous_kind})
            if isinstance(step.get("then"), list):
                walk(step["then"], f"{node_id}/then", node_id, "branch")
            if isinstance(step.get("else"), list):
                walk(step["else"], f"{node_id}/else", node_id, "branch")
            if isinstance(step.get("steps"), list):
                walk(step["steps"], f"{node_id}/steps", node_id, "branch")
            if isinstance(step.get("finally"), list):
                walk(step["finally"], f"{node_id}/finally", node_id, "finally")
            parallel = step.get("parallel")
            if isinstance(parallel, Mapping) and isinstance(parallel.get("branches"), list):
                for branch_index, branch in enumerate(parallel["branches"]):
                    if isinstance(branch, Mapping):
                        walk(
                            branch.get("steps"),
                            f"{node_id}/parallel/branches/{branch_index}/steps",
                            node_id,
                            "branch",
                        )
                    else:
                        walk(
                            branch,
                            f"{node_id}/parallel/branches/{branch_index}",
                            node_id,
                            "branch",
                        )
            target = step.get("call_flow")
            if isinstance(target, str):
                called_flows.add(target)
                target_id = f"flow:{target}"
                if not any(node["id"] == target_id for node in nodes):
                    nodes.append({"id": target_id, "kind": "flow_ref", "flow": target})
                edges.append({"from": node_id, "to": target_id, "kind": "call_flow"})
            previous = node_id
            previous_kind = "next"
        return previous

    last = walk(document.get("steps", []), "/steps", "$", "next")
    finally_steps = document.get("finally", [])
    if isinstance(finally_steps, list) and any(isinstance(item, Mapping) for item in finally_steps):
        walk(finally_steps, "/finally", last, "finally")
    return {
        "schema": "flowwright.graph/v1",
        "flow": flow_id,
        "nodes": nodes,
        "edges": edges,
        "actions": sorted(flow_actions(document)),
        "called_flows": sorted(called_flows),
    }


def load_flow(value: str, workspace: Workspace | None = None) -> tuple[dict[str, Any], Workspace | None]:
    """Resolve a path or a Flow id, returning the document and the workspace in effect."""
    path = Path(value)
    if path.is_file():
        try:
            document = source.parse_flow_file(path)
        except (OSError, source.FlowSourceError) as error:
            raise InputError(f"cannot read {value}: {error}") from error
        if not isinstance(document, dict):
            raise InputError(f"{value}: a Flow document must be an object")
        return document, workspace
    if workspace is None:
        raise InputError(f"{value}: not a file, and no --workspace was given")
    index = FlowIndex.build(workspace.roots)
    flow = index.get(value)
    if flow is None:
        raise InputError(f"{value}: Flow not found under the workspace roots")
    return flow.document, workspace
