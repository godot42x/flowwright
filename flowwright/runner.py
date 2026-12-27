"""The Step 2 fake executor: runner-owned lifecycle and the Step AST.

It executes Flows against an injected Provider and Action registry. There is no engine,
no screen, no real evidence backend; the trace is the in-memory observation surface.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import random
import re
import threading
import time
from collections.abc import Callable, Collection, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from . import expr, ir, schema
from .actions import ActionContext, ActionRegistry
from .artifacts import truncate_text
from .contexts import (
    RunContext,
    RunContexts,
    context_artifacts_path,
    context_run_block,
    parse_run_contexts,
)
from .errors import (
    ActionError,
    ActionTimeout,
    AssertionFailure,
    EvaluationError,
    ExecutionError,
    RetryError,
)
from .eval import evaluate_expression, evaluate_value
from .provider import (
    CloseOutcome,
    EventRequest,
    EvidenceRequest,
    FailureContext,
    Provider,
    ScreenshotRequest,
)
from .redaction import Redactor
from .trace import TraceEvent, TraceWriter

NODE_KEYS = ir.NODE_KINDS
PREDICATES = ("eq", "ne", "lt", "le", "gt", "ge", "contains", "regex", "in_range", "one_of")
CLEANUP_TIMEOUT_S = 30.0
DEFAULT_FAILURE_VALUE_BYTES = 8192
REQUIREMENT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._:-]*$")
RETRY_CATEGORIES = ("assertion", "environment", "infrastructure")


def _validate_declared_schemas(flow: Mapping[str, Any], label: str) -> None:
    for key in ("inputs", "outputs"):
        if key in flow:
            reason = schema.validate_subschema(flow[key])
            if reason:
                raise ExecutionError(f"{label} {key} schema: {reason}")


def _default_screenshot_name(step_id: str | None, pointer: str, index: int) -> str:
    if step_id:
        base = step_id
    else:
        cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", pointer.strip("/").replace("/", "-"))
        base = cleaned or "step"
        if not re.match(r"[A-Za-z0-9]", base):
            base = f"step-{base}"
    return base if index == 0 else f"{base}-{index + 1}"


@dataclasses.dataclass(frozen=True)
class ContextOutcome:
    name: str
    provider: str
    close: CloseOutcome | None = None
    close_error: str | None = None
    failure_capture: dict[str, Any] | None = None
    artifacts: str | None = None
    session_report: dict[str, Any] | None = None


@dataclasses.dataclass(frozen=True)
class RunResult:
    flow_id: str
    status: str
    exit_code: int
    error: str | None
    error_category: str | None
    trace: tuple[TraceEvent, ...]
    close: CloseOutcome | None
    cleanup_error: str | None = None
    cleanup_category: str | None = None
    failure_capture: dict[str, Any] | None = None
    soft_failures: tuple[str, ...] = ()
    contexts: tuple[ContextOutcome, ...] = ()
    continued_failures: tuple[dict[str, Any], ...] = ()

    @property
    def passed(self) -> bool:
        return self.status == "passed"


@dataclasses.dataclass
class _OpenedContext:
    context: RunContext
    provider: Provider
    session: Any
    close_outcome: CloseOutcome | None = None
    close_error: str | None = None
    failure_capture: dict[str, Any] | None = None
    session_report: dict[str, Any] | None = None


class _ContextSessions:
    def __init__(self, opened: list[_OpenedContext], default: str, legacy: bool) -> None:
        self._opened = {item.context.name: item for item in opened}
        self._default = default
        self.legacy = legacy

    def resolve(self, step: Mapping[str, Any], pointer: str) -> _OpenedContext:
        name = step.get("context", self._default)
        if not isinstance(name, str) or not name:
            raise ExecutionError(f"{pointer}/context: context must be a non-empty string")
        item = self._opened.get(name)
        if item is None:
            raise ExecutionError(f"{pointer}/context: context {name!r} is not open")
        return item

    def step_detail(self, step: Mapping[str, Any]) -> dict[str, Any]:
        detail: dict[str, Any] = {}
        if self.legacy:
            return detail
        if isinstance(step.get("context"), str) and step["context"]:
            detail["context"] = step["context"]
        elif "call" in step or "wait" in step or "await" in step:
            detail["context"] = self._default
        return detail


def _context_detail(name: str, legacy: bool) -> dict[str, Any]:
    return {} if legacy else {"context": name}


@dataclasses.dataclass
class _RunControl:
    deadline: float | None = None
    cancel: threading.Event = dataclasses.field(default_factory=threading.Event)
    abort: Callable[[str], None] | None = None
    interruptible: bool = False
    timeout_traced: list[bool] = dataclasses.field(default_factory=lambda: [False])
    soft_failures: list[str] = dataclasses.field(default_factory=list)
    continued_failures: list[dict[str, Any]] = dataclasses.field(default_factory=list)

    def clone(
        self, deadline: float | None, *, interruptible: bool | None = None
    ) -> "_RunControl":
        return _RunControl(
            deadline=deadline,
            cancel=self.cancel,
            abort=self.abort,
            interruptible=self.interruptible if interruptible is None else interruptible,
            timeout_traced=self.timeout_traced,
            soft_failures=self.soft_failures,
            continued_failures=self.continued_failures,
        )


class FlowRunner:
    def __init__(
        self,
        actions: ActionRegistry,
        providers: Mapping[str, Provider],
        flows: Mapping[str, Mapping[str, Any]] | None = None,
        artifacts: Path | None = None,
        approvals: Collection[str] = (),
        recorder: Any = None,
        redactor: Redactor | None = None,
        max_log_bytes: int | None = None,
        max_value_bytes: int | None = None,
        declared_capabilities: Collection[str] | Mapping[str, Collection[str]] = (),
        on_trace: Callable[[TraceEvent], None] | None = None,
        execution_context: Mapping[str, Any] | None = None,
    ) -> None:
        self.actions = actions
        self.providers = providers
        self.flows = flows or {}
        self.artifacts = artifacts
        self.approvals = frozenset(approvals)
        self.recorder = recorder
        self.redactor = redactor or Redactor()
        self.max_log_bytes = max_log_bytes
        self.max_value_bytes = max_value_bytes
        if isinstance(declared_capabilities, Mapping):
            self.declared_capabilities: Any = {
                str(key): frozenset(value)
                for key, value in declared_capabilities.items()
            }
        else:
            self.declared_capabilities = frozenset(declared_capabilities)
        self.on_trace = on_trace
        self.execution_context = dict(execution_context or {})
        self.execution_context.setdefault("origin", "runtime")
        self.execution_context.setdefault("pid", os.getpid())

    def _declared_for(self, provider_name: str) -> Collection[str]:
        if isinstance(self.declared_capabilities, Mapping):
            return self.declared_capabilities.get(provider_name, ())
        return self.declared_capabilities

    @staticmethod
    def _classify(caught: Exception) -> tuple[str, str, int, str | None]:
        if isinstance(caught, AssertionFailure):
            return str(caught), "failed", 1, "assertion"
        if isinstance(caught, ActionError):
            return (
                str(caught),
                "failed" if caught.category == "assertion" else "error",
                caught.exit_code,
                caught.category,
            )
        return str(caught), "error", 2, "infrastructure"

    @staticmethod
    def _trigger_timeout(
        control: _RunControl,
        reason: str,
        *,
        trace: TraceWriter | None = None,
        flow_id: str = "",
        pointer: str = "",
    ) -> None:
        control.cancel.set()
        if trace is not None and not control.timeout_traced[0]:
            control.timeout_traced[0] = True
            trace.add("timeout", flow_id, pointer, status="error", detail={"reason": reason})
        if callable(control.abort):
            control.abort(reason)

    def _check_deadline(
        self,
        control: _RunControl,
        pointer: str,
        trace: TraceWriter | None = None,
        flow_id: str = "",
    ) -> None:
        if control.cancel.is_set():
            raise ActionTimeout(f"{pointer or '/'}: run was cancelled")
        if control.deadline is not None and time.monotonic() >= control.deadline:
            reason = f"{pointer or '/'}: timeout exceeded"
            self._trigger_timeout(control, reason, trace=trace, flow_id=flow_id, pointer=pointer)
            raise ActionTimeout(reason)

    def _step_control(
        self,
        parent: _RunControl,
        step: Mapping[str, Any],
        pointer: str,
        trace: TraceWriter,
        flow_id: str,
    ) -> _RunControl:
        timeout_s = step.get("timeout_s")
        deadline = parent.deadline
        if timeout_s is not None:
            if (
                not isinstance(timeout_s, (int, float))
                or isinstance(timeout_s, bool)
                or timeout_s <= 0
            ):
                raise ExecutionError(f"{pointer}/timeout_s: must be positive")
            candidate = time.monotonic() + float(timeout_s)
            deadline = candidate if deadline is None else min(deadline, candidate)
        control = parent.clone(deadline)
        self._check_deadline(control, pointer, trace, flow_id)
        return control

    def _check_requirements(
        self,
        provider: Provider,
        flow_id: str,
        requirements: Any,
        run_block: Mapping[str, Any],
        trace: TraceWriter,
        *,
        context_name: str | None = None,
        label: str = "run.requirements",
    ) -> None:
        if requirements is None:
            requirements = []
        if not isinstance(requirements, list):
            raise ExecutionError(f"{label} must be a list of requirement names")
        hook = getattr(provider, "check_requirement", None)
        capabilities = getattr(provider, "capabilities", ())
        declared = self._declared_for(str(run_block.get("provider", "")))
        base_detail: dict[str, Any] = {}
        if context_name is not None:
            base_detail["context"] = context_name
        for requirement in requirements:
            if not isinstance(requirement, str) or not REQUIREMENT_PATTERN.fullmatch(requirement):
                raise ExecutionError(f"{label}: invalid requirement {requirement!r}")
            if requirement in declared:
                trace.add(
                    "requirement",
                    flow_id,
                    "",
                    detail={"name": requirement, **base_detail},
                )
                continue
            reason: str | None = None
            if callable(hook):
                outcome = hook(requirement, run_block)
                if outcome is False:
                    reason = f"provider rejected requirement {requirement!r}"
                elif isinstance(outcome, str) and outcome:
                    reason = outcome
            elif requirement not in capabilities:
                reason = f"provider does not declare requirement {requirement!r}"
            if reason is not None:
                trace.add(
                    "requirement",
                    flow_id,
                    "",
                    status="error",
                    detail={"name": requirement, "reason": reason, **base_detail},
                )
                raise ActionError(
                    "environment", f"requirement {requirement!r} is not satisfied: {reason}"
                )
            trace.add(
                "requirement",
                flow_id,
                "",
                detail={"name": requirement, **base_detail},
            )

    def _capture_failure(
        self,
        provider: Provider,
        session: Any,
        flow_id: str,
        error: str,
        category: str | None,
        exit_code: int,
        trace: TraceWriter,
        *,
        context_name: str | None = None,
        artifacts: Path | None = None,
        legacy: bool = True,
    ) -> dict[str, Any] | None:
        hook = getattr(provider, "capture_failure", None)
        if not callable(hook):
            return None
        if not legacy and artifacts is not None:
            try:
                Path(artifacts).mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
        pointer, action, args, last_result, step_id = self._failure_action_context(trace)
        failure = FailureContext(
            flow_id=flow_id,
            error=error,
            error_category=category,
            exit_code=exit_code,
            artifacts=self.artifacts if artifacts is None else artifacts,
            redactor=self.redactor,
            max_log_bytes=self.max_log_bytes,
            pointer=pointer,
            context=context_name,
            action=action,
            args=self._bounded_failure_value(args),
            last_result=self._bounded_failure_value(last_result),
            step_id=step_id,
        )

        try:
            result = hook(session, failure)
        except Exception as caught:
            trace.add(
                "provider.capture_failure",
                flow_id,
                "",
                status="error",
                detail={"error": str(caught), **_context_detail(str(context_name), legacy)},
            )
            return None
        if result is not None and not isinstance(result, Mapping):
            trace.add(
                "provider.capture_failure",
                flow_id,
                "",
                status="error",
                detail={
                    "error": "capture_failure must return a mapping or None",
                    **_context_detail(str(context_name), legacy),
                },
            )
            return None
        captured = dict(result) if result is not None else None
        payload: dict[str, Any] = {}
        if captured is not None:
            payload["result"] = captured
        payload.update(_context_detail(str(context_name), legacy) or {})
        trace.add(
            "provider.capture_failure",
            flow_id,
            "",
            detail=payload or None,
        )
        return captured

    def _failure_action_context(
        self, trace: TraceWriter
    ) -> tuple[str, str | None, Any, Any, str | None]:
        """Return (pointer, action, args, last_result, step_id) for the last Action/step."""
        last_action: TraceEvent | None = None
        last_result_event: TraceEvent | None = None
        last_step: TraceEvent | None = None
        for event in trace.snapshot():
            if event.kind in ("step.start", "step.end"):
                last_step = event
            elif event.kind == "action":
                last_action = event
                last_result_event = None
            elif event.kind == "action.result" and last_action is not None:
                last_result_event = event
        if last_action is not None:
            detail = last_action.detail or {}
            args = detail.get("args")
            last_result = (
                (last_result_event.detail or {}).get("result")
                if last_result_event is not None
                else None
            )
            step_id = detail.get("step_id")
            return (
                last_action.pointer,
                last_action.action,
                args,
                last_result,
                step_id if isinstance(step_id, str) else None,
            )
        if last_step is not None:
            step_id = (last_step.detail or {}).get("step_id")
            return (
                last_step.pointer,
                None,
                None,
                None,
                step_id if isinstance(step_id, str) else None,
            )
        return "", None, None, None, None

    def _bounded_failure_value(self, value: Any) -> Any:
        if value is None:
            return None
        redacted = self.redactor.redact(value)
        max_bytes = self.max_value_bytes
        if max_bytes is None:
            fallback = self.max_log_bytes
            max_bytes = (
                min(fallback, DEFAULT_FAILURE_VALUE_BYTES)
                if fallback is not None
                else DEFAULT_FAILURE_VALUE_BYTES
            )
        try:
            encoded = json.dumps(redacted, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            encoded = repr(redacted)
        raw = encoded.encode("utf-8")
        if len(raw) <= max_bytes:
            return redacted
        preview_budget = max_bytes - 96
        if preview_budget < 32:
            return {"$truncated": True, "bytes": len(raw)}
        return {
            "$truncated": True,
            "bytes": len(raw),
            "preview": truncate_text(encoded, preview_budget, keep="head"),
        }

    def _capture_failures(
        self,
        opened: list[_OpenedContext],
        flow_id: str,
        error: str,
        category: str | None,
        exit_code: int,
        trace: TraceWriter,
        legacy: bool,
    ) -> None:
        for item in opened:
            artifacts = self.artifacts
            if not legacy and artifacts is not None:
                artifacts = Path(artifacts) / context_artifacts_path(item.context.name)
            item.failure_capture = self._capture_failure(
                item.provider,
                item.session,
                flow_id,
                error,
                category,
                exit_code,
                trace,
                context_name=item.context.name,
                artifacts=artifacts,
                legacy=legacy,
            )

    def run(self, flow: Mapping[str, Any], inputs: Mapping[str, Any] | None = None) -> RunResult:
        flow_id = str(flow.get("id", "<flow>"))
        trace = TraceWriter(on_event=self.on_trace)
        trace.add("flow.start", flow_id, "")
        context_specs: RunContexts | None = None
        opened: list[_OpenedContext] = []
        error_message: str | None = None
        status = "passed"
        exit_code = 0
        category: str | None = None
        cleanup_error: str | None = None
        cleanup_category: str | None = None
        failure_hook_done = False
        flow_timeout_configured = False
        control = _RunControl()
        environment: dict[str, Any] = {"inputs": dict(inputs or {})}
        try:
            run_block = flow.get("run")
            if not isinstance(run_block, Mapping):
                raise ExecutionError("Flow has no run block; reusable Flows cannot run directly")
            context_specs = parse_run_contexts(run_block)
            legacy = context_specs.legacy
            _validate_declared_schemas(flow, flow_id)
            input_values = dict(inputs or {})
            if "inputs" in flow:
                findings = schema.validate_instance(flow["inputs"], input_values)
                if findings:
                    raise ExecutionError(f"Flow inputs: {findings[0]}")
            environment = {"inputs": input_values}
            timeout_s = run_block.get("timeout_s")
            if timeout_s is not None:
                if (
                    not isinstance(timeout_s, (int, float))
                    or isinstance(timeout_s, bool)
                    or timeout_s <= 0
                ):
                    raise ExecutionError("run.timeout_s must be positive")
                control.deadline = time.monotonic() + float(timeout_s)
                flow_timeout_configured = True
            resolved: list[tuple[RunContext, Provider, dict[str, Any]]] = []
            for run_context in context_specs.contexts:
                provider = self.providers.get(run_context.provider)
                if provider is None:
                    raise ExecutionError(f"unknown provider {run_context.provider!r}")
                provider_run = context_run_block(run_block, run_context)
                provider_run["__flowwright_execution"] = {
                    **self.execution_context,
                    "flow_id": flow_id,
                }
                self._check_requirements(
                    provider,
                    flow_id,
                    list(run_context.requirements),
                    provider_run,
                    trace,
                    context_name=None if legacy else run_context.name,
                    label=(
                        "run.requirements"
                        if legacy
                        else f"run.contexts.{run_context.name}.requirements"
                    ),
                )
                resolved.append((run_context, provider, provider_run))
            for run_context, provider, provider_run in resolved:
                detail = _context_detail(run_context.name, legacy) or None
                trace.add("provider.build", flow_id, "", detail=detail)
                provider.build(provider_run)
                trace.add("provider.setup", flow_id, "", detail=detail)
                provider.setup(provider_run)
                trace.add("provider.open", flow_id, "", detail=detail)
                session = provider.open(provider_run)
                item = _OpenedContext(run_context, provider, session)
                opened.append(item)
                prepare_hook = getattr(provider, "prepare", None)
                if callable(prepare_hook):
                    trace.add("provider.prepare", flow_id, "", detail=detail)
                    try:
                        prepare_hook(session, provider_run)
                    except Exception as caught:
                        trace.add(
                            "provider.prepare",
                            flow_id,
                            "",
                            status="error",
                            detail={"error": str(caught), **(detail or {})},
                        )
                        raise
                report_hook = getattr(provider, "session_report", None)
                if callable(report_hook):
                    report = report_hook(session)
                    if report is not None:
                        if not isinstance(report, Mapping):
                            raise ExecutionError(
                                "provider.session_report must return a mapping or None"
                            )
                        report_dict = dict(report)
                        item.session_report = report_dict
                        trace.add(
                            "provider.session",
                            flow_id,
                            "",
                            detail={**report_dict, **(detail or {})},
                        )
            sessions = _ContextSessions(opened, context_specs.default, legacy)
            abort_lock = threading.Lock()
            aborted_names: set[str] = set()

            def abort_provider(reason: str) -> None:
                with abort_lock:
                    targets = [
                        item for item in opened
                        if item.context.name not in aborted_names
                    ]
                    for item in targets:
                        aborted_names.add(item.context.name)
                for item in targets:
                    hook = getattr(item.provider, "abort", None)
                    if not callable(hook):
                        continue
                    extra = _context_detail(item.context.name, legacy)
                    try:
                        hook(item.session, reason)
                    except Exception as caught:
                        trace.add(
                            "provider.abort",
                            flow_id,
                            "",
                            status="error",
                            detail={"reason": reason, "error": str(caught), **extra},
                        )
                    else:
                        trace.add(
                            "provider.abort",
                            flow_id,
                            "",
                            detail={"reason": reason, **extra},
                        )

            control.abort = abort_provider
            try:
                self._check_deadline(control, "/steps", trace, flow_id)
                self._execute_sequence(
                    flow.get("steps", []),
                    environment,
                    flow_id,
                    "/steps",
                    trace,
                    sessions,
                    [flow_id],
                    control,
                )
            except Exception as caught:
                error_message, status, exit_code, category = self._classify(caught)
                if isinstance(caught, ActionTimeout):
                    self._trigger_timeout(
                        control, str(caught), trace=trace, flow_id=flow_id, pointer="/steps"
                    )

            if error_message is not None and opened:
                self._capture_failures(
                    opened, flow_id, error_message, category, exit_code, trace, legacy
                )
                failure_hook_done = True

            cleanup_block = flow.get("finally")
            if cleanup_block is not None and opened:
                cleanup_control = _RunControl(
                    deadline=(
                        time.monotonic() + CLEANUP_TIMEOUT_S
                        if flow_timeout_configured or control.cancel.is_set()
                        else None
                    ),
                    abort=control.abort,
                    soft_failures=control.soft_failures,
                )
                try:
                    if not isinstance(cleanup_block, list):
                        raise ExecutionError("/finally: finally must be a list of steps")
                    self._execute_sequence(
                        cleanup_block,
                        environment,
                        flow_id,
                        "/finally",
                        trace,
                        sessions,
                        [flow_id],
                        cleanup_control,
                    )
                except Exception as caught:
                    cleanup_error, cleanup_status, cleanup_exit, cleanup_category = self._classify(caught)
                    if error_message is None:
                        error_message, status, exit_code, category = (
                            cleanup_error,
                            cleanup_status,
                            cleanup_exit,
                            cleanup_category,
                        )

            flow_evidence = flow.get("evidence")
            if flow_evidence is not None and opened:
                evidence_event = "success" if error_message is None else "failure"
                try:
                    self._capture_evidence(
                        flow_evidence,
                        evidence_event,
                        environment,
                        flow_id,
                        "",
                        trace,
                        sessions,
                        control,
                    )
                except Exception as caught:
                    if error_message is None:
                        error_message, status, exit_code, category = self._classify(caught)
                    else:
                        trace.add(
                            "evidence.error",
                            flow_id,
                            "",
                            status="error",
                            detail={"error": str(caught)},
                        )

            if error_message is not None and not failure_hook_done and opened:
                self._capture_failures(
                    opened, flow_id, error_message, category, exit_code, trace, legacy
                )
                failure_hook_done = True

            if error_message is None:
                finish = getattr(self.actions, "finish", None)
                if callable(finish):
                    try:
                        finish()
                    except Exception as caught:
                        error_message, status, exit_code, category = self._classify(caught)
                        if opened and not failure_hook_done:
                            self._capture_failures(
                                opened, flow_id, error_message, category, exit_code, trace, legacy
                            )
                            failure_hook_done = True
        except Exception as caught:
            if error_message is None:
                error_message, status, exit_code, category = self._classify(caught)
            if error_message is not None and not failure_hook_done and opened:
                legacy_close = context_specs.legacy if context_specs is not None else True
                self._capture_failures(
                    opened, flow_id, error_message, category, exit_code, trace, legacy_close
                )
                failure_hook_done = True
        finally:
            legacy_close = context_specs.legacy if context_specs is not None else True
            for item in reversed(opened):
                extra = _context_detail(item.context.name, legacy_close)
                try:
                    outcome = item.provider.close(item.session)
                    item.close_outcome = outcome
                    trace.add(
                        "provider.close",
                        flow_id,
                        "",
                        status="ok" if outcome.clean else "failed",
                        detail={"reason": outcome.reason, "notes": outcome.notes, **extra},
                    )
                    if not outcome.clean and error_message is None:
                        status = "error"
                        exit_code = 2
                        category = "environment"
                        error_message = (
                            f"provider close failed: {outcome.reason or outcome.notes}"
                        )
                except Exception as caught:
                    item.close_error = str(caught)
                    trace.add(
                        "provider.close",
                        flow_id,
                        "",
                        status="error",
                        detail={"error": str(caught), **extra},
                    )
                    if error_message is None:
                        status = "error"
                        exit_code = 2
                        category = "environment"
                        error_message = f"provider close failed: {caught}"
                # session_report is sampled before steps (and before close); providers
                # that release a host may only know final idle/release facts afterwards.
                report_hook = getattr(item.provider, "session_report", None)
                if item.session_report is not None and callable(report_hook):
                    try:
                        refreshed = report_hook(item.session)
                    except Exception as caught:
                        trace.add(
                            "provider.session",
                            flow_id,
                            "",
                            status="error",
                            detail={
                                "error": str(caught),
                                "phase": "close",
                                **(extra or {}),
                            },
                        )
                    else:
                        if isinstance(refreshed, Mapping):
                            refreshed_dict = dict(refreshed)
                            if refreshed_dict != item.session_report:
                                item.session_report = refreshed_dict
                                trace.add(
                                    "provider.session",
                                    flow_id,
                                    "",
                                    detail={
                                        **refreshed_dict,
                                        "phase": "close",
                                        **(extra or {}),
                                    },
                                )
        if error_message is None and control.continued_failures:
            categories = {item.get("category") for item in control.continued_failures}
            non_assertion = sorted(
                category for category in categories if category and category != "assertion"
            )
            summary = "continued step failure(s): " + "; ".join(
                f"{item.get('pointer')}: {item.get('error')}" for item in control.continued_failures
            )
            error_message = summary
            if non_assertion:
                status = "error"
                exit_code = 2
                category = non_assertion[0]
            else:
                status = "failed"
                exit_code = 1
                category = "assertion"
        if error_message is None and control.soft_failures:
            error_message = "soft assertion failure(s): " + "; ".join(control.soft_failures)
            status = "failed"
            exit_code = 1
            category = "assertion"
        trace.add(
            "flow.end",
            flow_id,
            "",
            status=status,
            detail={"error": error_message} if error_message is not None else None,
        )
        context_outcomes = tuple(
            ContextOutcome(
                name=item.context.name,
                provider=item.context.provider,
                close=item.close_outcome,
                close_error=item.close_error,
                failure_capture=item.failure_capture,
                artifacts=None if legacy_close else context_artifacts_path(item.context.name),
                session_report=item.session_report,
            )
            for item in opened
        )
        default_name = context_specs.default if context_specs is not None else "default"
        default_outcome = next(
            (outcome for outcome in context_outcomes if outcome.name == default_name),
            context_outcomes[0] if context_outcomes else None,
        )
        return RunResult(
            flow_id=flow_id,
            status=status,
            exit_code=exit_code,
            error=error_message,
            error_category=category,
            trace=trace.snapshot(),
            close=None if default_outcome is None else default_outcome.close,
            cleanup_error=cleanup_error,
            cleanup_category=cleanup_category,
            failure_capture=None if default_outcome is None else default_outcome.failure_capture,
            soft_failures=tuple(control.soft_failures),
            contexts=context_outcomes,
            continued_failures=tuple(dict(item) for item in control.continued_failures),
        )

    def _execute_sequence(
        self,
        steps: Any,
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        stack: list[str],
        control: _RunControl,
    ) -> None:
        if not isinstance(steps, list):
            raise ExecutionError(f"{pointer}: steps must be a list")
        for index, step in enumerate(steps):
            if not isinstance(step, Mapping):
                raise ExecutionError(f"{pointer}/{index}: step must be an object")
            self._execute_step(
                dict(step), environment, flow_id, f"{pointer}/{index}", trace, session, stack, control
            )

    def _execute_step(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        stack: list[str],
        control: _RunControl,
    ) -> None:
        base_detail = (
            session.step_detail(step)
            if isinstance(session, _ContextSessions)
            else {}
        )
        step_detail = dict(base_detail)
        node_id = ir.step_id(step)
        if node_id is not None:
            step_detail["step_id"] = node_id
        trace.add(
            "step.start",
            flow_id,
            pointer,
            detail=step_detail or None,
        )
        try:
            step_control = self._step_control(control, step, pointer, trace, flow_id)
            soft_before = len(step_control.soft_failures)

            def run_node() -> None:
                self._execute_node(
                    step, environment, flow_id, pointer, trace, session, stack, step_control
                )
                self._apply_assert(
                    step.get("assert"),
                    environment,
                    flow_id,
                    f"{pointer}/assert",
                    trace,
                    step_control.soft_failures,
                )

            def run_core() -> None:
                retry = step.get("retry")
                if isinstance(retry, Mapping):
                    self._with_retry(
                        run_node,
                        dict(retry),
                        pointer,
                        trace,
                        flow_id,
                        step_control,
                        environment,
                    )
                else:
                    run_node()

            def run_step_finally() -> Exception | None:
                if "finally" not in step:
                    return None
                steps_finally = step.get("finally")
                if not isinstance(steps_finally, list):
                    return ExecutionError(f"{pointer}/finally: must be a list of steps")
                cleanup_control = _RunControl(
                    deadline=(
                        time.monotonic() + CLEANUP_TIMEOUT_S
                        if step_control.deadline is not None or step_control.cancel.is_set()
                        else None
                    ),
                    abort=step_control.abort,
                    soft_failures=step_control.soft_failures,
                    continued_failures=step_control.continued_failures,
                )
                try:
                    self._execute_sequence(
                        steps_finally,
                        environment,
                        flow_id,
                        f"{pointer}/finally",
                        trace,
                        session,
                        stack,
                        cleanup_control,
                    )
                except Exception as caught:
                    trace.add(
                        "step.finally",
                        flow_id,
                        pointer,
                        status="error",
                        detail={"error": str(caught), **step_detail},
                    )
                    return caught
                trace.add("step.finally", flow_id, pointer, detail=step_detail or None)
                return None

            try:
                run_core()
            except Exception as caught:
                cleanup_error = run_step_finally()
                try:
                    self._capture_screenshots(
                        step.get("screenshot"),
                        "failure",
                        environment,
                        flow_id,
                        pointer,
                        trace,
                        session,
                        step_control,
                        context_override=step.get("context"),
                        step_id=node_id,
                    )
                except Exception as screenshot_error:
                    trace.add(
                        "screenshot.error",
                        flow_id,
                        pointer,
                        status="error",
                        detail={"error": str(screenshot_error), **step_detail},
                    )
                try:
                    self._capture_evidence(
                        step.get("evidence"),
                        "failure",
                        environment,
                        flow_id,
                        pointer,
                        trace,
                        session,
                        step_control,
                        context_override=step.get("context"),
                        step_id=node_id,
                    )
                except Exception as evidence_error:
                    trace.add(
                        "evidence.error",
                        flow_id,
                        pointer,
                        status="error",
                        detail={"error": str(evidence_error), **step_detail},
                    )
                error_text, status_value, _exit, category = self._classify(caught)
                if (
                    step.get("continue_on_failure") is True
                    and not isinstance(caught, ActionTimeout)
                    and category != "timeout"
                ):
                    entry: dict[str, Any] = {
                        "pointer": pointer,
                        "category": category,
                        "error": error_text,
                    }
                    if node_id is not None:
                        entry["step_id"] = node_id
                    step_control.continued_failures.append(entry)
                    trace.add(
                        "step.end",
                        flow_id,
                        pointer,
                        status=status_value,
                        detail={"error": error_text, "continued": True, **step_detail},
                    )
                    return
                if cleanup_error is not None:
                    trace.add(
                        "step.cleanup_error",
                        flow_id,
                        pointer,
                        status="error",
                        detail={"error": str(cleanup_error), **step_detail},
                    )
                trace.add(
                    "step.end",
                    flow_id,
                    pointer,
                    status=status_value,
                    detail={"error": error_text, **step_detail},
                )
                raise
            else:
                cleanup_error = run_step_finally()
                if cleanup_error is not None:
                    error_text, status_value, _exit, _category = self._classify(cleanup_error)
                    trace.add(
                        "step.end",
                        flow_id,
                        pointer,
                        status=status_value,
                        detail={"error": error_text, **step_detail},
                    )
                    raise cleanup_error
                try:
                    self._capture_screenshots(
                        step.get("screenshot"),
                        "success",
                        environment,
                        flow_id,
                        pointer,
                        trace,
                        session,
                        step_control,
                        context_override=step.get("context"),
                        step_id=node_id,
                    )
                    self._capture_evidence(
                        step.get("evidence"),
                        "success",
                        environment,
                        flow_id,
                        pointer,
                        trace,
                        session,
                        step_control,
                        context_override=step.get("context"),
                        step_id=node_id,
                    )
                except Exception as evidence_error:
                    error_text, status_value, _exit, _category = self._classify(evidence_error)
                    trace.add(
                        "step.end",
                        flow_id,
                        pointer,
                        status=status_value,
                        detail={"error": error_text, **step_detail},
                    )
                    raise
            added = step_control.soft_failures[soft_before:]
            if added:
                trace.add(
                    "step.end",
                    flow_id,
                    pointer,
                    status="failed",
                    detail={"soft_failures": list(added), **step_detail},
                )
            else:
                trace.add(
                    "step.end",
                    flow_id,
                    pointer,
                    status="ok",
                    detail=step_detail or None,
                )
        except Exception:
            raise

    def _execute_node(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        stack: list[str],
        control: _RunControl,
    ) -> None:
        self._check_deadline(control, pointer, trace, flow_id)
        problem = ir.kind_problem(step)
        if problem is not None:
            raise ExecutionError(f"{pointer}: {problem}")
        kind = ir.step_kind(step)
        if kind == "call":
            self._execute_call(step, environment, flow_id, pointer, trace, session, control)
        elif kind == "select":
            self._execute_select(step, environment, flow_id, pointer, trace, control)
        elif kind == "if":
            self._execute_if(step, environment, flow_id, pointer, trace, session, stack, control)
        elif kind == "foreach":
            self._execute_foreach(step, environment, flow_id, pointer, trace, session, stack, control)
        elif kind == "parallel":
            self._execute_parallel(step, environment, flow_id, pointer, trace, session, stack, control)
        elif kind == "call_flow":
            self._execute_call_flow(
                step, environment, flow_id, pointer, trace, session, stack, control
            )
        elif kind == "wait":
            self._execute_wait(
                step, environment, flow_id, pointer, trace, session, control
            )
        elif kind == "let":
            self._execute_let(step, environment, flow_id, pointer, trace)
        elif kind == "expect":
            self._apply_assert(
                step.get("expect"),
                environment,
                flow_id,
                f"{pointer}/expect",
                trace,
                control.soft_failures,
            )
        elif kind == "await":
            self._execute_await(step, environment, flow_id, pointer, trace, session, control)

    def _execute_await(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        control: _RunControl,
    ) -> None:
        spec = step.get("await")
        if not isinstance(spec, Mapping):
            raise ExecutionError(f"{pointer}/await: must be an object")
        event_name = spec.get("event")
        if not isinstance(event_name, str) or not event_name:
            raise ExecutionError(f"{pointer}/await/event: must be a non-empty string")
        bind_name = spec.get("bind")
        if not isinstance(bind_name, str) or not bind_name:
            raise ExecutionError(f"{pointer}/await/bind: must be a non-empty string")
        timeout_s = spec.get("timeout_s")
        if (
            isinstance(timeout_s, bool)
            or not isinstance(timeout_s, (int, float))
            or timeout_s <= 0
        ):
            raise ExecutionError(f"{pointer}/await/timeout_s: must be positive")
        timeout_s = float(timeout_s)
        filter_value = evaluate_value(spec.get("filter", {}), environment)
        if not isinstance(filter_value, Mapping):
            raise ExecutionError(f"{pointer}/await/filter: must evaluate to an object")
        message = spec.get("message")
        if message is not None and not isinstance(message, str):
            raise ExecutionError(f"{pointer}/await/message: must be a string")
        opened_context = session.resolve(step, pointer)
        context_name = opened_context.context.name
        provider_id = opened_context.context.provider
        legacy = getattr(session, "legacy", True)
        node_id = ir.step_id(step)
        provider = opened_context.provider
        fallback = spec.get("fallback")

        if getattr(provider, "supports_events", False) is True:
            hook = getattr(provider, "await_event", None)
            if not callable(hook):
                raise ExecutionError(
                    f"{pointer}/await: provider {provider_id!r} declares events but has no "
                    "await_event hook"
                )
            trace.add(
                "await.start",
                flow_id,
                pointer,
                detail={
                    "event": event_name,
                    "mode": "provider",
                    "timeout_s": timeout_s,
                    **_context_detail(context_name, legacy),
                },
            )
            started = time.monotonic()
            timeout_deadline = started + timeout_s
            effective_deadline = (
                timeout_deadline
                if control.deadline is None
                else min(timeout_deadline, control.deadline)
            )
            self._check_deadline(control, pointer, trace, flow_id)
            request = EventRequest(
                event=event_name,
                filter=dict(filter_value),
                timeout_s=timeout_s,
                deadline=effective_deadline,
                cancel=control.cancel,
                flow_id=flow_id,
                pointer=pointer,
                step_id=node_id,
            )
            try:
                payload = hook(opened_context.session, request)
            except AssertionFailure:
                self._await_timeout(
                    event_name,
                    timeout_s,
                    message,
                    pointer,
                    flow_id,
                    trace,
                    context_name,
                    legacy,
                )
                raise
            except ActionTimeout:
                raise
            except ActionError:
                raise
            except Exception as caught:
                raise ExecutionError(
                    f"{pointer}/await: provider {provider_id!r} event hook failed: {caught}"
                ) from caught
            self._check_deadline(control, pointer, trace, flow_id)
            if payload is None or time.monotonic() >= timeout_deadline:
                self._await_timeout(
                    event_name,
                    timeout_s,
                    message,
                    pointer,
                    flow_id,
                    trace,
                    context_name,
                    legacy,
                )
            trace.add(
                "await.success",
                flow_id,
                pointer,
                detail={
                    "event": event_name,
                    "mode": "provider",
                    "elapsed_s": round(time.monotonic() - started, 6),
                    **_context_detail(context_name, legacy),
                },
            )
            environment[bind_name] = payload
            return

        if isinstance(fallback, Mapping):
            trace.add(
                "await.start",
                flow_id,
                pointer,
                detail={
                    "event": event_name,
                    "mode": "poll",
                    "timeout_s": timeout_s,
                    **_context_detail(context_name, legacy),
                },
            )
            wait_spec: dict[str, Any] = {
                "call": fallback.get("call"),
                "args": fallback.get("args", {}),
                "bind": bind_name,
                "until": fallback.get("until"),
                "timeout_s": timeout_s,
                "message": message,
            }
            for key in ("poll_ms", "max_backoff_ms", "jitter", "clock"):
                if key in fallback:
                    wait_spec[key] = fallback[key]
            synthetic: dict[str, Any] = {"wait": wait_spec}
            if "context" in step:
                synthetic["context"] = step["context"]
            trace.add(
                "await.fallback",
                flow_id,
                pointer,
                detail={"event": event_name, "action": fallback.get("call")},
            )
            try:
                self._execute_wait(
                    synthetic, environment, flow_id, pointer, trace, session, control
                )
            except AssertionFailure:
                self._await_timeout(
                    event_name,
                    timeout_s,
                    message,
                    pointer,
                    flow_id,
                    trace,
                    context_name,
                    legacy,
                )
                raise
            trace.add(
                "await.success",
                flow_id,
                pointer,
                detail={
                    "event": event_name,
                    "mode": "poll",
                    **_context_detail(context_name, legacy),
                },
            )
            return

        raise ActionError(
            "environment",
            f"{pointer}/await: provider {provider_id!r} does not support events and no "
            "fallback is configured; add an await.fallback polling step or declare "
            "provider events support",
        )

    def _await_timeout(
        self,
        event_name: str,
        timeout_s: float,
        message: str | None,
        pointer: str,
        flow_id: str,
        trace: TraceWriter,
        context_name: str,
        legacy: bool,
    ) -> None:
        trace.add(
            "await.timeout",
            flow_id,
            pointer,
            status="failed",
            detail={
                "event": event_name,
                "timeout_s": timeout_s,
                **_context_detail(context_name, legacy),
            },
        )
        reason = message or f"event {event_name!r} was not observed within {timeout_s:g}s"
        raise AssertionFailure(f"{pointer}/await: {reason}")

    def _execute_let(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
    ) -> None:
        name = step.get("let")
        if not isinstance(name, str) or not name:
            raise ExecutionError(f"{pointer}/let: must be a non-empty binding name")
        value = evaluate_value(step.get("value"), environment)
        environment[name] = value
        trace.add("let", flow_id, pointer, detail={"name": name})

    def _capture_screenshots(
        self,
        value: Any,
        event: str,
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        control: _RunControl,
        *,
        context_override: str | None = None,
        step_id: str | None = None,
    ) -> None:
        if value is None:
            return
        if not isinstance(value, (Mapping, list)):
            raise ExecutionError(f"{pointer}/screenshot: must be an object or list of objects")
        specs = value if isinstance(value, list) else [value]
        if not specs:
            raise ExecutionError(f"{pointer}/screenshot: list must not be empty")
        for index, spec in enumerate(specs):
            if not isinstance(spec, Mapping):
                raise ExecutionError(f"{pointer}/screenshot: must be an object or list of objects")
            spec_pointer = (
                f"{pointer}/screenshot/{index}" if isinstance(value, list) else f"{pointer}/screenshot"
            )
            when = spec.get("when", "always")
            if when not in ("success", "failure", "always"):
                raise ExecutionError(
                    f"{spec_pointer}/when: must be 'success', 'failure' or 'always'"
                )
            if when != "always" and when != event:
                continue
            self._capture_one_screenshot(
                spec,
                spec_pointer,
                index,
                event,
                flow_id,
                pointer,
                trace,
                session,
                context_override=context_override,
                step_id=step_id,
            )

    def _capture_one_screenshot(
        self,
        spec: Mapping[str, Any],
        spec_pointer: str,
        index: int,
        event: str,
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        *,
        context_override: str | None,
        step_id: str | None,
    ) -> None:
        raw_name = spec.get("name")
        if raw_name is None:
            raw_name = _default_screenshot_name(step_id, pointer, index)
        if not isinstance(raw_name, str) or not ir.STEP_ID_PATTERN.fullmatch(raw_name):
            raise ExecutionError(f"{spec_pointer}/name: invalid screenshot name {raw_name!r}")
        name = raw_name
        label = spec.get("label", name)
        if not isinstance(label, str):
            raise ExecutionError(f"{spec_pointer}/label: must be a string")
        role = spec.get("role", "screenshot")
        if not isinstance(role, str) or not role.strip():
            raise ExecutionError(f"{spec_pointer}/role: must be a non-empty string")
        full_page = spec.get("full_page", False)
        if not isinstance(full_page, bool):
            raise ExecutionError(f"{spec_pointer}/full_page: must be a boolean")
        if self.artifacts is None:
            raise ActionError(
                "environment",
                f"{spec_pointer}: screenshot capture requires a run artifacts directory",
            )
        opened = None
        if isinstance(session, _ContextSessions):
            selector = {"context": context_override} if context_override else {}
            opened = session.resolve(selector, pointer)
        context_name = opened.context.name if opened is not None else "default"
        provider = opened.provider if opened is not None else None
        provider_session = opened.session if opened is not None else None
        if (
            provider is None
            or getattr(provider, "supports_screenshots", False) is not True
            or not callable(getattr(provider, "capture_screenshot", None))
        ):
            raise ActionError(
                "environment",
                f"{spec_pointer}: provider does not support screenshots (supports_screenshots)",
            )
        root = Path(self.artifacts).resolve()
        legacy = getattr(session, "legacy", True)
        default_name = getattr(session, "_default", "default")
        target_dir = root
        if not legacy and context_name != default_name:
            target_dir = root / context_artifacts_path(context_name)
        target_dir.mkdir(parents=True, exist_ok=True)
        target = (target_dir / f"{name}.png").resolve()
        try:
            target.relative_to(root)
        except ValueError as error:
            raise ActionError(
                "environment",
                f"{spec_pointer}: screenshot path must stay inside artifacts directory {root}",
            ) from error
        request = ScreenshotRequest(
            name=name,
            label=label,
            role=role,
            when=event,
            flow_id=flow_id,
            pointer=spec_pointer,
            path=target,
            context=context_name,
            step_id=step_id,
            full_page=full_page,
            artifacts=self.artifacts,
        )
        result = provider.capture_screenshot(provider_session, request)
        raw_path = target
        metadata: dict[str, Any] = {}
        if isinstance(result, Mapping):
            metadata = dict(result)
            override = result.get("path")
            if isinstance(override, str) and override.strip():
                candidate = Path(override.strip())
                raw_path = candidate if candidate.is_absolute() else (root / candidate)
        elif isinstance(result, (bytes, bytearray)):
            try:
                target.write_bytes(bytes(result))
            except OSError as error:
                raise ActionError(
                    "environment", f"{spec_pointer}: cannot write screenshot {target}: {error}"
                ) from error
        elif isinstance(result, (str, Path)) and str(result).strip():
            candidate = Path(str(result))
            raw_path = candidate if candidate.is_absolute() else (root / candidate)
        elif result is not None:
            raise ActionError(
                "infrastructure",
                f"{spec_pointer}: capture_screenshot must return a mapping, path, bytes or None",
            )
        resolved = raw_path.resolve()
        try:
            relative = resolved.relative_to(root).as_posix()
        except ValueError as error:
            raise ActionError(
                "environment",
                f"{spec_pointer}: screenshot path must stay inside artifacts directory {root}",
            ) from error
        if not resolved.is_file():
            raise ActionError(
                "environment",
                f"{spec_pointer}: capture_screenshot did not write {relative}",
            )
        digest = hashlib.sha256()
        with resolved.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        media_type = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".bmp": "image/bmp",
        }.get(resolved.suffix.lower(), "image/png")
        entry: dict[str, Any] = {
            "name": name,
            "path": relative,
            "media_type": media_type,
            "role": role.strip(),
            "label": label,
            "context": context_name or "default",
            "pointer": spec_pointer,
            "size": resolved.stat().st_size,
            "sha256": digest.hexdigest(),
        }
        if step_id is not None:
            entry["step_id"] = step_id
        trace.add("artifact", flow_id, spec_pointer, detail=dict(entry))
        detail: dict[str, Any] = {
            "name": name,
            "when": spec.get("when", "always"),
            "outcome": event,
            "path": relative,
        }
        for key in ("width", "height"):
            value = metadata.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                detail[key] = value
        trace.add("screenshot", flow_id, spec_pointer, detail=detail)

    def _capture_evidence(
        self,
        value: Any,
        event: str,
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        control: _RunControl,
        *,
        context_override: str | None = None,
        step_id: str | None = None,
    ) -> None:
        if value is None:
            return
        specs = value if isinstance(value, list) else [value]
        for index, spec in enumerate(specs):
            if not isinstance(spec, Mapping):
                raise ExecutionError(f"{pointer}/evidence: must be an object or list of objects")
            spec_pointer = (
                f"{pointer}/evidence/{index}" if isinstance(value, list) else f"{pointer}/evidence"
            )
            when = spec.get("when", "success")
            if when not in ("success", "failure", "always"):
                raise ExecutionError(
                    f"{spec_pointer}/when: must be 'success', 'failure' or 'always'"
                )
            if when != "always" and when != event:
                continue
            self._capture_one_evidence(
                spec,
                spec_pointer,
                event,
                environment,
                flow_id,
                pointer,
                trace,
                session,
                control,
                context_override=context_override,
                step_id=step_id,
            )

    def _capture_one_evidence(
        self,
        spec: Mapping[str, Any],
        spec_pointer: str,
        event: str,
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        control: _RunControl,
        *,
        context_override: str | None,
        step_id: str | None,
    ) -> None:
        name = spec.get("name")
        if not isinstance(name, str) or not ir.STEP_ID_PATTERN.fullmatch(name):
            raise ExecutionError(f"{spec_pointer}/name: invalid evidence name {name!r}")
        label = spec.get("label", name)
        if not isinstance(label, str):
            raise ExecutionError(f"{spec_pointer}/label: must be a string")
        role = spec.get("role", "evidence")
        if not isinstance(role, str) or not role:
            raise ExecutionError(f"{spec_pointer}/role: must be a non-empty string")
        bind_name = spec.get("bind")
        if bind_name is not None and (not isinstance(bind_name, str) or not bind_name):
            raise ExecutionError(f"{spec_pointer}/bind: must be a non-empty binding name")
        if self.artifacts is None:
            raise ActionError(
                "environment", f"{spec_pointer}: evidence capture requires a run artifacts directory"
            )
        opened = None
        if isinstance(session, _ContextSessions):
            selector = {"context": context_override} if context_override else {}
            opened = session.resolve(selector, pointer)
        context_name = opened.context.name if opened is not None else "default"
        provider = opened.provider if opened is not None else None
        provider_session = opened.session if opened is not None else None
        state_value = spec.get("state", {})
        state = evaluate_value(state_value, environment)
        if not isinstance(state, Mapping):
            raise ExecutionError(f"{spec_pointer}/state: must evaluate to an object")
        state = dict(state)

        provider_result: Mapping[str, Any] | None = None
        if spec.get("provider") is True:
            if (
                provider is None
                or getattr(provider, "supports_evidence", False) is not True
                or not callable(getattr(provider, "capture_evidence", None))
            ):
                raise ActionError(
                    "environment",
                    f"{spec_pointer}: provider does not support evidence capture "
                    "(supports_evidence)",
                )
            request = EvidenceRequest(
                name=name,
                label=label,
                role=role,
                status=event,
                flow_id=flow_id,
                pointer=spec_pointer,
                context=context_name,
                step_id=step_id,
                state=dict(state),
                artifacts=self.artifacts,
            )
            result = provider.capture_evidence(provider_session, request)
            if result is not None:
                if not isinstance(result, Mapping):
                    raise ActionError(
                        "infrastructure",
                        f"{spec_pointer}: capture_evidence must return a mapping or None",
                    )
                provider_result = dict(result)

        capture = spec.get("capture")
        if capture is not None:
            if not isinstance(capture, Mapping):
                raise ExecutionError(f"{spec_pointer}/capture: must be an object")
            action_name = capture.get("call")
            if not isinstance(action_name, str) or not action_name:
                raise ExecutionError(f"{spec_pointer}/capture/call: must be a non-empty string")
            raw_args = capture.get("args", {})
            if not isinstance(raw_args, Mapping):
                raise ExecutionError(f"{spec_pointer}/capture/args: must be an object")
            synthetic: dict[str, Any] = {
                "call": action_name,
                "args": dict(raw_args),
            }
            if context_override:
                synthetic["context"] = context_override
            if bind_name is not None:
                synthetic["bind"] = bind_name
            self._execute_call(
                synthetic,
                environment,
                flow_id,
                f"{spec_pointer}/capture",
                trace,
                session,
                control,
            )

        document: dict[str, Any] = {
            "schema": "flowwright.evidence/v1",
            "flow_id": flow_id,
            "pointer": pointer,
            "context": context_name,
            "name": name,
            "role": role,
            "label": label,
            "status": event,
            "state": state,
        }
        if step_id is not None:
            document["step_id"] = step_id
        if provider_result is not None:
            document["provider"] = provider_result
        if bind_name is not None and capture is None:
            environment[bind_name] = dict(document)
        root = Path(self.artifacts).resolve()
        legacy = getattr(session, "legacy", True)
        default_name = getattr(session, "_default", "default")
        target_dir = root
        if not legacy and context_name != default_name:
            target_dir = root / context_artifacts_path(context_name)
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"{name}.flowwright-state.json"
        redacted = self.redactor.redact(document)
        target.write_text(
            json.dumps(redacted, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
        )
        digest = hashlib.sha256()
        with target.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        relative = target.relative_to(root).as_posix()
        entry: dict[str, Any] = {
            "name": f"{name}.flowwright-state",
            "path": relative,
            "media_type": "application/json",
            "role": role,
            "label": label,
            "context": context_name or "default",
            "pointer": spec_pointer,
            "size": target.stat().st_size,
            "sha256": digest.hexdigest(),
        }
        if step_id is not None:
            entry["step_id"] = step_id
        trace.add("artifact", flow_id, spec_pointer, detail=dict(entry))
        trace.add(
            "evidence",
            flow_id,
            spec_pointer,
            detail={
                "name": name,
                "when": spec.get("when", "success"),
                "outcome": event,
                "path": relative,
            },
        )

    def _execute_call(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        control: _RunControl,
    ) -> None:
        action_name = step.get("call")
        if not isinstance(action_name, str):
            raise ExecutionError(f"{pointer}/call: Action name must be a string")
        args = evaluate_value(step.get("args", {}), environment)
        if not isinstance(args, Mapping):
            raise ExecutionError(f"{pointer}/args: Action args must be an object")
        opened_context = session.resolve(step, pointer)
        context_name = opened_context.context.name
        provider_id = opened_context.context.provider
        legacy = getattr(session, "legacy", True)
        recorded_context = None if legacy else context_name
        spec = self.actions.get(action_name)
        if (
            not legacy
            and spec is not None
            and spec.providers
            and provider_id not in spec.providers
        ):
            raise ExecutionError(
                f"{pointer}/context: Action {action_name!r} is not available for context "
                f"{context_name!r} (provider {provider_id!r})"
            )
        if spec is not None and spec.danger == "destructive" and action_name not in self.approvals:
            error = ActionError(
                "infrastructure",
                f"{pointer}: destructive Action {action_name!r} is not approved; "
                f"approve it explicitly (--allow-danger {action_name})",
            )
            if self.recorder is not None:
                self.recorder.action(
                    pointer, action_name, args, error=error, context=recorded_context
                )
            raise error
        self._check_deadline(control, pointer, trace, flow_id)
        node_id = ir.step_id(step)
        id_detail: dict[str, Any] = {"step_id": node_id} if node_id is not None else {}
        trace.add(
            "action",
            flow_id,
            pointer,
            action=action_name,
            detail={"args": dict(args), **_context_detail(context_name, legacy), **id_detail},
        )
        context = ActionContext(
            session=opened_context.session,
            flow_id=flow_id,
            pointer=pointer,
            trace=trace,
            context=context_name,
            artifacts=self.artifacts,
            deadline=control.deadline,
            cancel=control.cancel,
            redactor=self.redactor,
            step_id=node_id,
        )
        try:
            if control.deadline is None and not control.interruptible:
                result = self.actions.invoke(context, action_name, args)
            else:
                box: dict[str, Any] = {}

                def invoke_action() -> None:
                    try:
                        box["result"] = self.actions.invoke(context, action_name, args)
                    except BaseException as caught:
                        box["error"] = caught

                worker = threading.Thread(
                    target=invoke_action,
                    name=f"flowwright-{action_name}",
                    daemon=True,
                )
                worker.start()
                if control.interruptible:
                    while worker.is_alive():
                        worker.join(0.01)
                        if control.cancel.is_set():
                            break
                        if control.deadline is not None and time.monotonic() >= control.deadline:
                            break
                else:
                    remaining = control.deadline - time.monotonic()
                    if remaining > 0:
                        worker.join(remaining)
                if worker.is_alive():
                    timeout_error = ActionTimeout(
                        f"{pointer}: run was cancelled"
                        if control.cancel.is_set()
                        else f"{pointer}: Action {action_name!r} timed out"
                    )
                    self._trigger_timeout(
                        control,
                        str(timeout_error),
                        trace=trace,
                        flow_id=flow_id,
                        pointer=pointer,
                    )
                    raise timeout_error
                if control.cancel.is_set():
                    raise ActionTimeout(f"{pointer}: run was cancelled")
                if "error" in box:
                    raise box["error"]
                result = box.get("result")
        except BaseException as caught:
            if isinstance(caught, ActionTimeout):
                self._trigger_timeout(
                    control, str(caught), trace=trace, flow_id=flow_id, pointer=pointer
                )
            if self.recorder is not None:
                self.recorder.action(
                    pointer, action_name, args, error=caught, context=recorded_context
                )
            raise
        if self.recorder is not None:
            self.recorder.action(
                pointer, action_name, args, result=result, context=recorded_context
            )
        trace.add(
            "action.result",
            flow_id,
            pointer,
            action=action_name,
            detail={"result": result, **_context_detail(context_name, legacy), **id_detail},
        )
        self._bind(step, environment, result)

    def _provider_clock(
        self,
        provider: Provider,
        session: Any,
        pointer: str,
    ) -> float:
        hook = getattr(provider, "clock", None)
        if not callable(hook):
            raise ActionError(
                "environment",
                f"{pointer}/wait: provider does not implement the clock() hook "
                "required by wait.clock='provider'",
            )
        value = hook(session)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ActionError(
                "environment",
                f"{pointer}/wait: provider clock() must return a monotonic number "
                f"of seconds, got {value!r}",
            )
        return float(value)

    def _execute_wait(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        control: _RunControl,
    ) -> None:
        wait = step.get("wait")
        if not isinstance(wait, Mapping):
            raise ExecutionError(f"{pointer}/wait: must be an object")
        action_name = wait.get("call")
        if not isinstance(action_name, str) or not action_name:
            raise ExecutionError(f"{pointer}/wait/call: must be a non-empty string")
        args = evaluate_value(wait.get("args", {}), environment)
        if not isinstance(args, Mapping):
            raise ExecutionError(f"{pointer}/wait/args: must produce an object")
        bind_name = wait.get("bind")
        if not isinstance(bind_name, str) or not bind_name:
            raise ExecutionError(f"{pointer}/wait/bind: must be a non-empty string")
        until_expr = wait.get("until")
        if not isinstance(until_expr, str) or expr.expression_body(until_expr) is None:
            raise ExecutionError(
                f"{pointer}/wait/until: must be a single ${{...}} expression"
            )
        timeout_s = wait.get("timeout_s")
        if (
            isinstance(timeout_s, bool)
            or not isinstance(timeout_s, (int, float))
            or timeout_s <= 0
        ):
            raise ExecutionError(f"{pointer}/wait/timeout_s: must be positive")
        timeout_s = float(timeout_s)
        poll_ms = wait.get("poll_ms", 100)
        if (
            isinstance(poll_ms, bool)
            or not isinstance(poll_ms, int)
            or poll_ms < 1
            or poll_ms > 60000
        ):
            raise ExecutionError(
                f"{pointer}/wait/poll_ms: must be an integer between 1 and 60000"
            )
        max_backoff_value = wait.get("max_backoff_ms")
        if max_backoff_value is None:
            max_backoff_ms = poll_ms
        else:
            if (
                isinstance(max_backoff_value, bool)
                or not isinstance(max_backoff_value, int)
                or max_backoff_value < poll_ms
                or max_backoff_value > 60000
            ):
                raise ExecutionError(
                    f"{pointer}/wait/max_backoff_ms: must be an integer between "
                    f"poll_ms ({poll_ms}) and 60000"
                )
            max_backoff_ms = max_backoff_value
        jitter = wait.get("jitter", 0.0)
        if (
            isinstance(jitter, bool)
            or not isinstance(jitter, (int, float))
            or jitter < 0
            or jitter > 1
        ):
            raise ExecutionError(f"{pointer}/wait/jitter: must be between 0 and 1")
        clock_mode = wait.get("clock", "wall")
        if clock_mode not in ("wall", "provider"):
            raise ExecutionError(
                f"{pointer}/wait/clock: must be 'wall' or 'provider'"
            )
        timeout_message = wait.get("message")
        if timeout_message is not None and not isinstance(timeout_message, str):
            raise ExecutionError(f"{pointer}/wait/message: must be a string")

        opened = session.resolve(step, pointer)
        context_name = opened.context.name
        provider_id = opened.context.provider
        legacy = getattr(session, "legacy", True)
        recorded_context = None if legacy else context_name
        spec = self.actions.get(action_name)
        if (
            not legacy
            and spec is not None
            and spec.providers
            and provider_id not in spec.providers
        ):
            raise ExecutionError(
                f"{pointer}/wait: Action {action_name!r} is not available for context "
                f"{context_name!r} (provider {provider_id!r})"
            )

        trace.add(
            "wait.start",
            flow_id,
            pointer,
            detail={
                "action": action_name,
                "clock": clock_mode,
                "poll_ms": poll_ms,
                "timeout_s": timeout_s,
                **_context_detail(context_name, legacy),
            },
        )
        started_wall = time.monotonic()
        started_clock = (
            self._provider_clock(opened.provider, opened.session, pointer)
            if clock_mode == "provider"
            else started_wall
        )
        attempts = 0
        delay_ms = poll_ms
        attempt_step: dict[str, Any] = {
            "call": action_name,
            "args": dict(args),
            "bind": bind_name,
        }
        if "context" in step:
            attempt_step["context"] = step["context"]
        wait_step_id = ir.step_id(step)
        if wait_step_id is not None:
            attempt_step["id"] = wait_step_id

        while True:
            self._check_deadline(control, pointer, trace, flow_id)
            attempts += 1
            self._execute_call(
                attempt_step,
                environment,
                flow_id,
                f"{pointer}/wait",
                trace,
                session,
                control,
            )
            if bind_name not in environment:
                raise ExecutionError(
                    f"{pointer}/wait: Action {action_name!r} did not bind {bind_name!r}"
                )
            condition = self._expression(until_expr, environment)
            if not isinstance(condition, bool):
                raise ExecutionError(
                    f"{pointer}/wait/until: expression must evaluate to a boolean"
                )
            elapsed_wall = time.monotonic() - started_wall
            elapsed = elapsed_wall
            if clock_mode == "provider":
                now_clock = self._provider_clock(opened.provider, opened.session, pointer)
                elapsed = max(0.0, now_clock - started_clock)
            if condition:
                trace.add(
                    "wait.success",
                    flow_id,
                    pointer,
                    detail={
                        "attempts": attempts,
                        "elapsed_s": round(elapsed, 6),
                        "elapsed_wall_s": round(elapsed_wall, 6),
                        **_context_detail(context_name, legacy),
                    },
                )
                return
            if elapsed >= timeout_s:
                trace.add(
                    "wait.timeout",
                    flow_id,
                    pointer,
                    status="failed",
                    detail={
                        "attempts": attempts,
                        "elapsed_s": round(elapsed, 6),
                        "elapsed_wall_s": round(elapsed_wall, 6),
                        "clock": clock_mode,
                        **_context_detail(context_name, legacy),
                    },
                )
                reason = timeout_message or (
                    f"condition was not satisfied within {timeout_s:g}s"
                )
                raise AssertionFailure(
                    f"{pointer}/wait: {reason} "
                    f"(after {attempts} attempt(s), clock={clock_mode}, "
                    f"elapsed={elapsed:.3f}s)"
                )

            delay_s = delay_ms / 1000.0
            if jitter:
                delay_s *= random.uniform(1.0 - float(jitter), 1.0 + float(jitter))
            if clock_mode == "wall":
                remaining = max(0.0, timeout_s - elapsed_wall)
                delay_s = min(delay_s, remaining)
            if delay_s > 0.0:
                if control.cancel.wait(delay_s):
                    self._check_deadline(control, pointer, trace, flow_id)
            if max_backoff_ms > poll_ms:
                delay_ms = min(max_backoff_ms, max(poll_ms, delay_ms * 2))

    def _execute_select(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        control: _RunControl,
    ) -> None:
        selection = step.get("select")
        if not isinstance(selection, Mapping):
            raise ExecutionError(f"{pointer}/select: must be an object")
        source = self._expression(selection.get("from"), environment)
        if not isinstance(source, list):
            raise ExecutionError(f"{pointer}/select/from: expression did not produce a list")
        items = list(source)
        expand = selection.get("expand")
        if expand is not None:
            if not isinstance(expand, str):
                raise ExecutionError(f"{pointer}/select/expand: must be a field name")
            expanded: list[Any] = []
            for item in items:
                if not isinstance(item, Mapping) or expand not in item:
                    raise ExecutionError(f"{pointer}/select/expand: missing field {expand!r}")
                value = item[expand]
                if not isinstance(value, list):
                    raise ExecutionError(f"{pointer}/select/expand: field {expand!r} is not a list")
                expanded.extend(value)
            items = expanded
        where = selection.get("where")
        if where is not None:
            filtered: list[Any] = []
            for item in items:
                inner = dict(environment)
                inner["item"] = item
                if bool(self._expression(where, inner)):
                    filtered.append(item)
            items = filtered
        limit = selection.get("limit")
        if limit is not None:
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                raise ExecutionError(f"{pointer}/select/limit: must be a positive integer")
            items = items[:limit]
        trace.add("select", flow_id, pointer, detail={"count": len(items)})
        self._bind(step, environment, items)

    def _execute_if(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        stack: list[str],
        control: _RunControl,
    ) -> None:
        branch_key = "then" if bool(self._expression(step.get("if"), environment)) else "else"
        branch = step.get(branch_key, [])
        if not isinstance(branch, list):
            raise ExecutionError(f"{pointer}/{branch_key}: must be a list of steps")
        trace.add("if", flow_id, pointer, detail={"branch": branch_key})
        self._execute_sequence(
            branch, dict(environment), flow_id, f"{pointer}/{branch_key}", trace, session, stack, control
        )

    def _execute_foreach(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        stack: list[str],
        control: _RunControl,
    ) -> None:
        items = self._expression(step.get("foreach"), environment)
        if not isinstance(items, list):
            raise ExecutionError(f"{pointer}/foreach: expression did not produce a list")
        maximum = step.get("max_iterations")
        if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum < 1:
            raise ExecutionError(f"{pointer}/max_iterations: must be a positive integer")
        if len(items) > maximum:
            raise ExecutionError(f"{pointer}/foreach: {len(items)} item(s) exceed max_iterations {maximum}")
        loop_name = step.get("as")
        if not isinstance(loop_name, str):
            raise ExecutionError(f"{pointer}/as: loop variable must be a string")
        body = step.get("steps")
        if not isinstance(body, list):
            raise ExecutionError(f"{pointer}/steps: must be a list")
        for index, item in enumerate(items):
            self._check_deadline(control, pointer, trace, flow_id)
            child = dict(environment)
            child[loop_name] = item
            trace.add("foreach.item", flow_id, pointer, detail={"index": index})
            self._execute_sequence(
                body, child, flow_id, f"{pointer}/steps", trace, session, stack, control
            )

    def _execute_parallel(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        stack: list[str],
        control: _RunControl,
    ) -> None:
        parallel = step.get("parallel")
        if not isinstance(parallel, Mapping):
            raise ExecutionError(f"{pointer}/parallel: must be an object")
        raw_branches = parallel.get("branches")
        if not isinstance(raw_branches, list) or not raw_branches:
            raise ExecutionError(f"{pointer}/parallel/branches: must be a non-empty list")
        branches: list[tuple[list[Any], list[tuple[str, str]], str]] = []
        for index, branch in enumerate(raw_branches):
            branch_pointer = f"{pointer}/parallel/branches/{index}"
            if isinstance(branch, list):
                branches.append((branch, [], branch_pointer))
                continue
            if not isinstance(branch, Mapping):
                raise ExecutionError(f"{branch_pointer}: must be a step list or branch object")
            steps = branch.get("steps")
            if not isinstance(steps, list):
                raise ExecutionError(f"{branch_pointer}/steps: must be a list")
            try:
                outputs = ir.output_pairs(branch.get("outputs"), f"{branch_pointer}/outputs")
            except ValueError as error:
                raise ExecutionError(str(error)) from error
            branches.append((steps, outputs, f"{branch_pointer}/steps"))
        maximum = parallel.get("max_concurrency", len(branches))
        if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum < 1:
            raise ExecutionError(f"{pointer}/parallel/max_concurrency: must be a positive integer")
        workers = min(maximum, len(branches))

        def run_branch(index: int, steps: list[Any], branch_pointer: str) -> dict[str, Any]:
            branch_control = control.clone(control.deadline, interruptible=True)
            branch_environment = dict(environment)
            self._execute_sequence(
                steps,
                branch_environment,
                flow_id,
                branch_pointer,
                trace,
                session,
                stack,
                branch_control,
            )
            return branch_environment

        failures: list[tuple[int, Exception]] = []
        branch_environments: dict[int, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(run_branch, index, steps, branch_pointer): index
                for index, (steps, _outputs, branch_pointer) in enumerate(branches)
            }
            for future in as_completed(futures):
                index = futures[future]
                try:
                    branch_environments[index] = future.result()
                except Exception as caught:
                    failures.append((index, caught))
        if failures:
            failures.sort(key=lambda item: item[0])
            raise failures[0][1]
        published: list[dict[str, str]] = []
        claimed: set[str] = set()
        for index, (_steps, outputs, branch_pointer) in enumerate(branches):
            branch_env = branch_environments[index]
            for from_name, to_name in outputs:
                if from_name not in branch_env:
                    raise ExecutionError(
                        f"{branch_pointer}/outputs: branch did not bind {from_name!r}"
                    )
                if to_name in claimed or to_name in environment:
                    raise ExecutionError(
                        f"{branch_pointer}/outputs: binding {to_name!r} collides with a "
                        "parent or sibling branch output"
                    )
                claimed.add(to_name)
                environment[to_name] = branch_env[from_name]
                published.append({"from": from_name, "to": to_name})
        detail: dict[str, Any] = {"branches": len(branches)}
        if published:
            detail["outputs"] = published
        trace.add("parallel", flow_id, pointer, detail=detail)

    def _execute_call_flow(
        self,
        step: Mapping[str, Any],
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        session: Any,
        stack: list[str],
        control: _RunControl,
    ) -> None:
        target_id = step.get("call_flow")
        if not isinstance(target_id, str):
            raise ExecutionError(f"{pointer}/call_flow: target must be a string")
        target = self.flows.get(target_id)
        if target is None:
            raise ExecutionError(f"{pointer}/call_flow: unknown Flow {target_id!r}")
        if "run" in target:
            raise ExecutionError(f"{pointer}/call_flow: {target_id!r} has run and cannot be called")
        if target_id in stack:
            raise ExecutionError(f"{pointer}/call_flow: cycle through {target_id!r}")
        _validate_declared_schemas(target, f"{pointer}/call_flow {target_id!r}")
        inputs = evaluate_value(step.get("inputs", {}), environment)
        if not isinstance(inputs, Mapping):
            raise ExecutionError(f"{pointer}/inputs: must evaluate to an object")
        target_inputs = target.get("inputs")
        if target_inputs is not None:
            findings = schema.validate_instance(target_inputs, dict(inputs))
            if findings:
                raise ExecutionError(f"{pointer}/inputs: {findings[0]}")
        target_environment: dict[str, Any] = {"inputs": dict(inputs)}
        trace.add("call_flow.start", flow_id, pointer, detail={"target": target_id})

        def run_target_finally() -> Exception | None:
            steps_finally = target.get("finally")
            if not isinstance(steps_finally, list):
                return None
            cleanup_control = control.clone(control.deadline)
            try:
                self._execute_sequence(
                    steps_finally,
                    target_environment,
                    target_id,
                    f"/flows/{target_id}/finally",
                    trace,
                    session,
                    [*stack, target_id],
                    cleanup_control,
                )
            except Exception as caught:
                trace.add(
                    "call_flow.cleanup",
                    flow_id,
                    pointer,
                    status="error",
                    detail={"target": target_id, "error": str(caught)},
                )
                return caught
            return None

        try:
            self._execute_sequence(
                target.get("steps", []),
                target_environment,
                target_id,
                f"/flows/{target_id}/steps",
                trace,
                session,
                [*stack, target_id],
                control,
            )
        except Exception:
            run_target_finally()
            raise
        cleanup_error = run_target_finally()
        if cleanup_error is not None:
            raise cleanup_error
        outputs: dict[str, Any] = {}
        declared = target.get("outputs")
        if isinstance(declared, Mapping):
            properties = declared.get("properties")
            if isinstance(properties, Mapping):
                for name in properties:
                    if name not in target_environment:
                        raise ExecutionError(f"{target_id}: did not bind declared output {name!r}")
                    outputs[name] = target_environment[name]
            findings = schema.validate_instance(declared, outputs)
            if findings:
                raise ExecutionError(f"{target_id} outputs: {findings[0]}")
        mapping = step.get("outputs")
        if mapping is None:
            environment.update(outputs)
        else:
            try:
                pairs = ir.output_pairs(mapping, f"{pointer}/outputs")
            except ValueError as error:
                raise ExecutionError(str(error)) from error
            for from_name, local in pairs:
                if from_name not in outputs:
                    raise ExecutionError(
                        f"{pointer}/outputs: {target_id!r} has no output {from_name!r}"
                    )
                environment[local] = outputs[from_name]
        trace.add("call_flow.end", flow_id, pointer, detail={"target": target_id})

    @staticmethod
    def _bind(step: Mapping[str, Any], environment: dict[str, Any], value: Any) -> None:
        name = step.get("bind")
        if name is None:
            return
        if not isinstance(name, str):
            raise ExecutionError("bind must be a string")
        environment[name] = value

    @staticmethod
    def _expression(text: Any, environment: Mapping[str, Any]) -> Any:
        if not isinstance(text, str):
            raise ExecutionError("expected an expression string")
        body = expr.expression_body(text)
        if body is None:
            raise ExecutionError(f"expected a single ${{...}} expression, got {text!r}")
        return evaluate_expression(body, dict(environment))

    def _apply_assert(
        self,
        assertion: Any,
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        soft_failures: list[str],
    ) -> None:
        if assertion is None:
            return
        if not isinstance(assertion, Mapping):
            raise ExecutionError(f"{pointer}: assert must be an object")
        default_soft = assertion.get("soft", False)
        if not isinstance(default_soft, bool):
            raise ExecutionError(f"{pointer}: assert.soft must be a boolean")
        checks = assertion.get("checks")
        if checks is not None:
            mixed = [key for key in ("value", *PREDICATES) if key in assertion]
            if mixed:
                raise ExecutionError(
                    f"{pointer}: assert cannot combine checks with {mixed[0]!r}"
                )
            if not isinstance(checks, list) or not checks:
                raise ExecutionError(f"{pointer}: assert.checks must be a non-empty list")
            total = len(checks)
            for index, check in enumerate(checks):
                self._evaluate_check(
                    check,
                    environment,
                    flow_id,
                    f"{pointer}/checks/{index}",
                    trace,
                    soft_failures,
                    default_soft,
                    index,
                    total,
                )
            return
        self._evaluate_check(
            assertion,
            environment,
            flow_id,
            pointer,
            trace,
            soft_failures,
            default_soft,
            None,
            1,
        )

    def _evaluate_check(
        self,
        check: Any,
        environment: dict[str, Any],
        flow_id: str,
        pointer: str,
        trace: TraceWriter,
        soft_failures: list[str],
        default_soft: bool,
        index: int | None,
        total: int,
    ) -> None:
        if not isinstance(check, Mapping):
            raise ExecutionError(f"{pointer}: assertion check must be an object")
        soft = check.get("soft", default_soft)
        if not isinstance(soft, bool):
            raise ExecutionError(f"{pointer}: soft must be a boolean")
        actual = self._expression(check.get("value"), environment)
        predicates = [name for name in PREDICATES if name in check]
        if len(predicates) != 1:
            raise ExecutionError(f"{pointer}: assert needs exactly one predicate")
        name = predicates[0]
        expected = evaluate_value(check[name], environment)
        ok = self._compare(name, actual, expected, pointer)
        message = None
        if not ok:
            raw = str(
                check.get("message") or f"assert {name} failed: {actual!r} vs {expected!r}"
            )
            message = f"check {index + 1}/{total}: {raw}" if index is not None else raw
        detail: dict[str, Any] = {
            "predicate": name, "actual": actual, "expected": expected,
        }
        if index is not None:
            detail["check"] = index
            detail["checks"] = total
        if soft:
            detail["soft"] = True
        if message is not None:
            detail["error"] = message
        trace.add(
            "assert",
            flow_id,
            pointer,
            status="ok" if ok else "failed",
            detail=detail,
        )
        if not ok:
            if soft:
                soft_failures.append(message or "soft assertion failed")
                return
            raise AssertionFailure(message or "assertion failed")

    @staticmethod
    def _equal(left: Any, right: Any) -> bool:
        if isinstance(left, bool) or isinstance(right, bool):
            return isinstance(left, bool) and isinstance(right, bool) and left == right
        return left == right

    def _compare(self, name: str, actual: Any, expected: Any, pointer: str) -> bool:
        if name == "eq":
            return self._equal(actual, expected)
        if name == "ne":
            return not self._equal(actual, expected)
        if name == "contains":
            if isinstance(actual, str):
                return isinstance(expected, str) and expected in actual
            if isinstance(actual, (list, tuple, dict, set)):
                return any(self._equal(item, expected) for item in actual)
            raise ExecutionError(f"{pointer}: contains needs a string, list or map")
        if name == "regex":
            if not isinstance(actual, str) or not isinstance(expected, str):
                raise ExecutionError(f"{pointer}: regex needs two strings")
            try:
                return re.search(expected, actual) is not None
            except re.error as error:
                raise ExecutionError(f"{pointer}: invalid regex: {error}") from error
        if name == "in_range":
            if not isinstance(expected, (list, tuple)) or len(expected) != 2:
                raise ExecutionError(f"{pointer}: in_range needs exactly two bounds")
            try:
                return expected[0] <= actual <= expected[1]
            except TypeError as error:
                raise ExecutionError(f"{pointer}: in_range bounds do not compare to the value") from error
        if name == "one_of":
            if not isinstance(expected, (list, tuple)):
                raise ExecutionError(f"{pointer}: one_of needs a list")
            return any(self._equal(actual, item) for item in expected)
        try:
            if name == "lt":
                return actual < expected
            if name == "le":
                return actual <= expected
            if name == "gt":
                return actual > expected
            if name == "ge":
                return actual >= expected
        except TypeError as error:
            raise ExecutionError(f"{pointer}: {name} cannot compare {actual!r} and {expected!r}") from error
        raise ExecutionError(f"{pointer}: unknown predicate {name!r}")

    def _with_retry(
        self,
        action: Any,
        retry: Mapping[str, Any],
        pointer: str,
        trace: TraceWriter,
        flow_id: str,
        control: _RunControl,
        environment: Mapping[str, Any] | None = None,
    ) -> Any:
        attempts = retry.get("attempts")
        timeout_s = retry.get("timeout_s")
        backoff_ms = retry.get("backoff_ms", 0)
        on = retry.get("on")
        when = retry.get("when")
        if attempts is None and timeout_s is None:
            raise ExecutionError(f"{pointer}/retry: attempts or timeout_s is required")
        if attempts is not None and (
            not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 1
        ):
            raise ExecutionError(f"{pointer}/retry/attempts: must be a positive integer")
        if timeout_s is not None and (
            not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool) or timeout_s <= 0
        ):
            raise ExecutionError(f"{pointer}/retry/timeout_s: must be positive")
        if not isinstance(backoff_ms, int) or isinstance(backoff_ms, bool) or backoff_ms < 0:
            raise ExecutionError(f"{pointer}/retry/backoff_ms: must be a non-negative integer")
        on_categories: frozenset[str] | None = None
        if on is not None:
            if (
                not isinstance(on, list)
                or not on
                or any(not isinstance(item, str) or item not in RETRY_CATEGORIES for item in on)
                or len(set(on)) != len(on)
            ):
                raise ExecutionError(
                    f"{pointer}/retry/on: must be a non-empty list of unique categories "
                    f"from {list(RETRY_CATEGORIES)}"
                )
            on_categories = frozenset(on)
        if when is not None:
            if not isinstance(when, str) or expr.expression_body(when) is None:
                raise ExecutionError(f"{pointer}/retry/when: must be a single ${{...}} expression")

        started = time.monotonic()
        attempt = 0
        last_category = "assertion"
        trace.add(
            "retry.start",
            flow_id,
            pointer,
            detail={
                "attempts": attempts,
                "timeout_s": timeout_s,
                "on": list(on) if on is not None else None,
                "when": when,
            },
        )
        while True:
            elapsed = time.monotonic() - started
            if timeout_s is not None and elapsed >= timeout_s:
                trace.add("retry.timeout", flow_id, pointer, status="failed")
                raise RetryError(f"{pointer}: retry timed out after {timeout_s}s", last_category)
            self._check_deadline(control, pointer, trace, flow_id)
            attempt += 1
            trace.add("retry.attempt", flow_id, pointer, detail={"attempt": attempt})
            try:
                result = action()
            except ActionTimeout as caught:
                trace.add(
                    "retry.failure",
                    flow_id,
                    pointer,
                    status="error",
                    detail={
                        "attempt": attempt,
                        "category": caught.category,
                        "error": str(caught),
                    },
                )
                trace.add(
                    "retry.stop",
                    flow_id,
                    pointer,
                    status="error",
                    detail={"attempt": attempt, "reason": "timeout"},
                )
                raise
            except ActionError as caught:
                last_category = caught.category
                trace.add(
                    "retry.failure",
                    flow_id,
                    pointer,
                    status="failed" if caught.category == "assertion" else "error",
                    detail={
                        "attempt": attempt,
                        "category": caught.category,
                        "error": str(caught),
                    },
                )
                if on_categories is not None and caught.category not in on_categories:
                    trace.add(
                        "retry.stop",
                        flow_id,
                        pointer,
                        status="failed" if caught.category == "assertion" else "error",
                        detail={
                            "attempt": attempt,
                            "reason": "category",
                            "category": caught.category,
                        },
                    )
                    raise
                if when is not None:
                    body = expr.expression_body(when)
                    allowed = evaluate_expression(
                        str(body),
                        {
                            **(dict(environment) if environment is not None else {}),
                            "error": {"category": caught.category, "message": str(caught)},
                            "attempt": attempt,
                        },
                    )
                    if not isinstance(allowed, bool):
                        raise ExecutionError(f"{pointer}/retry/when must evaluate to a boolean")
                    if not allowed:
                        trace.add(
                            "retry.stop",
                            flow_id,
                            pointer,
                            status="failed" if caught.category == "assertion" else "error",
                            detail={"attempt": attempt, "reason": "predicate"},
                        )
                        raise
                if attempts is not None and attempt >= attempts:
                    raise RetryError(
                        f"{pointer}: retry exhausted after {attempt} attempt(s): {caught}", caught.category
                    ) from caught
                if timeout_s is not None and time.monotonic() - started >= timeout_s:
                    raise RetryError(
                        f"{pointer}: retry timed out after {timeout_s}s", caught.category
                    ) from caught
                if backoff_ms:
                    delay = backoff_ms / 1000
                    if control.deadline is not None:
                        remaining = control.deadline - time.monotonic()
                        if remaining <= 0:
                            self._check_deadline(control, pointer, trace, flow_id)
                        delay = min(delay, remaining)
                    if control.cancel.wait(delay):
                        self._check_deadline(control, pointer, trace, flow_id)
            else:
                trace.add("retry.success", flow_id, pointer, detail={"attempt": attempt})
                return result
