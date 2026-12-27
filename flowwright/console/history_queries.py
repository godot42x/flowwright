"""Run history scanning and pruning queries."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..history import HISTORY_SCHEMA, history_report, prune_history
from .common import ConsoleError


class HistoryQueriesMixin:
    def runs(self) -> dict[str, Any]:
        return {"schema": "flowwright.console.runs/v1", "runs": self._run_rows()}
    def history(self) -> dict[str, Any]:
        root = self.workspace.artifact_root
        if root is None:
            return {
                "schema": HISTORY_SCHEMA,
                "root": None,
                "total": 0,
                "total_bytes": 0,
                "by_kind": {},
                "entries": [],
            }
        if not root.is_dir():
            return {
                "schema": HISTORY_SCHEMA,
                "root": str(root.resolve()),
                "total": 0,
                "total_bytes": 0,
                "by_kind": {},
                "entries": [],
            }
        return history_report(root)
    def prune_history(self, document: Mapping[str, Any]) -> dict[str, Any]:
        unknown = set(document) - {"older_than_days", "keep", "kinds", "dry_run"}
        if unknown:
            raise ConsoleError(400, f"unknown prune field(s): {sorted(unknown)!r}")
        root = self.workspace.artifact_root
        if root is None:
            raise ConsoleError(400, "workspace has no artifact_root")
        if not root.is_dir():
            raise ConsoleError(400, f"artifacts directory does not exist: {root}")
        kinds = document.get("kinds")
        if kinds is not None and not isinstance(kinds, list):
            raise ConsoleError(400, "'kinds' must be a list of run/suite/matrix")
        dry_run = document.get("dry_run", False)
        if not isinstance(dry_run, bool):
            raise ConsoleError(400, "'dry_run' must be a boolean")
        try:
            return prune_history(
                root,
                older_than_days=document.get("older_than_days"),
                keep=document.get("keep"),
                kinds=kinds,
                dry_run=dry_run,
            )
        except ValueError as error:
            raise ConsoleError(400, str(error)) from error
