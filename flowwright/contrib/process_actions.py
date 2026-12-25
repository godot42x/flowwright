from __future__ import annotations

import re
import time
from typing import Any

from flowwright.actions import ActionContext, ActionRegistry
from flowwright.errors import ActionError, ActionTimeout, AssertionFailure

from ._common import RESULT_OBJECT, session_of
from .process_provider import _signal_name


def _session(context: ActionContext) -> Any:
    session = session_of(context)
    if not callable(getattr(session, "poll", None)):
        raise ActionError("environment", "process Actions need the process provider session")
    return session


def exit_code(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context)
    return {"exit_code": session.poll(), "pid": getattr(session, "pid", None)}


def wait(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context)
    timeout = args.get("timeout_s")
    start = time.monotonic()
    deadline = None
    if timeout is not None:
        deadline = start + float(timeout)
    if context.deadline is not None:
        deadline = context.deadline if deadline is None else min(deadline, context.deadline)
    while True:
        context.check_active()
        code = session.poll()
        if code is not None:
            return {"exit_code": code, "pid": getattr(session, "pid", None)}
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if context.deadline is not None and deadline == context.deadline:
                    context.check_active()
                raise ActionTimeout(
                    f"process {getattr(session, 'pid', '?')} did not exit within "
                    f"{args.get('timeout_s')}s"
                )
            wait_for = min(0.05, remaining)
        else:
            wait_for = 0.05
        if context.cancel.wait(wait_for):
            context.check_active()


def signal_action(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context)
    try:
        sig = _signal_name(args["signal"])
    except ValueError as error:
        raise ActionError("environment", str(error)) from error
    send = getattr(session, "send_signal", None)
    if not callable(send):
        raise ActionError("environment", "process session cannot receive signals")
    send(sig)
    return {"pid": getattr(session, "pid", None), "signal": sig}


def log_text(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context)
    lines = args.get("lines")
    if lines is not None and (isinstance(lines, bool) or not isinstance(lines, int) or lines < 1):
        raise ActionError("environment", "lines must be a positive integer")
    reader = getattr(session, "log_text", None)
    if not callable(reader):
        raise ActionError("environment", "process session has no log reader")
    text = reader(lines) if lines is not None else reader()
    return {"text": text, "lines": len(text.splitlines())}


def log_contains(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context)
    reader = getattr(session, "log_text", None)
    if not callable(reader):
        raise ActionError("environment", "process session has no log reader")
    pattern = str(args["pattern"])
    regex: re.Pattern[str] | None = None
    if args.get("regex", False):
        try:
            regex = re.compile(pattern)
        except re.error as error:
            raise ActionError("environment", f"invalid regex {pattern!r}: {error}") from error
    timeout_s = float(args.get("timeout_s", 0.0))
    deadline = time.monotonic() + timeout_s
    while True:
        context.check_active()
        text = reader()
        if regex is not None:
            match = regex.search(text)
            if match:
                line = next(
                    (item for item in text.splitlines() if regex.search(item)),
                    match.group(0),
                )
                return {"matched": True, "line": line}
        elif pattern in text:
            line = next((item for item in text.splitlines() if pattern in item), pattern)
            return {"matched": True, "line": line}
        if time.monotonic() >= deadline:
            raise AssertionFailure(
                f"process log did not contain {pattern!r} within {timeout_s:g}s"
            )
        if context.cancel.wait(min(0.05, max(0.0, deadline - time.monotonic()))):
            context.check_active()


def register(registry: ActionRegistry) -> None:
    registry.register(
        "process.exit_code",
        exit_code,
        description='Read the exit code of the managed process provider session.',
        args_schema={"type": "object", "additionalProperties": False, "properties": {}},
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("process",),
    )
    registry.register(
        "process.wait",
        wait,
        description='Wait for the managed process to exit within a timeout.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {"timeout_s": {"type": "number", "exclusiveMinimum": 0}},
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("process",),
    )
    registry.register(
        "process.signal",
        signal_action,
        description='Send a signal to the managed process (guarded).',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["signal"],
            "properties": {"signal": {"oneOf": [{"type": "string", "minLength": 1}, {"type": "integer"}]}},
        },
        result_schema=RESULT_OBJECT,
        effects=("external",),
        danger="guarded",
        providers=("process",),
    )
    registry.register(
        "process.log_text",
        log_text,
        description='Return recent lines from the managed process output log.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {"lines": {"type": "integer", "minimum": 1}},
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("process",),
    )
    registry.register(
        "process.log_contains",
        log_contains,
        description='Wait until the managed process log matches a substring or regex.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["pattern"],
            "properties": {
                "pattern": {"type": "string", "minLength": 1},
                "regex": {"type": "boolean"},
                "timeout_s": {"type": "number", "minimum": 0},
            },
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("process",),
    )
