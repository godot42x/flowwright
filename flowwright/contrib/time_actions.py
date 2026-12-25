from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from flowwright.actions import ActionContext, ActionRegistry

from ._common import RESULT_OBJECT


def sleep(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    seconds = float(args["seconds"])
    context.check_active()
    end = time.monotonic() + seconds
    while True:
        context.check_active()
        remaining = end - time.monotonic()
        if remaining <= 0:
            break
        wait_for = min(remaining, 0.05) if context.deadline is not None else remaining
        if context.cancel.wait(wait_for):
            context.check_active()
    context.check_active()
    return {"seconds": seconds}


def now(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    unix = time.time()
    return {
        "unix": unix,
        "iso": datetime.fromtimestamp(unix, tz=timezone.utc).isoformat(),
    }


def register(registry: ActionRegistry) -> None:
    registry.register(
        "time.sleep",
        sleep,
        description='Sleep for the requested number of seconds.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["seconds"],
            "properties": {"seconds": {"type": "number", "minimum": 0}},
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
    registry.register(
        "time.now",
        now,
        description='Return the current wall-clock time as epoch seconds.',
        args_schema={"type": "object", "additionalProperties": False, "properties": {}},
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
