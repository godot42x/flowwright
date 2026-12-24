"""Action registration and invocation.

Actions are code, not a second config file. The registry stores the callable plus the
optional args/result schemas lint and the runner use; project code never enters the
framework core.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from . import schema
from .errors import ActionTimeout, ConfigurationError, ExecutionError
from .redaction import Redactor
from .trace import TraceWriter

ActionCallable = Callable[["ActionContext", dict[str, Any]], Any]


@dataclasses.dataclass
class ActionContext:
    session: Any
    flow_id: str
    pointer: str
    trace: TraceWriter
    context: str | None = None
    artifacts: Path | None = None
    deadline: float | None = None
    cancel: threading.Event = dataclasses.field(default_factory=threading.Event)
    redactor: Redactor | None = None

    @property
    def cancelled(self) -> bool:
        return self.cancel.is_set()

    @property
    def remaining_s(self) -> float | None:
        if self.deadline is None:
            return None
        return max(0.0, self.deadline - time.monotonic())

    def check_active(self) -> None:
        if self.cancel.is_set():
            raise ActionTimeout(f"{self.pointer}: run was cancelled")
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ActionTimeout(f"{self.pointer}: timeout exceeded")


@dataclasses.dataclass(frozen=True)
class ActionSpec:
    name: str
    fn: ActionCallable
    args_schema: dict[str, Any] | None = None
    result_schema: dict[str, Any] | None = None
    effects: tuple[str, ...] = ()
    danger: str = "none"
    providers: tuple[str, ...] = ()
    idempotent: bool | None = None


class ActionRegistry:
    def __init__(self, registry_version: str = "") -> None:
        self._actions: dict[str, ActionSpec] = {}
        self.registry_version = registry_version

    def register(
        self,
        name: str,
        fn: ActionCallable,
        *,
        args_schema: dict[str, Any] | None = None,
        result_schema: dict[str, Any] | None = None,
        effects: tuple[str, ...] = (),
        danger: str = "none",
        providers: tuple[str, ...] = (),
        idempotent: bool | None = None,
    ) -> None:
        if name in self._actions:
            raise ExecutionError(f"duplicate Action {name!r}")
        if idempotent is not None and not isinstance(idempotent, bool):
            raise ConfigurationError(f"Action {name!r} idempotent must be a boolean")
        for label, value in (("args", args_schema), ("result", result_schema)):
            if value is None:
                continue
            reason = schema.validate_subschema(value)
            if reason:
                raise ConfigurationError(f"Action {name!r} {label} schema: {reason}")
        self._actions[name] = ActionSpec(
            name,
            fn,
            args_schema,
            result_schema,
            effects,
            danger,
            providers,
            idempotent,
        )

    def merge(self, other: "ActionRegistry") -> None:
        for name, spec in other._actions.items():
            if name in self._actions:
                raise ExecutionError(f"duplicate Action {name!r}")
            self._actions[name] = spec
        if other.registry_version:
            self.registry_version = other.registry_version

    def snapshot(self, registry_version: str | None = None) -> dict[str, Any]:
        actions = []
        for name in sorted(self._actions):
            spec = self._actions[name]
            row: dict[str, Any] = {
                "name": name,
                "args": spec.args_schema or {"type": "object"},
                "effects": list(spec.effects),
                "danger": spec.danger,
            }
            if spec.result_schema is not None:
                row["result"] = spec.result_schema
            if spec.providers:
                row["providers"] = list(spec.providers)
            if spec.idempotent is not None:
                row["idempotent"] = spec.idempotent
            actions.append(row)
        return {
            "schema": "flowwright.actions/v1",
            "registry_version": self.registry_version if registry_version is None else registry_version,
            "actions": actions,
        }

    def has(self, name: str) -> bool:
        return name in self._actions

    def get(self, name: str) -> ActionSpec | None:
        return self._actions.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._actions))

    def finish(self) -> None:
        """A run-level hook: registries with a stream to validate override this."""

    def invoke(self, context: ActionContext, name: str, args: Mapping[str, Any]) -> Any:
        spec = self._actions.get(name)
        if spec is None:
            raise ExecutionError(f"unknown Action {name!r}")
        if spec.args_schema is not None:
            findings = schema.validate_instance(spec.args_schema, dict(args))
            if findings:
                raise ExecutionError(f"{name} args: {findings[0]}")
        result = spec.fn(context, dict(args))
        if spec.result_schema is not None:
            findings = schema.validate_instance(spec.result_schema, result)
            if findings:
                raise ExecutionError(f"{name} result: {findings[0]}")
        return result
