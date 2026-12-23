"""Legacy matrix compatibility input, deterministic sharding and shard result merging.

A matrix document is accepted by the `matrix` command and expanded into suite axes cases;
execution, lifecycle, modifiers, defaults, variables and environment come from the unified
suite plan engine. This module keeps the legacy document/summary shape plus sharding,
repeat/flake-budget accounting and shard summary merging.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import itertools
import json
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from . import schema
from ._execution import execute_suite_plan, filter_flow_ids
from .catalog import flow_documents
from .errors import ConfigurationError, InputError, UsageError
from .evidence import run_directory
from .suite import (
    Suite,
    SuiteCase,
    expand as expand_suite_cases,
    load_suite,
    resolve_suite,
)
from .workspace import load_workspace

SCHEMA = "flowwright.matrix/v1"
SUMMARY_SCHEMA = "flowwright.matrix-summary/v1"


@dataclasses.dataclass(frozen=True)
class MatrixCell:
    index: int
    flow_id: str
    inputs: dict[str, Any]


def load_matrix(path: Path) -> dict[str, Any]:
    path = Path(path)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise InputError(f"cannot read matrix {path}: {error}") from error
    except json.JSONDecodeError as error:
        raise ConfigurationError(f"{path}:{error.lineno}:{error.colno}: invalid JSON: {error.msg}") from error
    findings = schema.validate(document, "matrix")
    if findings:
        first = findings[0]
        raise ConfigurationError(f"{path}{first.pointer}: {first.code} {first.message}")
    names = [axis.get("name") for axis in document.get("axes", [])]
    if len(names) != len(set(names)):
        raise ConfigurationError(f"{path}: matrix axis names must be unique: {names}")
    return document


def matrix_id(document: Mapping[str, Any]) -> str:
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def expand(document: Mapping[str, Any]) -> list[MatrixCell]:
    axes = document.get("axes", [])
    names = [axis["name"] for axis in axes]
    combinations = list(itertools.product(*(axis["values"] for axis in axes))) if axes else [()]
    cells: list[MatrixCell] = []
    for flow_id in document["flows"]:
        for combination in combinations:
            cells.append(MatrixCell(len(cells), str(flow_id), dict(zip(names, combination))))
    return cells


def parse_shard(value: str) -> tuple[int, int]:
    if "/" not in value:
        raise UsageError("--shard expects I/N (1-based)")
    raw_index, raw_count = value.split("/", 1)
    try:
        index, count = int(raw_index), int(raw_count)
    except ValueError as error:
        raise UsageError(f"--shard expects integer I/N, got {value!r}") from error
    if count < 1 or index < 1 or index > count:
        raise UsageError(f"--shard must satisfy 1 <= I <= N, got {value!r}")
    return index, count


def select_shard(cells: Iterable[MatrixCell], index: int, count: int) -> list[MatrixCell]:
    return [cell for cell in cells if cell.index % count == index - 1]


def totals(cells: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts = {"cells": 0, "passed": 0, "failed": 0, "error": 0, "flaky": 0}
    extra: dict[str, int] = {}
    for cell in cells:
        counts["cells"] += 1
        status = str(cell.get("status", "error"))
        if status == "passed":
            counts["passed"] += 1
        elif status in ("failed", "xpassed"):
            counts["failed"] += 1
        elif status == "error":
            counts["error"] += 1
        elif status in ("skipped", "xfailed", "quarantined"):
            extra[status] = extra.get(status, 0) + 1
        else:
            counts["error"] += 1
        if cell.get("flaky"):
            counts["flaky"] += 1
    counts.update(extra)
    return counts


def exit_code_for(cells: Iterable[Mapping[str, Any]], flake_budget: float) -> int:
    codes = [int(cell.get("exit_code", 2)) for cell in cells]
    code = max(codes, default=0)
    counts = totals(cells)
    flake_rate = counts["flaky"] / counts["cells"] if counts["cells"] else 0.0
    if code == 0 and flake_rate > flake_budget:
        code = 1
    return code


def summary_document(
    document: Mapping[str, Any],
    cells: list[dict[str, Any]],
    *,
    shard: tuple[int, int] | None,
    flake_budget: float,
) -> dict[str, Any]:
    counts = totals(cells)
    flake_rate = counts["flaky"] / counts["cells"] if counts["cells"] else 0.0
    return {
        "schema": SUMMARY_SCHEMA,
        "matrix_id": matrix_id(document),
        "matrix": {
            "flows": list(document["flows"]),
            "axes": document.get("axes", []),
        },
        "shard": None if shard is None else {"index": shard[0], "count": shard[1]},
        "cells": cells,
        "totals": counts,
        "flake_budget": flake_budget,
        "flake_rate": flake_rate,
        "exit_code": exit_code_for(cells, flake_budget),
    }


def merge_summaries(documents: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    documents = list(documents)
    if not documents:
        raise UsageError("--merge needs at least one summary")
    first = documents[0]
    matrix = first.get("matrix_id")
    budget = float(first.get("flake_budget", 0.0))
    cells: dict[str, dict[str, Any]] = {}
    shards: list[dict[str, Any]] = []
    lifecycles: list[Mapping[str, Any]] = []
    lifecycle_exit = 0
    for document in documents:
        if document.get("schema") != SUMMARY_SCHEMA:
            raise ConfigurationError(f"not a matrix summary: {document.get('schema')!r}")
        if document.get("matrix_id") != matrix:
            raise ConfigurationError(
                "cannot merge summaries from different matrices "
                f"({matrix} vs {document.get('matrix_id')})"
            )
        if float(document.get("flake_budget", 0.0)) != budget:
            raise ConfigurationError("cannot merge summaries with different flake budgets")
        if document.get("shard"):
            shards.append(document["shard"])
        for cell in document.get("cells", []):
            cell_id = str(cell.get("id"))
            if cell_id in cells:
                raise ConfigurationError(f"cell {cell_id!r} appears in more than one summary")
            cells[cell_id] = dict(cell)
        lifecycle = document.get("lifecycle")
        if isinstance(lifecycle, Mapping):
            lifecycles.append(lifecycle)
            for phase in ("setup", "teardown"):
                entries = lifecycle.get(phase)
                if not isinstance(entries, list):
                    continue
                for entry in entries:
                    if isinstance(entry, Mapping):
                        lifecycle_exit = max(
                            lifecycle_exit, int(entry.get("exit_code", 0) or 0)
                        )
    ordered = sorted(cells.values(), key=lambda cell: int(cell.get("index", 0)))
    merged = summary_document(
        {
            "flows": first.get("matrix", {}).get("flows", []),
            "axes": first.get("matrix", {}).get("axes", []),
        },
        ordered,
        shard=None,
        flake_budget=budget,
    )
    merged["matrix_id"] = matrix
    merged["shards"] = shards
    if lifecycles:
        merged["lifecycle"] = {
            phase: [
                dict(entry)
                for lifecycle in lifecycles
                for entry in lifecycle.get(phase, [])
                if isinstance(entry, Mapping)
            ]
            for phase in ("setup", "teardown")
        }
    if lifecycle_exit:
        merged["exit_code"] = max(int(merged["exit_code"]), lifecycle_exit)
    return merged


def _effective_suite(
    document: Mapping[str, Any],
    matrix_path: Path,
    suite: Suite | None,
    matrix_flows: list[str],
    axes: list[dict[str, Any]],
) -> Suite:
    copied_axes = tuple(copy.deepcopy(axis) for axis in axes)
    if suite is None:
        return Suite(
            path=matrix_path,
            document=dict(document),
            id=f"matrix:{matrix_path.stem}",
            tags=(),
            flows=tuple(matrix_flows),
            axes=copied_axes,
            exclude=(),
            flow_tags=(),
            flow_suite=None,
            defaults={},
            variables={},
            environment={},
            setup=(),
            teardown=(),
            skip=(),
            xfail=(),
            quarantine=(),
        )
    return dataclasses.replace(
        suite,
        path=matrix_path,
        flows=tuple(matrix_flows),
        axes=copied_axes,
    )


def _cell_from_entry(case: SuiteCase, entry: Mapping[str, Any]) -> dict[str, Any]:
    cell: dict[str, Any] = {
        "id": f"{case.flow_id}#{case.index}",
        "index": case.index,
        "flow_id": case.flow_id,
        "inputs": copy.deepcopy(case.axis_values),
        "status": entry.get("status", "error"),
        "exit_code": int(entry.get("exit_code", 2)),
        "error_category": entry.get("error_category"),
        "cleanup_error": entry.get("cleanup_error"),
        "cleanup_category": entry.get("cleanup_category"),
        "failure_capture": entry.get("failure_capture"),
        "soft_failures": list(entry.get("soft_failures") or ()),
        "contexts": list(entry.get("contexts") or ()),
        "flaky": bool(entry.get("flaky", False)),
        "attempts": list(entry.get("attempts") or []),
        "duration_s": entry.get("duration_s"),
        "artifacts": entry.get("artifacts"),
        "error": entry.get("error"),
    }
    if entry.get("modifier") is not None:
        cell["modifier"] = entry["modifier"]
    if entry.get("reason") is not None:
        cell["reason"] = entry["reason"]
    return cell


def execute_matrix(
    workspace_path: str | Path,
    matrix_path: str | Path,
    *,
    artifacts: str | Path | None = None,
    shard: str | None = None,
    repeat: int = 1,
    flake_budget: float = 0.0,
    allow_danger: Iterable[str] = (),
    suite_path: str | Path | None = None,
    flow_patterns: Iterable[str] = (),
    suite_patterns: Iterable[str] = (),
    tags: Iterable[str] = (),
    on_cell: Callable[[str, Any, dict[str, Any] | None], None] | None = None,
) -> dict[str, Any]:
    """Run a legacy matrix document through the unified suite + axes plan engine.

    `on_cell(event, cell, row)` is called with `"start"` before each cell and `"end"`
    after it, with the same matrix-cell row returned in `cells`. The legacy matrix
    document is a compatibility input: its flows/axes are executed as a suite plan, so a
    referenced suite's setup/teardown, modifiers, defaults, variables and environment
    apply consistently.
    """
    if repeat < 1:
        raise UsageError("--repeat must be positive")
    if not 0 <= flake_budget <= 1:
        raise UsageError("--flake-budget must be between 0 and 1")
    workspace = load_workspace(Path(workspace_path))
    matrix_file = Path(matrix_path)
    document = load_matrix(matrix_file)
    flows = flow_documents(workspace)
    suite: Suite | None = None
    suite_file: Path | None = None
    if suite_path is not None:
        suite_file = Path(suite_path)
    elif isinstance(document.get("suite"), str):
        suite_file = matrix_file.resolve().parent / document["suite"]
    if suite_file is not None:
        suite = load_suite(suite_file)
        suite_plan = resolve_suite(suite, flows)
        allowed = set(suite_plan.flows)
        matrix_flows = [
            flow_id for flow_id in document["flows"] if flow_id in allowed
        ]
        if not matrix_flows:
            raise ConfigurationError(
                f"matrix {matrix_path} has no Flow selected by suite {suite.id!r}"
            )
    else:
        matrix_flows = [str(flow_id) for flow_id in document["flows"]]
    matrix_flows = filter_flow_ids(
        matrix_flows,
        flows,
        flow_patterns=flow_patterns,
        suite_patterns=suite_patterns,
        tags=tags,
    )
    if not matrix_flows:
        raise ConfigurationError(
            f"matrix {matrix_path} has no Flow left after CLI filters"
        )
    if "axes" in document:
        raw_axes = document.get("axes", [])
    elif suite is not None:
        raw_axes = list(suite.axes)
    else:
        raw_axes = []
    axes = [
        copy.deepcopy(axis) for axis in raw_axes if isinstance(axis, Mapping)
    ]
    effective_suite = _effective_suite(
        document, matrix_file, suite, matrix_flows, axes
    )
    plan = resolve_suite(effective_suite, flows)
    cases = expand_suite_cases(effective_suite, flows, flow_ids=plan.flows)
    selected_shard = parse_shard(shard) if shard else None
    if selected_shard:
        cases = select_shard(cases, *selected_shard)
    artifact_root = Path(artifacts) if artifacts else workspace.artifact_root
    if artifact_root is None:
        raise UsageError("--artifacts or workspace artifact_root is required")
    matrix_dir = run_directory(
        artifact_root, "matrix", keep=workspace.evidence_policy.keep_runs
    )
    matrix_dir.mkdir(parents=True, exist_ok=True)
    approvals = tuple(allow_danger)

    def handle_case(
        event: str, case: SuiteCase, entry: Mapping[str, Any] | None
    ) -> None:
        if on_cell is None:
            return
        cell = MatrixCell(case.index, case.flow_id, dict(case.axis_values))
        if event == "start":
            on_cell("start", cell, None)
        elif entry is not None:
            on_cell("end", cell, _cell_from_entry(case, entry))

    result = execute_suite_plan(
        workspace,
        flows,
        effective_suite,
        cases=cases,
        setup=plan.setup if cases else (),
        teardown=plan.teardown if cases else (),
        cli_inputs=None,
        approvals=approvals,
        suite_dir=matrix_dir,
        repeat=repeat,
        on_case=handle_case,
        collect_attempts=True,
    )
    cells = [
        _cell_from_entry(case, entry)
        for case, entry in zip(cases, result["cases"])
    ]
    summary_document_input = dict(document)
    summary_document_input["flows"] = list(plan.flows)
    if "axes" in document or axes:
        summary_document_input["axes"] = axes
    summary = summary_document(
        summary_document_input,
        cells,
        shard=selected_shard,
        flake_budget=flake_budget,
    )
    if suite is not None:
        summary["suite"] = {"id": suite.id}
    if result["setup"] or result["teardown"]:
        summary["lifecycle"] = {
            "setup": result["setup"],
            "teardown": result["teardown"],
        }
    if result["exit_code"] > summary["exit_code"]:
        summary["exit_code"] = result["exit_code"]
    summary = workspace.redactor.redact(summary)
    summary_path = matrix_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return summary
