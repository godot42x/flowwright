from __future__ import annotations

import re
from typing import Any

from flowwright.actions import ActionContext, ActionRegistry
from flowwright.errors import ActionError, AssertionFailure

from ._common import RESULT_OBJECT, read_text, resolve_path


def _matches(lines: list[str], args: dict[str, Any]) -> list[str]:
    pattern = str(args.get("pattern", ""))
    flags = re.IGNORECASE if bool(args.get("ignore_case", False)) else 0
    regex = None
    if bool(args.get("regex", False)):
        try:
            regex = re.compile(pattern, flags)
        except re.error as error:
            raise ActionError("environment", f"invalid regex {pattern!r}: {error}") from error
    elif bool(args.get("ignore_case", False)):
        lowered = pattern.lower()
        return [line for line in lines if lowered in line.lower()]
    if regex is not None:
        return [line for line in lines if regex.search(line)]
    return [line for line in lines if pattern in line]


def count(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    path = resolve_path(args["path"])
    lines = read_text(path, str(args.get("encoding", "utf-8"))).splitlines()
    matched = _matches(lines, args)
    limit = int(args.get("limit", 10))
    return {"path": str(path), "count": len(matched), "matches": matched[:limit]}


def tail(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    path = resolve_path(args["path"])
    lines = read_text(path, str(args.get("encoding", "utf-8"))).splitlines()
    count_lines = int(args.get("lines", 50))
    selected = lines[-count_lines:] if count_lines > 0 else []
    return {"path": str(path), "lines": selected, "text": "\n".join(selected)}


def assert_contains(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    path = resolve_path(args["path"])
    lines = read_text(path, str(args.get("encoding", "utf-8"))).splitlines()
    matched = _matches(lines, args)
    expected = bool(args.get("expect", True))
    found = bool(matched)
    if found != expected:
        raise AssertionFailure(
            f"log {path} contains pattern {args['pattern']!r}: {found}, expected {expected}"
        )
    return {"path": str(path), "count": len(matched), "matches": matched[:10]}


_MATCH_ARGS = {
    "path": {"type": "string", "minLength": 1},
    "pattern": {"type": "string"},
    "regex": {"type": "boolean"},
    "ignore_case": {"type": "boolean"},
    "encoding": {"type": "string", "minLength": 1},
}


def register(registry: ActionRegistry) -> None:
    registry.register(
        "log.count",
        count,
        description='Count lines matching a pattern in a log file.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["path", "pattern"],
            "properties": {**_MATCH_ARGS, "limit": {"type": "integer", "minimum": 0}},
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
    registry.register(
        "log.tail",
        tail,
        description='Return the last N lines of a text log file.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["path"],
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "lines": {"type": "integer", "minimum": 0},
                "encoding": {"type": "string", "minLength": 1},
            },
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
    registry.register(
        "log.assert_contains",
        assert_contains,
        description='Assert that a log file contains or omits lines matching a pattern.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["path", "pattern"],
            "properties": {**_MATCH_ARGS, "expect": {"type": "boolean"}},
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
