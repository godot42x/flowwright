"""Flow editor document endpoints (schema and canonical lint-gated save)."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .. import fmt, ir, schema, source
from ..catalog import build_graph, build_inventory
from ..lint import lint_files
from .common import ConsoleError


class EditorDocumentsMixin:
    def editor_schema(self) -> dict[str, Any]:
        flow_schema = schema.load_schema("flow")
        return {
            "schema": "flowwright.console.editor/v1",
            "kinds": list(ir.NODE_KINDS),
            "step": flow_schema.get("$defs", {}).get("step", {}),
            "assertion": flow_schema.get("$defs", {}).get("assertion", {}),
            "actions": self.workspace.catalog.snapshot().get("actions", []),
        }
    def _flow_file_path(self, flow_id: str) -> tuple[Path, dict[str, Any]]:
        row = self._flows.get(flow_id)
        if row is None:
            raise ConsoleError(404, f"unknown Flow: {flow_id}")
        if self.workspace.path is None:
            raise ConsoleError(400, "workspace was not loaded from a file")
        relative = row.get("path")
        if not isinstance(relative, str) or not relative:
            raise ConsoleError(400, f"Flow {flow_id!r} has no workspace-relative path")
        root = self.workspace.root.resolve()
        path = (root / relative).resolve()
        try:
            path.relative_to(root)
        except ValueError as error:
            raise ConsoleError(400, "Flow path escapes the workspace root") from error
        if not path.is_file():
            raise ConsoleError(404, f"Flow file not found: {relative}")
        return path, row
    def flow_document(self, flow_id: str) -> dict[str, Any]:
        path, row = self._flow_file_path(flow_id)
        try:
            document = source.parse_flow_file(path)
        except (OSError, source.FlowSourceError) as error:
            raise ConsoleError(400, f"cannot read Flow {flow_id!r}: {error}") from error
        if not isinstance(document, dict):
            raise ConsoleError(400, f"Flow {flow_id!r} document must be an object")
        source_format = source.flow_format(path)
        return {
            "schema": "flowwright.console.flow-document/v1",
            "id": flow_id,
            "path": row.get("path"),
            "format": source_format,
            "editable": source_format == "json" and path.name.endswith(".flow.json"),
            "document": document,
            "graph": build_graph(document, self.workspace),
        }
    def save_flow_document(
        self, flow_id: str, body: Mapping[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        path, row = self._flow_file_path(flow_id)
        if not path.name.endswith(".flow.json"):
            raise ConsoleError(400, "the editor saves only *.flow.json Flow sources")
        document = body.get("document")
        if not isinstance(document, dict):
            raise ConsoleError(400, "save body needs a 'document' object")
        if document.get("id") != flow_id:
            raise ConsoleError(400, f"Flow id must remain {flow_id!r}")
        try:
            formatted = fmt.serialize_document(document, "json")
        except (TypeError, ValueError) as error:
            raise ConsoleError(400, f"Flow document cannot be canonicalized: {error}") from error
        findings = lint_files(
            [path],
            roots=self.workspace.roots,
            catalog=self.workspace.catalog,
            texts={path: formatted},
            check_format=True,
            provider_capabilities=self.workspace.provider_capabilities,
            localization_policy=self.workspace.localization_policy,
        )
        diagnostics = [finding.as_dict() for finding in findings]
        if findings:
            return 422, {
                "schema": "flowwright.console.flow-save/v1",
                "ok": False,
                "id": flow_id,
                "path": row.get("path"),
                "diagnostics": diagnostics,
            }
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(formatted, encoding="utf-8")
        os.replace(temporary, path)
        self.inventory = build_inventory(self.workspace)
        self._flows = {row["id"]: row for row in self.inventory["flows"]}
        self._collection_cache = None
        return 200, {
            "schema": "flowwright.console.flow-save/v1",
            "ok": True,
            "id": flow_id,
            "path": row.get("path"),
            "diagnostics": [],
            "document": json.loads(formatted),
        }
