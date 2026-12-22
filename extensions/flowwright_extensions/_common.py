from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from flowwright.actions import ActionContext
from flowwright.errors import ActionError

RESULT_OBJECT = {"type": "object"}


def session_of(context: ActionContext) -> Any:
    if context.session is None:
        raise ActionError("environment", "this Action needs an open provider session")
    return context.session


def resolve_path(value: str, *, base: Path | None = None) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute() and base is not None:
        path = base / path
    return path


def artifact_output_path(context: ActionContext, value: str) -> Path:
    path = Path(value)
    if not path.is_absolute() and context.artifacts is not None:
        path = Path(context.artifacts) / path
    return path


def read_text(path: Path, encoding: str = "utf-8") -> str:
    try:
        return path.read_text(encoding=encoding)
    except OSError as error:
        raise ActionError("environment", f"cannot read {path}: {error}") from error


def read_json(path: Path) -> Any:
    text = read_text(path)
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise ActionError(
            "environment", f"{path}:{error.lineno}:{error.colno}: invalid JSON: {error.msg}"
        ) from error
