"""Shared flow runtime and unified suite-plan execution helpers."""

from __future__ import annotations

import copy
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from .contexts import named_context_outcomes_payload, parse_run_contexts
from .errors import ActionError, FlowwrightError, UsageError
from .evidence import run_directory, write_evidence
from .fake import FakeActionRegistry, FakeProvider
from .runner import FlowRunner
from .suite import (
    Suite,
    SuiteCase,
    _expand_patterns,
    _require_runnable,
    _strings,
    effective_flow,
    flow_tags,
    matches_flow_filters,
    merge_inputs,
    modifier_for,
    suite_environment,
)
from .trace import trace_duration_s
from .workspace import ActionCatalog, load_action_registry, load_provider


def status_bucket(status: str) -> str:
    """Classify a case status into passed, failed, error or skipped."""
    if status == "passed":
        return "passed"
    if status in ("failed", "xpassed"):
        return "failed"
    if status in ("skipped", "xfailed", "quarantined"):
        return "skipped"
    return "error"


def flake_rate(flaky: int, total: int) -> float:
    return flaky / total if total else 0.0


def apply_flake_budget(
    exit_code: int, flaky: int, total: int, flake_budget: float
) -> tuple[int, float]:
    """Return the adjusted exit code and the flake rate for a run."""
    rate = flake_rate(flaky, total)
    if exit_code == 0 and rate > flake_budget:
        exit_code = 1
    return exit_code, rate


def validate_repeat(repeat: int) -> None:
    if repeat < 1:
        raise UsageError("--repeat must be positive")


def validate_flake_budget(flake_budget: float) -> None:
    if not 0 <= flake_budget <= 1:
        raise UsageError("--flake-budget must be between 0 and 1")


def validate_run_controls(repeat: int, flake_budget: float) -> None:
    validate_repeat(repeat)
    validate_flake_budget(flake_budget)


def resolve_artifact_root(workspace: Any, artifacts: str | Path | None) -> Path:
    root = Path(artifacts) if artifacts else (
        workspace.artifact_root if workspace is not None else None
    )
    if root is None:
        raise UsageError("--artifacts or workspace artifact_root is required")
    return root


def filter_flow_ids(
    flow_ids: Iterable[str],
    flows: Mapping[str, Mapping[str, Any]],
    *,
    flow_patterns: Iterable[str] = (),
    suite_patterns: Iterable[str] = (),
    tags: Iterable[str] = (),
) -> list[str]:
    flow_patterns = tuple(flow_patterns)
    suite_patterns = tuple(suite_patterns)
    tags = tuple(tags)
    if not (flow_patterns or suite_patterns or tags):
        return list(flow_ids)
    return [
        flow_id
        for flow_id in flow_ids
        if matches_flow_filters(
            flows.get(flow_id, {}),
            flow_id,
            flow_patterns=flow_patterns,
            suite_patterns=suite_patterns,
            tags=tags,
        )
    ]


def load_flow_runtime(workspace, document):
    run_block = document.get("run")
    if (
        not isinstance(run_block, dict)
        or not (isinstance(run_block.get("provider"), str) or "contexts" in run_block)
    ):
        flow_id = document.get("id", "<flow>")
        raise UsageError(
            f"Flow {flow_id!r} has no run.provider; set run.provider or run it through "
            "a suite with defaults.provider"
        )
    contexts = parse_run_contexts(run_block)
    provider_ids: list[str] = []
    for context in contexts.contexts:
        if context.provider not in provider_ids:
            provider_ids.append(context.provider)
    providers: dict[str, Any] = {}
    declared_capabilities: dict[str, tuple[str, ...]] = {}
    if workspace is not None:
        for provider_name in provider_ids:
            descriptor = workspace.provider_descriptors.get(provider_name)
            declared_capabilities[provider_name] = workspace.provider_capabilities.get(
                provider_name, ()
            )
            for context in contexts.contexts:
                if context.provider != provider_name or descriptor is None:
                    continue
                problems = descriptor.validate_target(context.target)
                if problems:
                    label = (
                        "run.target"
                        if contexts.legacy
                        else f"run.contexts.{context.name}.target"
                    )
                    raise ActionError(
                        "environment",
                        f"{label} for provider {provider_name!r}: {problems[0]}",
                    )
            entry = next(
                (item for item in workspace.providers if item.get("id") == provider_name),
                None,
            )
            if entry is not None and isinstance(entry.get("module"), str):
                providers[provider_name] = load_provider(entry, workspace.root)
            elif provider_name == "fake":
                providers[provider_name] = FakeProvider()
            else:
                raise UsageError(
                    f"provider {provider_name!r} has no module in the workspace"
                )
        actions = load_action_registry(workspace.action_sources, workspace.root)
        if not actions.names():
            if any(name != "fake" for name in provider_ids):
                provider_name = next(name for name in provider_ids if name != "fake")
                raise UsageError(
                    f"workspace Actions provide no registry for provider {provider_name!r}; "
                    "add a module/factory to flowwright.workspace.json"
                )
            actions = FakeActionRegistry()
    else:
        for provider_name in provider_ids:
            if provider_name != "fake":
                raise UsageError(
                    f"provider {provider_name!r} needs a workspace that names its module "
                    "(--workspace flowwright.workspace.json)"
                )
            providers[provider_name] = FakeProvider()
            declared_capabilities[provider_name] = ()
        actions = FakeActionRegistry()
    catalog = ActionCatalog.from_snapshot(actions.snapshot())
    default_provider = contexts.get(contexts.default).provider
    return default_provider, providers, actions, catalog, declared_capabilities


def _suite_base(
    flow_id: str,
    role: str,
    document: Mapping[str, Any],
    *,
    case: SuiteCase | None = None,
) -> dict[str, Any]:
    base = {
        "id": flow_id,
        "flow_id": flow_id,
        "role": role,
        "tags": flow_tags(document),
    }
    if case is not None:
        base["id"] = case.id
        base["index"] = case.index
        base["axis_values"] = copy.deepcopy(case.axis_values)
        if case.group is not None:
            base["group"] = case.group
        overrides = {**case.variables, **case.inputs}
        if overrides:
            base["case_inputs"] = copy.deepcopy(overrides)
    return base


def skipped_suite_entry(
    flow_id: str,
    role: str,
    document: Mapping[str, Any],
    *,
    reason: str,
    modifier: str | None = None,
    case: SuiteCase | None = None,
) -> dict[str, Any]:
    return {
        **_suite_base(flow_id, role, document, case=case),
        "status": "skipped",
        "exit_code": 0,
        "flow_status": "skipped",
        "flow_exit_code": None,
        "error_category": None,
        "error": None,
        "cleanup_error": None,
        "cleanup_category": None,
        "failure_capture": None,
        "soft_failures": [],
        "duration_s": None,
        "artifacts": None,
        "modifier": modifier,
        "reason": reason,
    }


def error_suite_entry(
    flow_id: str,
    role: str,
    document: Mapping[str, Any],
    error: FlowwrightError,
    *,
    modifier: str | None = None,
    reason: str | None = None,
    case: SuiteCase | None = None,
) -> dict[str, Any]:
    return {
        **_suite_base(flow_id, role, document, case=case),
        "status": "error",
        "exit_code": 2,
        "flow_status": "error",
        "flow_exit_code": 2,
        "error_category": "infrastructure",
        "error": str(error),
        "cleanup_error": None,
        "cleanup_category": None,
        "failure_capture": None,
        "soft_failures": [],
        "contexts": [],
        "duration_s": None,
        "artifacts": None,
        "modifier": modifier,
        "reason": reason,
    }


def result_suite_entry(
    flow_id: str,
    role: str,
    document: Mapping[str, Any],
    result: Any,
    artifacts: Path,
    *,
    case: SuiteCase | None = None,
) -> dict[str, Any]:
    return {
        **_suite_base(flow_id, role, document, case=case),
        "status": result.status,
        "exit_code": result.exit_code,
        "flow_status": result.status,
        "flow_exit_code": result.exit_code,
        "error_category": result.error_category,
        "error": result.error,
        "cleanup_error": result.cleanup_error,
        "cleanup_category": result.cleanup_category,
        "failure_capture": result.failure_capture,
        "soft_failures": list(result.soft_failures),
        "contexts": named_context_outcomes_payload(result.contexts),
        "duration_s": trace_duration_s(result.trace),
        "artifacts": str(artifacts),
        "modifier": None,
        "reason": None,
    }


def apply_suite_modifier(entry: dict[str, Any], modifier: str | None) -> dict[str, Any]:
    if modifier == "xfail":
        if entry.get("flow_status") == "passed":
            entry["status"] = "xpassed"
            entry["exit_code"] = 1
            entry["reason"] = "expected failure but passed"
            entry["error"] = "unexpected pass: flow is marked xfail"
        else:
            entry["status"] = "xfailed"
            entry["exit_code"] = 0
            entry["reason"] = "expected failure"
        entry["modifier"] = "xfail"
    elif modifier == "quarantine":
        if entry.get("flow_status") != "passed":
            entry["status"] = "quarantined"
            entry["exit_code"] = 0
            entry["reason"] = "quarantined failure"
        entry["modifier"] = "quarantine"
    return entry


def case_inputs(
    suite: Suite,
    case: SuiteCase,
    cli_inputs: Mapping[str, Any] | None,
) -> dict[str, Any]:
    combined: dict[str, Any] = {}
    if case is not None:
        combined.update(copy.deepcopy(case.variables))
        combined.update(copy.deepcopy(case.axis_values))
        combined.update(copy.deepcopy(case.inputs))
    if cli_inputs:
        combined.update(copy.deepcopy(dict(cli_inputs)))
    if not combined:
        return merge_inputs(suite, cli_inputs)
    return merge_inputs(suite, combined)


def _execute_flow_once(
    workspace: Any,
    flows: Mapping[str, Mapping[str, Any]],
    suite: Suite,
    flow_id: str,
    role: str,
    inputs: Mapping[str, Any],
    approvals: tuple[str, ...],
    suite_dir: Path,
    *,
    case: SuiteCase | None = None,
) -> tuple[str, dict[str, Any]]:
    document = flows[flow_id]
    try:
        effective = effective_flow(suite, document, flow_id)
        (
            provider_name,
            providers,
            actions,
            catalog,
            declared_capabilities,
        ) = load_flow_runtime(workspace, effective)
        directory_id = case.id if case is not None else flow_id
        directory = run_directory(suite_dir, f"{role}-{directory_id}")
        directory.mkdir(parents=True, exist_ok=True)
        suite_meta: dict[str, Any] = {"id": suite.id, "role": role}
        if case is not None:
            suite_meta["cell"] = case.id
            suite_meta["axis_values"] = copy.deepcopy(case.axis_values)
        runner = FlowRunner(
            actions,
            providers,
            flows,
            artifacts=directory,
            approvals=approvals,
            redactor=workspace.redactor,
            max_log_bytes=workspace.evidence_policy.max_log_bytes,
            max_value_bytes=workspace.evidence_policy.max_value_bytes,
            declared_capabilities=declared_capabilities,
            execution_context={
                "origin": "suite",
                "pid": os.getpid(),
                "job_id": suite.id,
            },
        )
        result = runner.run(effective, inputs=inputs)
        write_evidence(
            result,
            effective,
            flows,
            catalog,
            directory,
            provider_name,
            extra={"suite": suite_meta},
            redactor=workspace.redactor,
            policy=workspace.evidence_policy,
        )
    except FlowwrightError as error:
        return "error", error_suite_entry(flow_id, role, document, error, case=case)
    return "result", result_suite_entry(flow_id, role, document, result, directory, case=case)


def run_suite_flow(
    workspace: Any,
    flows: Mapping[str, Mapping[str, Any]],
    suite: Suite,
    flow_id: str,
    role: str,
    inputs: Mapping[str, Any],
    approvals: tuple[str, ...],
    suite_dir: Path,
    *,
    modifier: str | None = None,
    case: SuiteCase | None = None,
) -> dict[str, Any]:
    kind, entry = _execute_flow_once(
        workspace, flows, suite, flow_id, role, inputs, approvals, suite_dir, case=case
    )
    if modifier is not None and kind == "result":
        apply_suite_modifier(entry, modifier)
    return entry


def suite_totals(entries: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    totals = {
        "entries": 0,
        "passed": 0,
        "failed": 0,
        "error": 0,
        "skipped": 0,
        "xfailed": 0,
        "xpassed": 0,
        "quarantined": 0,
        "flaky": 0,
    }
    for entry in entries:
        totals["entries"] += 1
        status = str(entry.get("status", "error"))
        if status in totals and status != "entries":
            totals[status] += 1
        if entry.get("flaky"):
            totals["flaky"] += 1
    return totals


def _attempt_summary(attempt: int, entry: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "attempt": attempt,
        "status": entry.get("flow_status", entry.get("status")),
        "exit_code": entry.get("flow_exit_code", entry.get("exit_code")),
        "error_category": entry.get("error_category"),
        "error": entry.get("error"),
        "cleanup_error": entry.get("cleanup_error"),
        "cleanup_category": entry.get("cleanup_category"),
        "failure_capture": entry.get("failure_capture"),
        "soft_failures": list(entry.get("soft_failures") or ()),
        "contexts": list(entry.get("contexts") or ()),
        "duration_s": entry.get("duration_s"),
        "artifacts": entry.get("artifacts"),
    }


def execute_suite_plan(
    workspace: Any,
    flows: Mapping[str, Mapping[str, Any]],
    suite: Suite,
    *,
    cases: Sequence[SuiteCase],
    setup: Sequence[str],
    teardown: Sequence[str],
    cli_inputs: Mapping[str, Any] | None,
    approvals: tuple[str, ...],
    suite_dir: Path,
    repeat: int = 1,
    on_case: Callable[[str, SuiteCase, Mapping[str, Any] | None], None] | None = None,
    collect_attempts: bool = False,
) -> dict[str, Any]:
    validate_repeat(repeat)
    shared_inputs = merge_inputs(suite, cli_inputs)
    expose_cases = bool(suite.axes or suite.cases or suite.groups)
    entries: list[dict[str, Any]] = []
    setup_entries: list[dict[str, Any]] = []
    teardown_entries: list[dict[str, Any]] = []
    case_entries: list[dict[str, Any]] = []

    def notify(
        event: str, case: SuiteCase, row: Mapping[str, Any] | None
    ) -> None:
        if on_case is not None:
            on_case(event, case, row)

    def run_case(case: SuiteCase) -> None:
        notify("start", case, None)
        flow_id = case.flow_id
        entry_case = case if expose_cases else None
        case_id = case.id if case.id != flow_id else None
        modifier = modifier_for(suite, flow_id, case_id)
        if modifier == "skip":
            entry = skipped_suite_entry(
                flow_id,
                "flow",
                flows[flow_id],
                reason="suite skip",
                modifier="skip",
                case=entry_case,
            )
        else:
            inputs = case_inputs(suite, case, cli_inputs)
            attempts: list[dict[str, Any]] = []
            final_entry: dict[str, Any] | None = None
            final_kind = "error"
            raw_passed = False
            for attempt in range(1, repeat + 1):
                kind, attempt_entry = _execute_flow_once(
                    workspace,
                    flows,
                    suite,
                    flow_id,
                    "flow",
                    inputs,
                    approvals,
                    suite_dir,
                    case=entry_case,
                )
                if collect_attempts or repeat > 1:
                    attempts.append(_attempt_summary(attempt, attempt_entry))
                final_entry = attempt_entry
                final_kind = kind
                raw_passed = (
                    kind == "result"
                    and attempt_entry.get("flow_status") == "passed"
                )
                if raw_passed:
                    break
            assert final_entry is not None
            if modifier is not None and final_kind == "result":
                apply_suite_modifier(final_entry, modifier)
            if collect_attempts or repeat > 1:
                final_entry["attempts"] = attempts
                final_entry["flaky"] = bool(
                    raw_passed and len(attempts) > 1
                )
            entry = final_entry
        case_entries.append(entry)
        entries.append(entry)
        notify("end", case, entry)

    def skip_cases(skipped: Sequence[SuiteCase], reason: str) -> None:
        for case in skipped:
            notify("start", case, None)
            entry = skipped_suite_entry(
                case.flow_id,
                "flow",
                flows[case.flow_id],
                reason=reason,
                case=case if expose_cases else None,
            )
            case_entries.append(entry)
            entries.append(entry)
            notify("end", case, entry)

    group_list = list(suite.groups)
    declared_group_ids = {str(group.get("id")) for group in group_list}
    for case in cases:
        if case.group is not None and case.group not in declared_group_ids:
            raise UsageError(f"suite case {case.id!r} references unknown group {case.group!r}")

    with suite_environment(suite.environment):
        setup_failed = False
        for flow_id in setup:
            entry = run_suite_flow(
                workspace,
                flows,
                suite,
                flow_id,
                "setup",
                shared_inputs,
                approvals,
                suite_dir,
            )
            setup_entries.append(entry)
            entries.append(entry)
            if entry["status"] != "passed":
                setup_failed = True
                break
        if setup_failed:
            skip_cases(cases, "setup failed")
        else:
            for group in group_list:
                group_id = str(group.get("id"))
                group_cases = [case for case in cases if case.group == group_id]
                if not group_cases:
                    continue
                group_setup = _expand_patterns(
                    _strings(group.get("setup")), flows, f"group {group_id} setup"
                )
                group_teardown = _expand_patterns(
                    _strings(group.get("teardown")), flows, f"group {group_id} teardown"
                )
                for lifecycle_id in (*group_setup, *group_teardown):
                    _require_runnable(
                        suite, lifecycle_id, flows[lifecycle_id], f"group {group_id} lifecycle"
                    )
                group_variables = (
                    group.get("variables") if isinstance(group.get("variables"), Mapping) else {}
                )
                group_inputs = merge_inputs(
                    suite,
                    {**dict(group_variables), **dict(cli_inputs or {})},
                )
                group_environment = (
                    group.get("environment")
                    if isinstance(group.get("environment"), Mapping)
                    else {}
                )
                with suite_environment(group_environment):
                    group_setup_failed = False
                    for flow_id in group_setup:
                        entry = run_suite_flow(
                            workspace,
                            flows,
                            suite,
                            flow_id,
                            "group-setup",
                            group_inputs,
                            approvals,
                            suite_dir,
                        )
                        entry["group"] = group_id
                        entries.append(entry)
                        if entry["status"] != "passed":
                            group_setup_failed = True
                            break
                    if group_setup_failed:
                        skip_cases(group_cases, "group setup failed")
                    else:
                        for case in group_cases:
                            run_case(case)
                    for flow_id in group_teardown:
                        entry = run_suite_flow(
                            workspace,
                            flows,
                            suite,
                            flow_id,
                            "group-teardown",
                            group_inputs,
                            approvals,
                            suite_dir,
                        )
                        entry["group"] = group_id
                        entries.append(entry)
            for case in cases:
                if case.group is None:
                    run_case(case)
        for flow_id in teardown:
            entry = run_suite_flow(
                workspace,
                flows,
                suite,
                flow_id,
                "teardown",
                shared_inputs,
                approvals,
                suite_dir,
            )
            teardown_entries.append(entry)
            entries.append(entry)
    exit_code = max((int(entry["exit_code"]) for entry in entries), default=0)
    return {
        "entries": entries,
        "setup": setup_entries,
        "teardown": teardown_entries,
        "cases": case_entries,
        "exit_code": exit_code,
    }
