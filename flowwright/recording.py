"""Record a run's Action stream and replay it without an engine.

A recording is the external part of a run: every Action call with its evaluated args and
either its result or its failure category. Replaying feeds those answers back to the same
Flow, so control flow, assertions and retries are exercised again while the provider and
its engine stay out of the picture. A stale or incomplete recording is an infrastructure
error, never a pass.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any, Mapping

from . import schema
from .actions import ActionContext, ActionRegistry, ActionSpec
from .catalog import flow_documents
from .contexts import named_context_outcomes_payload, parse_run_contexts
from .errors import ActionError, ActionTimeout, ConfigurationError, ExecutionError, InputError
from .evidence import flow_hash, registry_hash
from .provider import BaseProvider, CloseOutcome
from .redaction import Redactor
from .runner import FlowRunner, RunResult
from .trace import TraceEvent
from .workspace import ActionCatalog, Workspace, load_workspace

SCHEMA = "flowwright.recording/v1"

_UNSET = object()


class Recorder:
    """Collects Action calls while a run executes; the CLI writes the document."""

    def __init__(self) -> None:
        self.actions: list[dict[str, Any]] = []

    def action(
        self,
        pointer: str,
        name: str,
        args: Mapping[str, Any],
        *,
        result: Any = _UNSET,
        error: BaseException | None = None,
        context: str | None = None,
    ) -> None:
        row: dict[str, Any] = {
            "pointer": pointer,
            "action": name,
            "args": dict(args),
        }
        if context is not None:
            row["context"] = context
        if error is not None:
            category = error.category if isinstance(error, ActionError) else "infrastructure"
            row["status"] = "error"
            row["category"] = category
            row["error"] = str(error)
        else:
            row["status"] = "ok"
            row["result"] = None if result is _UNSET else result
        self.actions.append(row)

    def document(
        self,
        *,
        flow_id: str,
        fhash: str,
        rhash: str,
        provider: str,
        inputs: Mapping[str, Any],
        result: RunResult,
    ) -> dict[str, Any]:
        contexts = _recording_contexts(result)
        document = {
            "schema": SCHEMA,
            "flow_id": flow_id,
            "flow_hash": fhash,
            "registry_hash": rhash,
            "provider": provider,
            "inputs": dict(inputs),
            "actions": self.actions,
            "outcome": {
                "status": result.status,
                "exit_code": result.exit_code,
                "error_category": result.error_category,
                "error": result.error,
                "cleanup_error": result.cleanup_error,
                "cleanup_category": result.cleanup_category,
                "failure_capture": result.failure_capture,
                "soft_failures": list(result.soft_failures),
                "continued_failures": [dict(item) for item in result.continued_failures],
            },
            "close": None
            if result.close is None
            else {
                "clean": result.close.clean,
                "reason": result.close.reason,
                "notes": result.close.notes,
            },
        }
        if contexts is not None:
            document["contexts"] = contexts
        return document


def _recording_contexts(result: RunResult) -> list[dict[str, Any]] | None:
    contexts = named_context_outcomes_payload(getattr(result, "contexts", ()))
    return contexts or None


def write_recording(
    path: Path, document: Mapping[str, Any], *, redactor: Redactor | None = None
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    prepared = (redactor or Redactor()).redact(document)
    text = json.dumps(prepared, indent=2, sort_keys=True, ensure_ascii=False, default=str) + "\n"
    path.write_text(text, encoding="utf-8")


def load_recording(path: Path) -> dict[str, Any]:
    path = Path(path)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise InputError(f"cannot read recording {path}: {error}") from error
    except json.JSONDecodeError as error:
        raise ConfigurationError(f"{path}:{error.lineno}:{error.colno}: invalid JSON: {error.msg}") from error
    findings = schema.validate(document, "recording")
    if findings:
        first = findings[0]
        raise ConfigurationError(f"{path}{first.pointer}: {first.code} {first.message}")
    return document


def recording_for(
    recorder: Recorder,
    *,
    document: Mapping[str, Any],
    flows: Mapping[str, Mapping[str, Any]],
    catalog: ActionCatalog,
    provider: str,
    inputs: Mapping[str, Any],
    result: RunResult,
) -> dict[str, Any]:
    return recorder.document(
        flow_id=str(document.get("id", "<flow>")),
        fhash=flow_hash(document, flows, catalog.registry_version),
        rhash=registry_hash(catalog),
        provider=provider,
        inputs=inputs,
        result=result,
    )


class ReplayProvider(BaseProvider):
    """No engine: the recorded Action answers are the whole external world."""

    def __init__(
        self,
        recording: Mapping[str, Any] | None = None,
        *,
        context: str | None = None,
    ) -> None:
        self.recording = dict(recording or {})
        self.context = context

    def _context_row(self, session: Any) -> Mapping[str, Any] | None:
        name = session if isinstance(session, str) else (
            session.get("context") if isinstance(session, Mapping) else self.context
        )
        contexts = self.recording.get("contexts")
        if not isinstance(name, str) or not isinstance(contexts, list):
            return None
        for row in contexts:
            if isinstance(row, Mapping) and row.get("name") == name:
                return row
        return None

    def open(self, run: Mapping[str, Any]) -> object:
        context = run.get("context")
        if isinstance(context, str) and context:
            return context
        return self.context

    def close(self, session: Any) -> CloseOutcome:
        row = self._context_row(session)
        close = row.get("close") if row is not None else None
        if not isinstance(close, Mapping):
            close = self.recording.get("close")
        if isinstance(close, Mapping):
            return CloseOutcome(
                bool(close.get("clean", True)),
                str(close.get("reason", "")),
                str(close.get("notes", "")),
            )
        return CloseOutcome(True)

    def capture_failure(self, session: Any, failure: Any) -> Mapping[str, Any] | None:
        row = self._context_row(session)
        if row is not None and "failure_capture" in row:
            capture = row.get("failure_capture")
        else:
            outcome = self.recording.get("outcome", {})
            capture = outcome.get("failure_capture") if isinstance(outcome, Mapping) else None
        return dict(capture) if isinstance(capture, Mapping) else None


def _unavailable(_context: ActionContext, _args: dict[str, Any]) -> Any:
    raise ExecutionError("replay Action bodies are never invoked through the registry")


class ReplayActionRegistry:
    """Serves the recorded Action stream in order; any divergence is infrastructure."""

    def __init__(
        self,
        recording: Mapping[str, Any],
        catalog: ActionCatalog,
        *,
        redactor: Redactor | None = None,
    ) -> None:
        self.recording = recording
        self.catalog = catalog
        self.redactor = redactor or Redactor()
        self.records: list[dict[str, Any]] = list(recording.get("actions", []))
        self.cursor = 0

    def get(self, name: str) -> ActionSpec | None:
        row = self.catalog.get(name)
        if row is None:
            return None
        return ActionSpec(
            name=name,
            fn=_unavailable,
            args_schema=row.get("args"),
            result_schema=row.get("result"),
            effects=tuple(row.get("effects", ())),
            danger=str(row.get("danger", "none")),
            providers=tuple(row.get("providers", ())),
            idempotent=row.get("idempotent"),
        )

    def invoke(self, context: ActionContext, name: str, args: Mapping[str, Any]) -> Any:
        if self.cursor >= len(self.records):
            raise ExecutionError(
                f"{context.pointer}: replay has no recorded action left for {name!r}; "
                f"the Flow now calls more Actions than the recording"
            )
        expected = self.records[self.cursor]
        index = self.cursor + 1
        expected_context = expected.get("context")
        actual_context = context.context
        if expected_context != actual_context and not (
            expected_context is None and actual_context == "default"
        ):
            raise ExecutionError(
                f"{context.pointer}: replay context mismatch at recorded action {index}: "
                f"expected context {expected_context!r} for {expected.get('action')!r}, "
                f"got {actual_context!r} for {name!r}"
            )
        if (
            expected.get("pointer") != context.pointer
            or expected.get("action") != name
            or expected.get("args") != self.redactor.redact(dict(args))
        ):
            raise ExecutionError(
                f"{context.pointer}: replay mismatch at recorded action {index}: "
                f"expected {expected.get('action')!r} at {expected.get('pointer')!r} "
                f"with {expected.get('args')!r}, got {name!r} with {dict(args)!r}"
            )
        self.cursor += 1
        if expected.get("status") == "error":
            category = str(expected.get("category", "infrastructure"))
            message = str(expected.get("error", f"recorded failure in {name}"))
            if category == "timeout":
                raise ActionTimeout(message)
            raise ActionError(category, message)
        return expected.get("result")

    def finish(self) -> None:
        if self.cursor != len(self.records):
            remaining = self.records[self.cursor:]
            first = remaining[0]
            raise ExecutionError(
                f"replay has {len(remaining)} unconsumed recorded action(s), starting at "
                f"{first.get('pointer')!r} {first.get('action')!r}"
            )

    def pending(self) -> int:
        return len(self.records) - self.cursor


def replay_failure(result: RunResult, message: str) -> RunResult:
    trace = (
        *result.trace,
        TraceEvent("replay.mismatch", result.flow_id, "", status="error", detail={"error": message}),
    )
    return dataclasses.replace(
        result,
        status="error",
        exit_code=2,
        error=message,
        error_category="infrastructure",
        trace=trace,
    )


def check_outcome(
    result: RunResult,
    recording: Mapping[str, Any],
    registry: ReplayActionRegistry,
    *,
    redactor: Redactor | None = None,
) -> RunResult:
    """Require the replay to consume the whole recording and reach the recorded verdict."""
    redactor = redactor or Redactor()
    expected_contexts = recording.get("contexts")
    if isinstance(expected_contexts, list):
        actual_contexts = named_context_outcomes_payload(result.contexts)
        if redactor.redact(actual_contexts) != redactor.redact(expected_contexts):
            return replay_failure(
                result,
                f"replay contexts {actual_contexts} do not match the recording {expected_contexts}",
            )
    recorded = recording.get("outcome", {})
    actual = (
        result.status,
        result.exit_code,
        result.error_category,
        result.cleanup_error,
        result.cleanup_category,
        result.failure_capture,
        tuple(result.soft_failures),
        tuple(result.continued_failures),
    )
    expected = (
        recorded.get("status"),
        recorded.get("exit_code"),
        recorded.get("error_category"),
        recorded.get("cleanup_error"),
        recorded.get("cleanup_category"),
        recorded.get("failure_capture"),
        tuple(recorded.get("soft_failures") or []),
        tuple(recorded.get("continued_failures") or []),
    )
    if redactor.redact(actual) != redactor.redact(expected):
        return replay_failure(
            result,
            f"replay outcome {actual} does not match the recording {expected}"
            + (f" ({result.error})" if result.error else ""),
        )
    if registry.pending():
        first = registry.records[registry.cursor]
        return replay_failure(
            result,
            f"replay stopped with {registry.pending()} unconsumed recorded action(s), "
            f"starting at {first.get('pointer')!r} {first.get('action')!r}",
        )
    return result


def replay(
    workspace: Workspace,
    recording: Mapping[str, Any],
    *,
    artifacts: Path,
    approvals: tuple[str, ...] = (),
    redactor: Redactor | None = None,
) -> tuple[RunResult, ReplayActionRegistry, dict[str, Mapping[str, Any]]]:
    flow_id = str(recording.get("flow_id", ""))
    flows = flow_documents(workspace)
    document = flows.get(flow_id)
    if document is None:
        raise InputError(f"recorded Flow {flow_id!r} is not under the workspace roots")
    fhash = flow_hash(document, flows, workspace.catalog.registry_version)
    if fhash != recording.get("flow_hash"):
        raise ConfigurationError(
            f"recorded Flow {flow_id!r} has changed: recording {recording.get('flow_hash')}, "
            f"workspace {fhash}; record a new run"
        )
    rhash = registry_hash(workspace.catalog)
    if rhash != recording.get("registry_hash"):
        raise ConfigurationError(
            f"Action registry differs from the recording (recording {recording.get('registry_hash')}, "
            f"workspace {rhash}); regenerate the snapshot or record a new run"
        )
    provider = str(recording.get("provider", "replay"))
    redactor = redactor or workspace.redactor
    registry = ReplayActionRegistry(recording, workspace.catalog, redactor=redactor)
    contexts = parse_run_contexts(document.get("run") or {})
    provider_ids = list(dict.fromkeys(context.provider for context in contexts.contexts))
    providers = {name: ReplayProvider(recording) for name in provider_ids}
    runner = FlowRunner(
        registry,
        providers,
        flows,
        artifacts=artifacts,
        approvals=approvals,
        redactor=redactor,
        max_value_bytes=workspace.evidence_policy.max_value_bytes,
        declared_capabilities={
            name: workspace.provider_capabilities.get(name, ())
            for name in provider_ids
        },
    )
    result = runner.run(document, inputs=recording.get("inputs", {}))
    result = check_outcome(result, recording, registry, redactor=redactor)
    return result, registry, flows
