"""Shared flow runtime and matrix-cell execution helpers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .errors import ActionError, UsageError
from .evidence import run_directory, write_evidence
from .fake import FakeActionRegistry, FakeProvider
from .runner import FlowRunner
from .suite import effective_flow, matches_flow_filters, merge_inputs
from .trace import trace_duration_s
from .workspace import ActionCatalog, load_action_registry, load_provider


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
    if not isinstance(run_block, dict) or not isinstance(run_block.get("provider"), str):
        flow_id = document.get("id", "<flow>")
        raise UsageError(
            f"Flow {flow_id!r} has no run.provider; set run.provider or run it through "
            "a suite with defaults.provider"
        )
    provider_name = run_block["provider"]
    declared_capabilities: tuple[str, ...] = ()
    if workspace is not None:
        descriptor = workspace.provider_descriptors.get(provider_name)
        if descriptor is not None:
            problems = descriptor.validate_target(run_block.get("target"))
            if problems:
                raise ActionError(
                    "environment",
                    f"run.target for provider {provider_name!r}: {problems[0]}",
                )
        declared_capabilities = workspace.provider_capabilities.get(provider_name, ())
    if workspace is not None:
        entry = next((item for item in workspace.providers if item.get("id") == provider_name), None)
        if entry is not None and isinstance(entry.get("module"), str):
            provider = load_provider(entry, workspace.root)
        elif provider_name == "fake":
            provider = FakeProvider()
        else:
            raise UsageError(f"provider {provider_name!r} has no module in the workspace")
        actions = load_action_registry(workspace.action_sources, workspace.root)
        if not actions.names():
            if provider_name != "fake":
                raise UsageError(
                    f"workspace Actions provide no registry for provider {provider_name!r}; "
                    "add a module/factory to flowwright.workspace.json"
                )
            actions = FakeActionRegistry()
    else:
        if provider_name != "fake":
            raise UsageError(
                f"provider {provider_name!r} needs a workspace that names its module "
                "(--workspace flowwright.workspace.json)"
            )
        provider = FakeProvider()
        actions = FakeActionRegistry()
    catalog = ActionCatalog.from_snapshot(actions.snapshot())
    return provider_name, provider, actions, catalog, declared_capabilities


def run_matrix_cell(workspace, flows, cell, cell_dir, approvals, repeat: int, suite=None):
    document = flows.get(cell.flow_id)
    metadata = {
        "id": f"{cell.flow_id}#{cell.index}",
        "index": cell.index,
        "flow_id": cell.flow_id,
        "inputs": cell.inputs,
        "status": "error",
        "exit_code": 2,
        "error_category": "infrastructure",
        "cleanup_error": None,
        "cleanup_category": None,
        "failure_capture": None,
        "soft_failures": [],
        "flaky": False,
        "attempts": [],
        "duration_s": None,
        "artifacts": None,
        "error": f"Flow {cell.flow_id!r} is not under the workspace roots",
    }
    if document is None:
        return metadata
    effective = effective_flow(suite, document, cell.flow_id) if suite is not None else document
    cell_inputs = merge_inputs(suite, cell.inputs) if suite is not None else cell.inputs
    attempts = []
    last = None
    for attempt in range(1, repeat + 1):
        (
            provider_name,
            provider,
            actions,
            catalog,
            declared_capabilities,
        ) = load_flow_runtime(workspace, effective)
        directory = run_directory(cell_dir, f"{cell.flow_id}-{cell.index}")
        directory.mkdir(parents=True, exist_ok=True)
        runner = FlowRunner(
            actions,
            {provider_name: provider},
            flows,
            artifacts=directory,
            approvals=approvals,
            redactor=workspace.redactor,
            max_log_bytes=workspace.evidence_policy.max_log_bytes,
            declared_capabilities=declared_capabilities,
        )
        last = runner.run(effective, inputs=cell_inputs)
        write_evidence(
            last,
            effective,
            flows,
            catalog,
            directory,
            provider_name,
            redactor=workspace.redactor,
            policy=workspace.evidence_policy,
        )
        attempts.append({
            "attempt": attempt,
            "status": last.status,
            "exit_code": last.exit_code,
            "error_category": last.error_category,
            "error": last.error,
            "cleanup_error": last.cleanup_error,
            "cleanup_category": last.cleanup_category,
            "failure_capture": last.failure_capture,
            "soft_failures": list(last.soft_failures),
            "duration_s": trace_duration_s(last.trace),
            "artifacts": str(directory),
        })
        if last.passed:
            break
    passed = last is not None and last.status == "passed"
    return {
        "id": f"{cell.flow_id}#{cell.index}",
        "index": cell.index,
        "flow_id": cell.flow_id,
        "inputs": cell.inputs,
        "status": last.status if last is not None else "error",
        "exit_code": last.exit_code if last is not None else 2,
        "error_category": last.error_category if last is not None else None,
        "cleanup_error": last.cleanup_error if last is not None else None,
        "cleanup_category": last.cleanup_category if last is not None else None,
        "failure_capture": last.failure_capture if last is not None else None,
        "soft_failures": list(last.soft_failures) if last is not None else [],
        "flaky": passed and len(attempts) > 1,
        "attempts": attempts,
        "duration_s": attempts[-1]["duration_s"] if attempts else None,
        "artifacts": attempts[-1]["artifacts"] if attempts else None,
        "error": last.error if last is not None else None,
    }
