"""Shared console server types, constants and read helpers."""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
from typing import Any

from collections.abc import Mapping

ASSETS = Path(__file__).resolve().parents[1] / "console_assets"
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
_MAX_BODY_BYTES = 64 * 1024
_MAX_RECENT_EXECUTIONS = 20
_CONTENT_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".jsonl": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".png": "image/png",
    ".bmp": "image/bmp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


class ConsoleError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclasses.dataclass(frozen=True)
class Response:
    status: int
    content_type: str
    body: bytes


def _json_response(document: Any, status: int = 200) -> Response:
    payload = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    return Response(status, "application/json; charset=utf-8", payload.encode("utf-8"))


def _error_response(error: ConsoleError) -> Response:
    return _json_response({"error": str(error)}, error.status)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _read_trace(path: Path) -> list[Any]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events: list[Any] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            events.append({"kind": "unparsed", "detail": {"line": line[:500]}})
    return events


def _execution_environment() -> dict[str, str]:
    environment = dict(os.environ)
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = str(PACKAGE_ROOT) + (
        os.pathsep + existing if existing else ""
    )
    return environment


def _tail(text: str, limit: int = 2000) -> str:
    stripped = text.strip()
    return stripped[-limit:] if len(stripped) > limit else stripped


def _display_relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.as_posix()


def _text_value(value: Any) -> Any:
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        return {
            str(key): item
            for key, item in value.items()
            if isinstance(item, str)
        }
    return None
