from __future__ import annotations

from typing import Any

from flowwright.actions import ActionContext, ActionRegistry
from flowwright.errors import ActionError, AssertionFailure

from ._common import RESULT_OBJECT, read_json, read_text, resolve_path


def exists(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    path = resolve_path(args["path"])
    exists_now = path.exists()
    size = path.stat().st_size if path.is_file() else None
    return {
        "path": str(path),
        "exists": exists_now,
        "is_file": path.is_file(),
        "is_dir": path.is_dir(),
        "size": size,
    }


def read_text_action(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    path = resolve_path(args["path"])
    text = read_text(path, str(args.get("encoding", "utf-8")))
    return {"path": str(path), "text": text, "size": len(text.encode("utf-8"))}


def read_json_action(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    path = resolve_path(args["path"])
    document = read_json(path)
    return {"path": str(path), "json": document}


def write_text_action(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    path = resolve_path(args["path"])
    encoding = str(args.get("encoding", "utf-8"))
    append = bool(args.get("append", False))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a" if append else "w", encoding=encoding, newline="") as stream:
            stream.write(args["text"])
    except OSError as error:
        raise ActionError("environment", f"cannot write {path}: {error}") from error
    return {"path": str(path), "size": path.stat().st_size}


def glob_action(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    root = resolve_path(args.get("root", "."))
    pattern = args["pattern"]
    recursive = bool(args.get("recursive", False))
    if not root.is_dir():
        raise ActionError("environment", f"glob root is not a directory: {root}")
    matches = root.rglob(pattern) if recursive else root.glob(pattern)
    paths = sorted(str(path) for path in matches if path.is_file())
    return {"paths": paths, "count": len(paths)}


def assert_contains(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    path = resolve_path(args["path"])
    text = read_text(path, str(args.get("encoding", "utf-8")))
    expected = args["text"]
    found = expected in text
    if not found and bool(args.get("expect", True)):
        raise AssertionFailure(f"file {path} does not contain {expected!r}")
    if found and not bool(args.get("expect", True)):
        raise AssertionFailure(f"file {path} unexpectedly contains {expected!r}")
    return {"path": str(path), "contains": found}


def register(registry: ActionRegistry) -> None:
    registry.register(
        "file.exists",
        exists,
        description='Check whether a filesystem path exists.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["path"],
            "properties": {
                "path": {"type": "string", "minLength": 1},
            },
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
    registry.register(
        "file.read_text",
        read_text_action,
        description='Read a UTF-8 text file and return its contents.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["path"],
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "encoding": {"type": "string", "minLength": 1},
            },
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
    registry.register(
        "file.read_json",
        read_json_action,
        description='Read and parse a JSON file.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["path"],
            "properties": {"path": {"type": "string", "minLength": 1}},
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
    registry.register(
        "file.write_text",
        write_text_action,
        description='Write or append text to a file (guarded mutation).',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["path", "text"],
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "text": {"type": "string"},
                "encoding": {"type": "string", "minLength": 1},
                "append": {"type": "boolean"},
            },
        },
        result_schema=RESULT_OBJECT,
        effects=("mutate",),
        danger="guarded",
    )
    registry.register(
        "file.glob",
        glob_action,
        description='List files matching a glob pattern.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["pattern"],
            "properties": {
                "pattern": {"type": "string", "minLength": 1},
                "root": {"type": "string", "minLength": 1},
                "recursive": {"type": "boolean"},
            },
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
    registry.register(
        "file.assert_contains",
        assert_contains,
        description='Assert that a text file contains or omits a substring.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["path", "text"],
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "text": {"type": "string"},
                "encoding": {"type": "string", "minLength": 1},
                "expect": {"type": "boolean"},
            },
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
