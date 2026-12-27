"""Execution queue service API: validate requests and own job state."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..workspace import Workspace
from .common import ConsoleError
from .executor import ConsoleExecutor


class ExecutionServiceMixin:
    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace
        self.redactor = workspace.redactor
        from ..catalog import build_inventory
        self.inventory = build_inventory(workspace)
        self._flows = {row["id"]: row for row in self.inventory["flows"]}
        self._collection_cache: list[dict[str, Any]] | None = None
        self._executor: ConsoleExecutor | None = None
        if workspace.path is not None and workspace.artifact_root is not None:
            self._executor = ConsoleExecutor(workspace, self._flows)

    def _execution_unavailable_reason(self) -> str | None:
        if self.workspace.path is None:
            return "workspace was not loaded from a file"
        if self.workspace.artifact_root is None:
            return "workspace has no artifact_root"
        return None
    def executions(self) -> dict[str, Any]:
        if self._executor is None:
            reason = self._execution_unavailable_reason()
            return {
                "schema": "flowwright.console.executions/v1",
                "available": False,
                "reason": reason,
                "active": None,
                "recent": [],
            }
        document = self._executor.executions()
        document["available"] = True
        document["reason"] = None
        return document
    def execution_detail(self, job_id: str) -> dict[str, Any]:
        if self._executor is None:
            raise ConsoleError(404, f"unknown execution: {job_id}")
        return {
            "schema": "flowwright.console.execution/v1",
            "execution": self._executor.execution(job_id),
        }
    def start_execution(self, document: Mapping[str, Any]) -> dict[str, Any]:
        if self._executor is None:
            raise ConsoleError(400, self._execution_unavailable_reason() or "execution unavailable")
        raw_flows = document.get("flows")
        if not isinstance(raw_flows, list) or not raw_flows:
            raise ConsoleError(400, "execution body needs a non-empty 'flows' list")
        if len(raw_flows) > 1000:
            raise ConsoleError(400, "too many Flows in one execution")
        flows: list[str] = []
        seen: set[str] = set()
        for value in raw_flows:
            if not isinstance(value, str) or not value:
                raise ConsoleError(400, "each Flow id must be a non-empty string")
            if value in seen:
                raise ConsoleError(400, f"duplicate Flow in execution: {value}")
            seen.add(value)
            row = self._flows.get(value)
            if row is None:
                raise ConsoleError(404, f"unknown Flow: {value}")
            if not row.get("runnable"):
                raise ConsoleError(400, f"Flow {value!r} is reusable and cannot be run directly")
            if not isinstance(row.get("provider"), str) or not row["provider"]:
                if not row.get("contexts"):
                    raise ConsoleError(
                        400, f"Flow {value!r} has no run.provider or run.contexts"
                    )
            flows.append(value)
        allowed: list[str] = []
        for flow_id in flows:
            for action in self._flows[flow_id].get("danger", []):
                spec = self.workspace.catalog.get(action)
                if (
                    isinstance(spec, Mapping)
                    and spec.get("danger") == "destructive"
                    and action not in allowed
                ):
                    allowed.append(action)
        raw_approvals = document.get("approvals", [])
        if raw_approvals is None:
            raw_approvals = []
        if not isinstance(raw_approvals, list):
            raise ConsoleError(400, "'approvals' must be a list of Action names")
        approvals: list[str] = []
        for value in raw_approvals:
            if not isinstance(value, str) or not value:
                raise ConsoleError(400, "each approval must be a non-empty Action name")
            if value not in allowed:
                raise ConsoleError(
                    400,
                    f"approval {value!r} is not a destructive Action of the selected Flows",
                )
            if value not in approvals:
                approvals.append(value)
        return self._executor.submit(flows, approvals)
    def close(self) -> None:
        if self._executor is not None:
            self._executor.close()
