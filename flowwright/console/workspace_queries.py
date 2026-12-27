"""Workspace overview, collection and Flow detail queries."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from .. import fmt, ir, schema, source
from ..catalog import build_graph, build_inventory, flow_documents, iter_steps, load_flow
from ..errors import FlowwrightError, InputError
from ..history import HISTORY_SCHEMA, history_report, prune_history
from ..lint import lint_files
from ..matrix import SUMMARY_SCHEMA as MATRIX_SUMMARY_SCHEMA, load_matrix
from ..otel import build_document, validate as validate_otel
from ..suite import SUMMARY_SCHEMA as SUITE_SUMMARY_SCHEMA, load_suite, resolve_suite
from ..trace import TraceEvent
from .common import ConsoleError, Response, _display_relative, _read_json, _read_trace, _tail, _text_value
from .instances_service import InstanceService


class WorkspaceQueriesMixin:
    def overview(self) -> dict[str, Any]:
        flows = self.inventory["flows"]
        runs = self._run_rows()
        matrices = self._matrix_rows()
        suite_results = self._suite_result_rows()
        by_status: dict[str, int] = {}
        for run in runs:
            key = str(run.get("status") or "unknown")
            by_status[key] = by_status.get(key, 0) + 1
        return {
            "schema": "flowwright.console.overview/v1",
            "workspace": {
                "root": str(self.workspace.root),
                "path": str(self.workspace.path) if self.workspace.path else None,
                "roots": [str(path) for path in self.workspace.roots],
                "artifact_root": str(self.workspace.artifact_root)
                if self.workspace.artifact_root
                else None,
                "registry_version": self.workspace.catalog.registry_version,
            },
            "flows": {
                "total": len(flows),
                "runnable": sum(1 for flow in flows if flow["runnable"]),
                "reusable": sum(1 for flow in flows if not flow["runnable"]),
                "unreachable": self.inventory["unreachable"],
                "duplicates": self.inventory["duplicates"],
                "cycles": self.inventory["cycles"],
            },
            "actions": {
                "total": len(self.inventory["actions"]),
                "required_uncovered": self.inventory["coverage"]["required_uncovered"],
                "waived": self.inventory["coverage"]["waived"],
                "expired_waivers": self.inventory["coverage"]["expired_waivers"],
                "unmatched_required": self.inventory["coverage"]["unmatched_required"],
            },
            "suites": {
                "total": len(self.inventory["suites"]),
                "ids": [suite["id"] for suite in self.inventory["suites"]],
                "items": self.inventory["suites"],
            },
            "runs": {
                "total": len(runs),
                "by_status": by_status,
                "recent": runs[:8],
            },
            "matrices": {
                "total": len(matrices),
                "items": matrices[:8],
            },
            "suite_results": {
                "total": len(suite_results),
                "items": suite_results[:8],
            },
            "test_plans": {
                "total": len(matrices) + len(suite_results),
                "items": self.test_plans()["plans"][:8],
            },
        }
    def collections(self) -> dict[str, Any]:
        if self._collection_cache is None:
            self._collection_cache = self._collection_rows()
        return {
            "schema": "flowwright.console.collections/v1",
            "collections": self._collection_cache,
        }
    def _collection_dirs(self) -> list[Path]:
        seen: set[Path] = set()
        directories: list[Path] = []
        candidates: list[Path] = []
        if self.workspace.path is not None:
            candidates.append(self.workspace.path.parent / "suites")
        for root in self.workspace.roots:
            candidates.append(root)
            candidates.append(root.parent / "suites")
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                resolved = candidate
            if resolved in seen or not resolved.is_dir():
                continue
            seen.add(resolved)
            directories.append(resolved)
        return directories
    def _collection_rows(self) -> list[dict[str, Any]]:
        known = set(self._flows)
        rows: list[dict[str, Any]] = []
        suite_ids: set[str] = set()
        for suite in self.inventory.get("suites", []):
            if not isinstance(suite, Mapping):
                continue
            suite_id = str(suite.get("id") or "")
            suite_ids.add(suite_id)
            flows = [flow_id for flow_id in suite.get("flows", []) if flow_id in known]
            rows.append({
                "kind": "suite",
                "legacy_matrix": False,
                "id": suite_id,
                "key": f"suite:{suite.get('path') or suite_id}",
                "title": suite_id,
                "path": suite.get("path"),
                "tags": list(suite.get("tags", [])),
                "flows": flows,
                "flow_count": len(flows),
            })
        directories = self._collection_dirs()
        documents: dict[str, dict[str, Any]] | None = None
        for directory in directories:
            for path in sorted(directory.glob("*.suite.json")):
                try:
                    suite = load_suite(path)
                except FlowwrightError:
                    continue
                if suite.id in suite_ids:
                    continue
                suite_ids.add(suite.id)
                if documents is None:
                    documents = flow_documents(self.workspace)
                try:
                    plan = resolve_suite(suite, documents)
                    flows = [flow_id for flow_id in plan.flows if flow_id in known]
                except FlowwrightError:
                    flows = []
                relative = _display_relative(path, self.workspace.root)
                rows.append({
                    "kind": "suite",
                    "legacy_matrix": False,
                    "id": suite.id,
                    "key": f"suite:{relative}",
                    "title": suite.id,
                    "path": relative,
                    "tags": list(suite.tags),
                    "flows": flows,
                    "flow_count": len(flows),
                })
        for directory in directories:
            for path in sorted(directory.glob("*.matrix.json")):
                try:
                    document = load_matrix(path)
                except FlowwrightError:
                    continue
                relative = _display_relative(path, self.workspace.root)
                matrix_id = path.name[: -len(".matrix.json")]
                flows = [
                    flow_id for flow_id in document.get("flows", [])
                    if isinstance(flow_id, str) and flow_id in known
                ]
                axes = [
                    str(axis.get("name"))
                    for axis in document.get("axes", [])
                    if isinstance(axis, Mapping) and isinstance(axis.get("name"), str)
                ]
                rows.append({
                    "kind": "suite",
                    "legacy_matrix": True,
                    "source": "matrix",
                    "id": matrix_id,
                    "key": f"suite:{relative}",
                    "title": matrix_id,
                    "path": relative,
                    "tags": [],
                    "axes": axes,
                    "flows": flows,
                    "flow_count": len(flows),
                })
        rows.sort(key=lambda row: (str(row.get("id")), str(row.get("key"))))
        return rows
    def instances(self) -> dict[str, Any]:
        return InstanceService(self.workspace).snapshot()

    def start_instance(self, document: Mapping[str, Any]) -> dict[str, Any]:
        return InstanceService(self.workspace).start(document)

    def stop_instance(self, document: Mapping[str, Any]) -> dict[str, Any]:
        return InstanceService(self.workspace).stop(document)

    def sweep_instances(self, document: Mapping[str, Any]) -> dict[str, Any]:
        return InstanceService(self.workspace).sweep(document)

    def flow_detail(self, flow_id: str) -> dict[str, Any]:
        row = self._flows.get(flow_id)
        if row is None:
            raise ConsoleError(404, f"unknown Flow: {flow_id}")
        try:
            document, _ = load_flow(flow_id, self.workspace)
        except InputError as error:
            raise ConsoleError(404, str(error)) from error
        return {
            "schema": "flowwright.console.flow/v1",
            "path": row["path"],
            "inventory": row,
            "flow": document,
            "graph": build_graph(document, self.workspace),
        }
