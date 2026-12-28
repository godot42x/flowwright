"""Generic browser Actions for the optional Playwright Provider.

Actions expose stable Flow-level browser operations (locators, navigation, text and
console assertions) and return only JSON data; Playwright locator objects never enter
Action results or evidence.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from flowwright.actions import ActionContext, ActionRegistry
from flowwright.errors import ActionError, AssertionFailure
from flowwright.image import ImageError, read_png_bytes
from flowwright.redaction import Redactor

from .._common import RESULT_OBJECT, artifact_output_path, session_of

TARGET_KEYS = ("selector", "role", "label", "text", "test_id")
_TARGET_PROPERTIES = {
    "selector": {"type": "string", "minLength": 1},
    "role": {"type": "string", "minLength": 1},
    "name": {"type": "string"},
    "label": {"type": "string", "minLength": 1},
    "text": {"type": "string", "minLength": 1},
    "test_id": {"type": "string", "minLength": 1},
    "exact": {"type": "boolean"},
}
_TIMEOUT = {"type": "number", "exclusiveMinimum": 0}
_TIMEOUT_PROPERTIES = {"timeout_s": _TIMEOUT}


def _args_schema(
    properties: dict[str, Any] | None = None,
    *,
    required: tuple[str, ...] = (),
    target: bool = False,
    optional_target: bool = False,
) -> dict[str, Any]:
    props = dict(properties or {})
    if target or optional_target:
        props.update(_TARGET_PROPERTIES)
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "properties": props,
    }
    if required:
        schema["required"] = list(required)
    if target:
        schema["oneOf"] = [{"required": [key]} for key in TARGET_KEYS]
    return schema


def _target(args: dict[str, Any], *, required: bool = True) -> dict[str, Any] | None:
    present = [key for key in TARGET_KEYS if key in args]
    if not present:
        if required:
            raise ActionError(
                "infrastructure",
                "browser target requires one of " + ", ".join(TARGET_KEYS),
            )
        return None
    if len(present) != 1:
        raise ActionError(
            "infrastructure",
            "browser target must name exactly one of "
            + ", ".join(TARGET_KEYS)
            + f"; got {present!r}",
        )
    kind = present[0]
    value = args[kind]
    if not isinstance(value, str) or not value:
        raise ActionError("infrastructure", f"browser target {kind} must be a non-empty string")
    payload: dict[str, Any] = {"kind": kind, "value": value}
    if "name" in args:
        if kind != "role":
            raise ActionError("infrastructure", "target.name is only valid with target.role")
        if not isinstance(args["name"], str):
            raise ActionError("infrastructure", "target.name must be a string")
        payload["name"] = args["name"]
    if "exact" in args:
        if kind not in ("role", "label", "text") or (kind == "role" and "name" not in args):
            raise ActionError(
                "infrastructure",
                "target.exact requires role+name, label or text target",
            )
        if not isinstance(args["exact"], bool):
            raise ActionError("infrastructure", "target.exact must be a boolean")
        payload["exact"] = args["exact"]
    return payload


def _session(context: ActionContext, action: str) -> Any:
    session = session_of(context)
    if not callable(getattr(session, "console_snapshot", None)) or not callable(
        getattr(session, "goto", None)
    ):
        raise ActionError(
            "environment", f"browser.{action} needs the browser provider session"
        )
    return session


def _absolute_url(session: Any, url: str) -> str:
    if not isinstance(url, str) or not url:
        raise ActionError("infrastructure", "browser.goto url must be a non-empty string")
    if urlsplit(url).scheme:
        return url
    base_url = getattr(session, "base_url", None)
    if base_url:
        return urljoin(str(base_url), url)
    raise ActionError(
        "environment", f"browser.goto: relative URL {url!r} needs a target.base_url"
    )


def _slug(pointer: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", pointer).strip("-")
    return slug or "step"


def goto(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "goto")
    url = _absolute_url(session, str(args["url"]))
    return session.goto(
        context,
        url,
        wait_until=str(args.get("wait_until", "load")),
        timeout_s=args.get("timeout_s"),
    )


def page_info(context: ActionContext, _args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "page_info")
    return session.page_info(context)


def wait_for(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "wait_for")
    target = _target(args)
    result = session.wait_for(
        context,
        target,
        state=str(args.get("state", "visible")),
        timeout_s=args.get("timeout_s"),
    )
    return {"target": target, **result}


def click(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "click")
    target = _target(args)
    result = session.click(
        context,
        target,
        button=str(args.get("button", "left")),
        click_count=int(args.get("click_count", 1)),
        timeout_s=args.get("timeout_s"),
    )
    return {"target": target, **result}


def fill(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "fill")
    target = _target(args)
    result = session.fill(
        context,
        target,
        str(args["value"]),
        timeout_s=args.get("timeout_s"),
    )
    return {"target": target, **result}


def press(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "press")
    target = _target(args, required=False)
    result = session.press(
        context,
        str(args["key"]),
        target=target,
        timeout_s=args.get("timeout_s"),
    )
    return {"target": target, **result}


def hover(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "hover")
    target = _target(args)
    result = session.hover(context, target, timeout_s=args.get("timeout_s"))
    return {"target": target, **result}


def select_option(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "select_option")
    target = _target(args)
    result = session.select_option(
        context,
        target,
        args["value"],
        timeout_s=args.get("timeout_s"),
    )
    return {"target": target, **result}


def text(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "text")
    target = _target(args)
    result = session.text(
        context,
        target,
        trim=bool(args.get("trim", True)),
        timeout_s=args.get("timeout_s"),
    )
    return {"target": target, **result}


def attribute(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "attribute")
    target = _target(args)
    if "attribute" not in args:
        raise ActionError("infrastructure", "browser.attribute requires attribute")
    result = session.attribute(
        context,
        target,
        str(args["attribute"]),
        timeout_s=args.get("timeout_s"),
    )
    return {"target": target, **result}


def count(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "count")
    target = _target(args)
    result = session.count(context, target)
    return {"target": target, **result}


def screenshot(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "screenshot")
    raw_path = args.get("path")
    if raw_path is None:
        if context.artifacts is None:
            raise ActionError(
                "environment",
                "browser.screenshot needs an artifacts directory when path is omitted",
            )
        path = Path(context.artifacts) / f"browser-{_slug(context.pointer)}.png"
    else:
        path = artifact_output_path(context, str(raw_path))
        if not path.is_absolute() and context.artifacts is None:
            raise ActionError(
                "environment",
                "browser.screenshot relative path needs the run artifacts directory",
            )
    png = session.screenshot(
        context,
        full_page=bool(args.get("full_page", False)),
        timeout_s=args.get("timeout_s"),
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png)
    except OSError as error:
        raise ActionError("environment", f"cannot write screenshot {path}: {error}") from error
    try:
        image = read_png_bytes(png, str(path))
    except ImageError as error:
        raise ActionError("environment", f"browser.screenshot returned an unreadable PNG: {error}") from error
    result: dict[str, Any] = {
        "path": str(path),
        "width": image.width,
        "height": image.height,
        "bytes": len(png),
    }
    artifact = _record_screenshot_artifact(context, path, args)
    if artifact is not None:
        result["artifact"] = artifact
    return result


def _record_screenshot_artifact(
    context: ActionContext, path: Path, args: Mapping[str, Any]
) -> dict[str, Any] | None:
    if context.artifacts is None:
        return None
    root = Path(context.artifacts).resolve()
    try:
        path.resolve().relative_to(root)
    except (OSError, ValueError):
        return None
    raw_name = args.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else path.stem
    raw_label = args.get("label")
    label = raw_label.strip() if isinstance(raw_label, str) and raw_label.strip() else name
    raw_role = args.get("role")
    role = raw_role.strip() if isinstance(raw_role, str) and raw_role.strip() else "screenshot"
    return context.record_artifact(
        name, path, media_type="image/png", role=role, label=label
    )


def console(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "console")
    snapshot = session.console_snapshot()
    entries = list(snapshot["entries"])
    level = args.get("level")
    if level is not None:
        entries = [entry for entry in entries if entry.get("type") == level]
    limit = int(args.get("limit", 100))
    selected = entries[-limit:]
    return {
        "entries": selected,
        "total": len(entries),
        "allTotal": snapshot["total"],
        "consoleErrors": snapshot["console_errors"],
        "pageErrors": snapshot["page_error_total"],
    }


def assert_clean(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "assert_clean")
    snapshot = session.console_snapshot()
    console_errors = int(snapshot["console_errors"])
    page_errors = int(snapshot["page_error_total"])
    console_path: Path | None = None
    if context.artifacts is not None:
        console_path = Path(context.artifacts) / "browser-console.log"
        lines = [
            f"{entry.get('type', 'log')}\t{entry.get('text', '')}"
            for entry in snapshot["entries"]
        ]
        text_value = (context.redactor or Redactor()).redact_text("\n".join(lines))
        try:
            console_path.parent.mkdir(parents=True, exist_ok=True)
            console_path.write_text(
                text_value + ("\n" if text_value else ""), encoding="utf-8"
            )
        except OSError:
            console_path = None
    max_console = int(args.get("max_console_errors", 0))
    max_page = int(args.get("max_page_errors", 0))
    if console_errors > max_console or page_errors > max_page:
        details: list[str] = []
        if page_errors > max_page:
            details.append(
                f"page errors {page_errors} (budget {max_page}): "
                + "; ".join(snapshot["page_errors"][-3:])
            )
        if console_errors > max_console:
            errors = [
                entry.get("text", "")
                for entry in snapshot["entries"]
                if entry.get("type") == "error"
            ]
            details.append(
                f"console errors {console_errors} (budget {max_console}): "
                + "; ".join(errors[-3:])
            )
        raise AssertionFailure("browser.assert_clean failed: " + " | ".join(details))
    return {
        "consoleErrors": console_errors,
        "pageErrors": page_errors,
        "entries": len(snapshot["entries"]),
        "console": str(console_path) if console_path is not None else None,
    }


def register(registry: ActionRegistry) -> None:
    target_timeout = {"timeout_s": _TIMEOUT}
    registry.register(
        "browser.goto",
        goto,
        description='Navigate the current browser page to a URL.',
        args_schema=_args_schema(
            {
                "url": {"type": "string", "minLength": 1},
                "wait_until": {"enum": ["load", "domcontentloaded", "networkidle", "commit"]},
                **_TIMEOUT_PROPERTIES,
            },
            required=("url",),
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("browser",),
    )
    registry.register(
        "browser.page_info",
        page_info,
        description='Return the page URL, title and readiness state.',
        args_schema=_args_schema(),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("browser",),
    )
    registry.register(
        "browser.wait_for",
        wait_for,
        description='Wait until an element matching a selector reaches the requested state.',
        args_schema=_args_schema(
            {
                "state": {"enum": ["attached", "detached", "visible", "hidden"]},
                **target_timeout,
            },
            target=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("browser",),
    )
    registry.register(
        "browser.click",
        click,
        description='Click an element matching a selector.',
        args_schema=_args_schema(
            {
                "button": {"enum": ["left", "right", "middle"]},
                "click_count": {"type": "integer", "minimum": 1, "maximum": 10},
                **target_timeout,
            },
            target=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("browser",),
    )
    registry.register(
        "browser.fill",
        fill,
        description='Fill an input or textarea matched by a selector.',
        args_schema=_args_schema(
            {"value": {"type": "string"}, **target_timeout},
            required=("value",),
            target=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("browser",),
    )
    registry.register(
        "browser.press",
        press,
        description='Press a keyboard key or shortcut on an element or the page.',
        args_schema=_args_schema(
            {"key": {"type": "string", "minLength": 1}, **target_timeout},
            required=("key",),
            optional_target=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("browser",),
    )
    registry.register(
        "browser.hover",
        hover,
        description='Move the pointer over an element matched by a selector.',
        args_schema=_args_schema(target_timeout, target=True),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("browser",),
    )
    registry.register(
        "browser.select_option",
        select_option,
        description='Select one or more options in a native select element.',
        args_schema=_args_schema(
            {
                "value": {
                    "oneOf": [
                        {"type": "string"},
                        {
                            "type": "array",
                            "minItems": 1,
                            "items": {"type": "string"},
                        },
                    ]
                },
                **target_timeout,
            },
            required=("value",),
            target=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("browser",),
    )
    registry.register(
        "browser.text",
        text,
        description='Read the visible text content of an element.',
        args_schema=_args_schema(
            {"trim": {"type": "boolean"}, **target_timeout},
            target=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("browser",),
    )
    registry.register(
        "browser.attribute",
        attribute,
        description='Read an attribute value from an element.',
        args_schema=_args_schema(
            {"attribute": {"type": "string", "minLength": 1}, **target_timeout},
            required=("attribute",),
            target=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("browser",),
    )
    registry.register(
        "browser.count",
        count,
        description='Count elements matching a selector.',
        args_schema=_args_schema(target=True),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("browser",),
    )
    registry.register(
        "browser.screenshot",
        screenshot,
        description='Capture a PNG screenshot of the page and record it as a step artifact.',
        args_schema=_args_schema(
            {
                "path": {"type": "string", "minLength": 1},
                "full_page": {"type": "boolean"},
                "name": {"type": "string", "minLength": 1},
                "label": {"type": "string"},
                "role": {"type": "string", "minLength": 1},
                **_TIMEOUT_PROPERTIES,
            }
        ),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("browser",),
    )
    registry.register(
        "browser.console",
        console,
        description='Read captured browser console entries and error counts.',
        args_schema=_args_schema(
            {
                "level": {"enum": ["error", "warning", "info", "log", "debug"]},
                "limit": {"type": "integer", "minimum": 1},
            }
        ),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("browser",),
    )
    registry.register(
        "browser.assert_clean",
        assert_clean,
        description='Assert the page has no console or page errors.',
        args_schema=_args_schema(
            {
                "max_console_errors": {"type": "integer", "minimum": 0},
                "max_page_errors": {"type": "integer", "minimum": 0},
            }
        ),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("browser",),
    )


REGISTRY_VERSION = "flowwright-extensions-browser-1"


def create_registry(options: Any = None) -> ActionRegistry:
    registry = ActionRegistry(REGISTRY_VERSION)
    register(registry)
    return registry
