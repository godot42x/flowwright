"""Errors and diagnostics shared by the Flowwright static tools.

A diagnostic is data: the CLI, the future console and tests all consume the same record.
An exception is reserved for "the tool could not answer" (bad path, unreadable manifest),
not for "the Flow is wrong".
"""

from __future__ import annotations

import dataclasses
from typing import Any


@dataclasses.dataclass(frozen=True)
class Diagnostic:
    """One finding, with a stable code and a location a reader can follow."""

    code: str
    message: str
    path: str = ""
    pointer: str = ""
    line: int | None = None
    column: int | None = None
    severity: str = "error"

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "path": self.path,
            "pointer": self.pointer,
            "line": self.line,
            "column": self.column,
            "severity": self.severity,
        }

    def render(self) -> str:
        location = self.path or "<flow>"
        if self.line is not None:
            location += f":{self.line}"
            if self.column is not None:
                location += f":{self.column}"
        where = f" {self.pointer}" if self.pointer else ""
        return f"{location}:{where} [{self.code}] {self.message}"


class FlowwrightError(Exception):
    """The tool could not answer, so the problem is usage, IO or the environment."""

    exit_code = 2


class UsageError(FlowwrightError):
    """The command line or workspace configuration is not usable."""


class InputError(FlowwrightError):
    """A requested file is missing or cannot be read."""


class ConfigurationError(FlowwrightError):
    """A workspace or action manifest is structurally wrong."""


class ActionError(FlowwrightError):
    """An Action failed, with the category that decides the runner's exit code."""

    CATEGORIES = ("assertion", "environment", "infrastructure", "timeout")

    def __init__(self, category: str, message: str) -> None:
        if category not in self.CATEGORIES:
            raise ValueError(f"unknown ActionError category {category!r}")
        super().__init__(message)
        self.category = category
        self.exit_code = 1 if category == "assertion" else 2


class AssertionFailure(ActionError):
    """A Flow assertion evaluated to false."""

    def __init__(self, message: str) -> None:
        super().__init__("assertion", message)


class RetryError(ActionError):
    """A retry budget was exhausted; the cause's category is preserved."""

    def __init__(self, message: str, category: str) -> None:
        super().__init__(category, message)


class ActionTimeout(ActionError):
    """A run or step exceeded its timeout budget."""

    def __init__(self, message: str) -> None:
        super().__init__("timeout", message)


class EvaluationError(FlowwrightError):
    """An expression refers to a missing value or cannot be evaluated."""

    exit_code = 2


class ExecutionError(FlowwrightError):
    """The Flow itself cannot be executed (bad shape, missing Flow, bad select)."""

    exit_code = 2
