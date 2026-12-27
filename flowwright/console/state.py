"""The console application state composed from focused query/service mixins."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .common import Response, _json_response
from .editor_documents import EditorDocumentsMixin
from .execution_service import ExecutionServiceMixin
from .history_queries import HistoryQueriesMixin
from .runs_queries import RunsQueriesMixin
from .workspace_queries import WorkspaceQueriesMixin


class ConsoleState(
    WorkspaceQueriesMixin,
    EditorDocumentsMixin,
    HistoryQueriesMixin,
    RunsQueriesMixin,
    ExecutionServiceMixin,
):
    """Derived data and the serial Flow execution queue for one workspace."""

    def _respond_json(self, document: Any, status: int = 200) -> Response:
        return _json_response(self.redactor.redact(document), status)
