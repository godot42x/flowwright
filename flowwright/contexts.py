"""Named run contexts: one Flow may open several provider sessions.

A Flow with the legacy `run.provider`/`run.target` block has one implicit context named
`default`. A Flow with `run.contexts` declares an ordered map of named contexts, each
with its own provider, target and optional requirements.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Mapping
from typing import Any

from .errors import ExecutionError

DEFAULT_CONTEXT = "default"
CONTEXT_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
REQUIREMENT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._:-]*$")


@dataclasses.dataclass(frozen=True)
class RunContext:
    name: str
    provider: str
    target: dict[str, Any]
    requirements: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class RunContexts:
    contexts: tuple[RunContext, ...]
    default: str
    legacy: bool

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(context.name for context in self.contexts)

    def get(self, name: str) -> RunContext | None:
        for context in self.contexts:
            if context.name == name:
                return context
        return None


def _requirements(value: Any, label: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ExecutionError(f"{label} must be a list of requirement names")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not REQUIREMENT_PATTERN.fullmatch(item):
            raise ExecutionError(f"{label}: invalid requirement {item!r}")
        items.append(item)
    return tuple(items)


def parse_run_contexts(run_block: Mapping[str, Any]) -> RunContexts:
    if not isinstance(run_block, Mapping):
        raise ExecutionError("run must be an object")
    top_requirements = _requirements(run_block.get("requirements"), "run.requirements")
    if "contexts" in run_block:
        if "provider" in run_block or "target" in run_block:
            raise ExecutionError(
                "run.contexts cannot be combined with run.provider or run.target"
            )
        raw = run_block.get("contexts")
        if not isinstance(raw, Mapping) or not raw:
            raise ExecutionError("run.contexts must be a non-empty object")
        contexts: list[RunContext] = []
        for name, entry in raw.items():
            if not isinstance(name, str) or not CONTEXT_NAME_PATTERN.fullmatch(name):
                raise ExecutionError(f"run.contexts: invalid context name {name!r}")
            if not isinstance(entry, Mapping):
                raise ExecutionError(f"run.contexts.{name} must be an object")
            unknown = set(entry) - {"provider", "target", "requirements"}
            if unknown:
                raise ExecutionError(
                    f"run.contexts.{name}: unknown field(s) {sorted(unknown)!r}"
                )
            provider = entry.get("provider")
            if not isinstance(provider, str) or not provider:
                raise ExecutionError(f"run.contexts.{name}.provider must be a string")
            target = entry.get("target", {})
            if not isinstance(target, Mapping):
                raise ExecutionError(f"run.contexts.{name}.target must be an object")
            requirements = (
                _requirements(
                    entry.get("requirements"),
                    f"run.contexts.{name}.requirements",
                )
                if "requirements" in entry
                else top_requirements
            )
            contexts.append(
                RunContext(name, provider, dict(target), requirements)
            )
        default = run_block.get("default_context", contexts[0].name)
        if not isinstance(default, str) or not any(c.name == default for c in contexts):
            raise ExecutionError(
                f"run.default_context {default!r} does not name a declared context"
            )
        return RunContexts(tuple(contexts), default, False)
    if "default_context" in run_block:
        raise ExecutionError("run.default_context requires run.contexts")
    provider = run_block.get("provider")
    if not isinstance(provider, str) or not provider:
        raise ExecutionError("run.provider must be a string")
    target = run_block.get("target", {})
    if not isinstance(target, Mapping):
        raise ExecutionError("run.target must be an object")
    context = RunContext(DEFAULT_CONTEXT, provider, dict(target), top_requirements)
    return RunContexts((context,), DEFAULT_CONTEXT, True)


def context_artifacts_path(name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-") or "context"
    return f"contexts/{safe}"


def context_run_block(
    run_block: Mapping[str, Any], context: RunContext
) -> dict[str, Any]:
    block = {
        key: value
        for key, value in run_block.items()
        if key not in ("contexts", "default_context", "provider", "target", "requirements")
    }
    block["provider"] = context.provider
    block["target"] = dict(context.target)
    if "contexts" in run_block:
        block["context"] = context.name
    if context.requirements:
        block["requirements"] = list(context.requirements)
    return block


def close_payload(close: Any) -> dict[str, Any] | None:
    if close is None:
        return None
    if isinstance(close, Mapping):
        return {
            "clean": bool(close.get("clean", True)),
            "reason": str(close.get("reason", "")),
            "notes": str(close.get("notes", "")),
        }
    return {
        "clean": bool(getattr(close, "clean", True)),
        "reason": str(getattr(close, "reason", "")),
        "notes": str(getattr(close, "notes", "")),
    }


def context_outcomes_payload(outcomes: Iterable[Any] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for outcome in outcomes or ():
        if isinstance(outcome, Mapping):
            name = str(outcome.get("name", ""))
            provider = str(outcome.get("provider", ""))
            close = close_payload(outcome.get("close") or outcome.get("close_outcome"))
            close_error = outcome.get("close_error")
            failure_capture = outcome.get("failure_capture")
            artifacts = outcome.get("artifacts")
            session_report = outcome.get("session_report")
        else:
            name = str(getattr(outcome, "name", ""))
            provider = str(getattr(outcome, "provider", ""))
            close = close_payload(getattr(outcome, "close", None))
            close_error = getattr(outcome, "close_error", None)
            failure_capture = getattr(outcome, "failure_capture", None)
            artifacts = getattr(outcome, "artifacts", None)
            session_report = getattr(outcome, "session_report", None)
        row: dict[str, Any] = {"name": name, "provider": provider}
        if isinstance(artifacts, str) and artifacts:
            row["artifacts"] = artifacts
        if close is not None:
            row["close"] = close
        if close_error is not None:
            row["close_error"] = str(close_error)
        if failure_capture is not None:
            row["failure_capture"] = dict(failure_capture) if isinstance(failure_capture, Mapping) else failure_capture
        if session_report is not None:
            row["session_report"] = (
                dict(session_report) if isinstance(session_report, Mapping) else session_report
            )
        rows.append(row)
    return rows


def named_context_outcomes_payload(outcomes: Iterable[Any] | None) -> list[dict[str, Any]]:
    rows = context_outcomes_payload(outcomes)
    if (
        len(rows) == 1
        and rows[0].get("name") == DEFAULT_CONTEXT
        and not rows[0].get("artifacts")
    ):
        return []
    return rows
