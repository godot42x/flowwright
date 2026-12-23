"""Matrix expansion, deterministic sharding and shard-result merging.

A matrix is a list of Flows and ordered input axes; each cell is one Flow with one
combination of inputs. Sharding selects cells by their stable global index, so every
shard run is repeatable. Merging recombines shard summaries and rejects duplicate cells
or summaries from a different matrix.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import itertools
import json
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from . import schema
from ._execution import filter_flow_ids, run_matrix_cell
from .catalog import flow_documents
from .errors import ConfigurationError, FlowwrightError, InputError, UsageError
from .evidence import run_directory
from .suite import load_suite, resolve_suite, suite_environment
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
    for cell in cells:
        counts["cells"] += 1
        status = str(cell.get("status", "error"))
        key = status if status in ("passed", "failed", "error") else "error"
        counts[key] += 1
        if cell.get("flaky"):
            counts["flaky"] += 1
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
    return merged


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
    """Run a matrix and return its summary.

    `on_cell(event, cell, row)` is called with `"start"` before each cell and `"end"` after
    it, with the cell's result row on `"end"`. Project runners use it to announce desktop
    ownership without copying the matrix loop.
    """
    if repeat < 1:
        raise UsageError("--repeat must be positive")
    if not 0 <= flake_budget <= 1:
        raise UsageError("--flake-budget must be between 0 and 1")
    workspace = load_workspace(Path(workspace_path))
    matrix_file = Path(matrix_path)
    document = load_matrix(matrix_file)
    flows = flow_documents(workspace)
    suite = None
    suite_file: Path | None = None
    if suite_path is not None:
        suite_file = Path(suite_path)
    elif isinstance(document.get("suite"), str):
        suite_file = matrix_file.resolve().parent / document["suite"]
    if suite_file is not None:
        suite = load_suite(suite_file)
        plan = resolve_suite(suite, flows)
        allowed = set(plan.flows)
        filtered = dict(document)
        filtered["flows"] = [
            flow_id for flow_id in document["flows"] if flow_id in allowed
        ]
        if not filtered["flows"]:
            raise ConfigurationError(
                f"matrix {matrix_path} has no Flow selected by suite {suite.id!r}"
            )
        document = filtered
    filtered_flows = filter_flow_ids(
        document["flows"],
        flows,
        flow_patterns=flow_patterns,
        suite_patterns=suite_patterns,
        tags=tags,
    )
    if len(filtered_flows) != len(document["flows"]):
        document = {**document, "flows": filtered_flows}
    if not document["flows"]:
        raise ConfigurationError(
            f"matrix {matrix_path} has no Flow left after CLI filters"
        )
    cells = expand(document)
    selected_shard = parse_shard(shard) if shard else None
    if selected_shard:
        cells = select_shard(cells, *selected_shard)
    artifact_root = Path(artifacts) if artifacts else workspace.artifact_root
    if artifact_root is None:
        raise UsageError("--artifacts or workspace artifact_root is required")
    matrix_dir = run_directory(
        artifact_root, "matrix", keep=workspace.evidence_policy.keep_runs
    )
    matrix_dir.mkdir(parents=True, exist_ok=True)
    approvals = tuple(allow_danger)
    rows = []
    environment = (
        suite_environment(suite.environment) if suite is not None else contextlib.nullcontext()
    )
    with environment:
        for cell in cells:
            if on_cell is not None:
                on_cell("start", cell, None)
            try:
                row = run_matrix_cell(
                    workspace, flows, cell, matrix_dir, approvals, repeat, suite=suite
                )
            except FlowwrightError as error:
                row = {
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
                    "contexts": [],
                    "flaky": False,
                    "attempts": [],
                    "duration_s": None,
                    "artifacts": None,
                    "error": str(error),
                }
            if on_cell is not None:
                on_cell("end", cell, row)
            rows.append(row)
    summary = summary_document(
        document, rows, shard=selected_shard, flake_budget=flake_budget
    )
    if suite is not None:
        summary["suite"] = {"id": suite.id}
    summary = workspace.redactor.redact(summary)
    summary_path = matrix_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary
