"""Action registration and invocation.

Actions are code, not a second config file. The registry stores the callable plus the
optional args/result schemas lint and the runner use; project code never enters the
framework core.
"""

from __future__ import annotations

import dataclasses
import hashlib
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from . import i18n, schema
from .errors import ActionError, ActionTimeout, ConfigurationError, ExecutionError
from .redaction import Redactor
from .trace import TraceWriter

ActionCallable = Callable[["ActionContext", dict[str, Any]], Any]

_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".json": "application/json",
    ".log": "text/plain",
    ".txt": "text/plain",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}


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
    step_id: str | None = None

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

    def record_artifact(
        self,
        name: str,
        path: str | Path,
        *,
        media_type: str = "",
        role: str = "artifact",
        label: str = "",
    ) -> dict[str, Any]:
        """Index an evidence file under the run's artifacts directory.

        The file must already exist inside ``context.artifacts``. The entry is recorded
        as an ``artifact`` trace event and collected into the run manifest.
        """
        if not isinstance(name, str) or not name.strip():
            raise ActionError("environment", "artifact name must be a non-empty string")
        if not isinstance(role, str) or not role.strip():
            raise ActionError("environment", "artifact role must be a non-empty string")
        if not isinstance(label, str):
            raise ActionError("environment", "artifact label must be a string")
        if not isinstance(media_type, str):
            raise ActionError("environment", "artifact media_type must be a string")
        if self.artifacts is None:
            raise ActionError(
                "environment", "record_artifact requires an artifacts directory"
            )
        root = Path(self.artifacts).resolve()
        raw_path = Path(path)
        resolved = (
            raw_path.resolve()
            if raw_path.is_absolute()
            else (root / raw_path).resolve()
        )
        try:
            relative = resolved.relative_to(root).as_posix()
        except ValueError as error:
            raise ActionError(
                "environment",
                f"artifact {name!r} path must stay inside artifacts directory {root}",
            ) from error
        if not resolved.is_file():
            raise ActionError(
                "environment", f"artifact {name!r} does not exist: {relative}"
            )
        if not media_type:
            media_type = _MEDIA_TYPES.get(resolved.suffix.lower(), "application/octet-stream")
        digest = hashlib.sha256()
        with resolved.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        entry: dict[str, Any] = {
            "name": name.strip(),
            "path": relative,
            "media_type": media_type,
            "role": role.strip(),
            "label": label,
            "context": self.context or "default",
            "pointer": self.pointer,
            "size": resolved.stat().st_size,
            "sha256": digest.hexdigest(),
        }
        if self.step_id is not None:
            entry["step_id"] = self.step_id
        self.trace.add(
            "artifact",
            self.flow_id,
            self.pointer,
            detail=dict(entry),
        )
        return dict(entry)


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
    metadata: dict[str, Any] | None = None
    description: str | dict[str, str] = ""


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
        metadata: Mapping[str, Any] | None = None,
        description: str | Mapping[str, str] = "",
    ) -> None:
        if name in self._actions:
            raise ExecutionError(f"duplicate Action {name!r}")
        if idempotent is not None and not isinstance(idempotent, bool):
            raise ConfigurationError(f"Action {name!r} idempotent must be a boolean")
        if metadata is not None and not isinstance(metadata, Mapping):
            raise ConfigurationError(f"Action {name!r} metadata must be an object")
        try:
            normalized_description = i18n.normalize_text(
                description, label=f"Action {name!r} description"
            )
        except ValueError as error:
            raise ConfigurationError(str(error)) from error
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
            dict(metadata) if metadata is not None else None,
            normalized_description,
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
            if spec.metadata is not None:
                row["metadata"] = dict(spec.metadata)
            if spec.description:
                row["description"] = (
                    dict(spec.description)
                    if isinstance(spec.description, Mapping)
                    else spec.description
                )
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
