"""Generic cua-driver desktop Actions.

Each Action maps to one cua-driver tool and returns its JSON result. Per-Action
`pid`/`window_id` overrides let one Flow drive multiple processes and windows;
`cua.state` caches the returned snapshot id so element-indexed Actions can chain
without rebinding it, while `element_token` remains available for explicit use.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

from flowwright.actions import ActionContext, ActionRegistry
from flowwright.errors import ActionError, AssertionFailure
from flowwright.image import ImageError, read_png_bytes

from .._common import RESULT_OBJECT, artifact_output_path, session_of

_NONEMPTY = {"type": "string", "minLength": 1}
_STRING = {"type": "string"}
_TIMEOUT = {"type": "number", "exclusiveMinimum": 0}
_PID = {"type": "integer", "minimum": 1}
_WINDOW_ID = {"type": "integer", "minimum": 0}
_INDEX = {"type": "integer", "minimum": 0}
_NUMBER = {"type": "number"}
_STRING_LIST = {"type": "array", "items": _NONEMPTY}
_MODIFIERS = {"type": "array", "items": _NONEMPTY}
_DELIVERY = {"enum": ["background", "foreground"]}
_SCOPE = {"enum": ["window", "desktop"]}
_ELEMENT_PROPERTIES = {
    "element_index": _INDEX,
    "element_token": _NONEMPTY,
    "snapshot_id": _NONEMPTY,
    "x": _NUMBER,
    "y": _NUMBER,
}


def _schema(
    properties: dict[str, Any] | None = None,
    *,
    required: tuple[str, ...] = (),
    pid: bool = False,
    window: bool = False,
    timeout: bool = True,
    one_of: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    props = dict(properties or {})
    if pid:
        props["pid"] = _PID
    if window:
        props["window_id"] = _WINDOW_ID
    if timeout:
        props["timeout_s"] = _TIMEOUT
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "properties": props,
    }
    if required:
        schema["required"] = list(required)
    if one_of:
        schema["oneOf"] = one_of
    return schema


def _session(context: ActionContext, action: str) -> Any:
    session = session_of(context)
    if not getattr(session, "cua_session", False) or not callable(
        getattr(session, "call", None)
    ):
        raise ActionError("environment", f"cua.{action} needs the cua provider session")
    return session


def _scope(
    session: Any,
    args: Mapping[str, Any],
    action: str,
    *,
    require_pid: bool = True,
    require_window: bool = False,
    allow_desktop: bool = False,
) -> dict[str, Any]:
    defaults = session.default_target
    scope_mode = args.get("scope")
    if scope_mode == "desktop":
        if not allow_desktop:
            raise ActionError(
                "infrastructure", f"cua.{action}: desktop scope is not supported"
            )
        if "pid" in args or "window_id" in args:
            raise ActionError(
                "infrastructure",
                f"cua.{action}: desktop scope cannot include pid or window_id",
            )
        return {"desktop": True, "pid": None, "window_id": None}
    if scope_mode not in (None, "window"):
        raise ActionError(
            "infrastructure", f"cua.{action}: unknown scope {scope_mode!r}"
        )
    pid = args.get("pid") if "pid" in args else defaults.get("pid")
    if pid is None:
        if require_pid:
            raise ActionError(
                "infrastructure",
                f"cua.{action} requires pid (pass pid or set run.target.pid)",
            )
    elif isinstance(pid, bool) or not isinstance(pid, int) or pid < 1:
        raise ActionError(
            "infrastructure", f"cua.{action}: pid must be a positive integer"
        )
    pid_changed = "pid" in args and args.get("pid") != defaults.get("pid")
    if "window_id" in args:
        window_id = args["window_id"]
    elif pid_changed:
        window_id = None
    else:
        window_id = defaults.get("window_id")
    if window_id is not None and (
        isinstance(window_id, bool)
        or not isinstance(window_id, int)
        or window_id < 0
    ):
        raise ActionError(
            "infrastructure",
            f"cua.{action}: window_id must be a non-negative integer",
        )
    if require_window and window_id is None:
        raise ActionError(
            "infrastructure",
            f"cua.{action} requires window_id (pass window_id or set run.target.window_id)",
        )
    return {"desktop": False, "pid": pid, "window_id": window_id}


def _add_scope(
    tool_args: dict[str, Any], scope: Mapping[str, Any], *, scope_field: bool = False
) -> None:
    if scope["desktop"]:
        if scope_field:
            tool_args["scope"] = "desktop"
        return
    if scope.get("pid") is not None:
        tool_args["pid"] = scope["pid"]
    if scope.get("window_id") is not None:
        tool_args["window_id"] = scope["window_id"]


def _element_fields(
    session: Any,
    args: Mapping[str, Any],
    scope: Mapping[str, Any],
    action: str,
    *,
    allow_pixel: bool = True,
    require_target: bool = False,
) -> dict[str, Any]:
    has_index = "element_index" in args
    has_token = "element_token" in args
    has_x = "x" in args
    has_y = "y" in args
    if has_x != has_y:
        raise ActionError(
            "infrastructure", f"cua.{action}: x and y must be provided together"
        )
    if has_index and has_token:
        raise ActionError(
            "infrastructure",
            f"cua.{action}: use either element_index or element_token, not both",
        )
    if (has_index or has_token) and (has_x or has_y):
        raise ActionError(
            "infrastructure",
            f"cua.{action}: use element targeting or x/y, not both",
        )
    result: dict[str, Any] = {}
    if has_index or has_token:
        if scope["desktop"]:
            raise ActionError(
                "infrastructure",
                f"cua.{action}: element targeting cannot use desktop scope",
            )
    if has_index:
        index = args["element_index"]
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise ActionError(
                "infrastructure",
                f"cua.{action}: element_index must be a non-negative integer",
            )
        window_id = scope.get("window_id")
        if window_id is None:
            raise ActionError(
                "infrastructure",
                f"cua.{action}: element_index requires window_id",
            )
        snapshot_id = args.get("snapshot_id")
        if snapshot_id is None:
            snapshot_id = session.snapshot_for(scope["pid"], window_id)
            if snapshot_id is None:
                raise ActionError(
                    "infrastructure",
                    f"cua.{action}: element_index requires snapshot_id, element_token, "
                    "or a prior cua.state for pid/window",
                )
        result["element_index"] = int(index)
        result["snapshot_id"] = str(snapshot_id)
        result["window_id"] = window_id
    elif has_token:
        token = args["element_token"]
        if not isinstance(token, str) or not token:
            raise ActionError(
                "infrastructure", f"cua.{action}: element_token must be non-empty"
            )
        result["element_token"] = token
        if "snapshot_id" in args:
            result["snapshot_id"] = str(args["snapshot_id"])
        if scope.get("window_id") is not None:
            result["window_id"] = scope["window_id"]
    elif "snapshot_id" in args:
        raise ActionError(
            "infrastructure", f"cua.{action}: snapshot_id requires element_index"
        )
    if has_x and has_y:
        if not allow_pixel:
            raise ActionError(
                "infrastructure", f"cua.{action}: x/y are not supported"
            )
        x, y = args["x"], args["y"]
        for key, value in (("x", x), ("y", y)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ActionError(
                    "infrastructure", f"cua.{action}: {key} must be a number"
                )
        result["x"] = x
        result["y"] = y
    if require_target and not (
        has_index or has_token or (has_x and has_y)
    ):
        raise ActionError(
            "infrastructure",
            f"cua.{action} requires element_index/element_token or x/y",
        )
    return result


def _slug(pointer: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", pointer).strip("-")
    return slug or "step"


def _prepare_screenshot_path(path: Path, action: str) -> Path:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise ActionError(
            "environment", f"cua.{action}: cannot prepare screenshot path {path}: {error}"
        ) from error
    return path


def _screenshot_plan(
    context: ActionContext, args: Mapping[str, Any], action: str
) -> tuple[bool, Path | None]:
    requested = args.get("screenshot")
    if requested is not None and not isinstance(requested, bool):
        raise ActionError(
            "infrastructure", f"cua.{action}: screenshot must be a boolean"
        )
    raw_path = args.get("path")
    if raw_path is not None and not requested:
        raise ActionError(
            "infrastructure", f"cua.{action}: path requires screenshot: true"
        )
    if not requested:
        return False, None
    if raw_path is not None:
        if not isinstance(raw_path, str) or not raw_path:
            raise ActionError(
                "infrastructure", f"cua.{action}: path must be a non-empty string"
            )
        path = artifact_output_path(context, raw_path)
        if not path.is_absolute() and context.artifacts is None:
            raise ActionError(
                "environment",
                f"cua.{action} relative path needs the run artifacts directory",
            )
    else:
        if context.artifacts is None:
            raise ActionError(
                "environment",
                f"cua.{action} screenshot needs an artifacts directory when path is omitted",
            )
        path = Path(context.artifacts) / f"cua-{_slug(context.pointer)}.png"
    return True, _prepare_screenshot_path(path, action)


def _desktop_screenshot_path(
    context: ActionContext, args: Mapping[str, Any], action: str
) -> Path:
    raw_path = args.get("path")
    if raw_path is not None:
        if not isinstance(raw_path, str) or not raw_path:
            raise ActionError(
                "infrastructure", f"cua.{action}: path must be a non-empty string"
            )
        path = artifact_output_path(context, raw_path)
        if not path.is_absolute() and context.artifacts is None:
            raise ActionError(
                "environment",
                f"cua.{action} relative path needs the run artifacts directory",
            )
        return _prepare_screenshot_path(path, action)
    if context.artifacts is None:
        raise ActionError(
            "environment",
            f"cua.{action} needs an artifacts directory when path is omitted",
        )
    return _prepare_screenshot_path(
        Path(context.artifacts) / f"cua-{_slug(context.pointer)}.png", action
    )


def _record_screenshot_artifact(
    context: ActionContext | None, path: Path, action: str
) -> dict[str, Any] | None:
    if context is None or context.artifacts is None:
        return None
    root = Path(context.artifacts).resolve()
    try:
        path.resolve().relative_to(root)
    except (OSError, ValueError):
        return None
    name = path.stem or f"cua-{action}"
    return context.record_artifact(
        name, path, media_type="image/png", role="screenshot", label=name
    )


def _finish_screenshot(
    result: dict[str, Any],
    *,
    path: Path | None,
    action: str,
    context: ActionContext | None = None,
) -> dict[str, Any]:
    if path is None:
        return result
    if not path.is_file():
        reason = result.get("degraded_reason") or result.get("screenshot_unavailable_reason")
        suffix = f" ({reason})" if reason else ""
        raise ActionError(
            "environment", f"cua.{action} did not write screenshot {path}{suffix}"
        )
    try:
        data = path.read_bytes()
    except OSError as error:
        raise ActionError(
            "environment", f"cua.{action}: cannot read screenshot {path}: {error}"
        ) from error
    try:
        image = read_png_bytes(data, str(path))
    except ImageError as error:
        raise ActionError(
            "environment", f"cua.{action} wrote an unreadable PNG: {error}"
        ) from error
    updated = dict(result)
    updated.pop("screenshot_png_b64", None)
    screenshot: dict[str, Any] = {
        "path": str(path),
        "width": image.width,
        "height": image.height,
        "mime_type": "image/png",
    }
    for source, target in (
        ("screenshot_width", "width"),
        ("screenshot_height", "height"),
        ("screenshot_scale", "scale"),
        ("screenshot_mime_type", "mime_type"),
        ("screenshot_frame_valid", "frame_valid"),
    ):
        if source in result and result[source] is not None:
            screenshot[target] = result[source]
    updated["screenshot"] = screenshot
    artifact = _record_screenshot_artifact(context, path, action)
    if artifact is not None:
        updated["artifact"] = artifact
    return updated


def _run(
    session: Any,
    context: ActionContext,
    action: str,
    tool: str,
    tool_args: Mapping[str, Any],
    args: Mapping[str, Any],
    *,
    grace_s: float = 0.0,
    screenshot_out_file: Path | None = None,
) -> dict[str, Any]:
    return session.call(
        context,
        action,
        tool,
        tool_args,
        timeout_s=args.get("timeout_s"),
        grace_s=grace_s,
        screenshot_out_file=screenshot_out_file,
    )


def health_report(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "health_report")
    tool_args: dict[str, Any] = {}
    for key in ("include", "skip"):
        if key in args:
            tool_args[key] = list(args[key])
    return _run(session, context, "health_report", "health_report", tool_args, args)


def check_permissions(
    context: ActionContext, args: dict[str, Any]
) -> dict[str, Any]:
    session = _session(context, "check_permissions")
    tool_args: dict[str, Any] = {}
    for key in ("prompt", "probe_direct_capture"):
        if key in args:
            tool_args[key] = bool(args[key])
    return _run(
        session, context, "check_permissions", "check_permissions", tool_args, args
    )


def list_apps(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "list_apps")
    return _run(session, context, "list_apps", "list_apps", {}, args)


def list_windows(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "list_windows")
    tool_args: dict[str, Any] = {}
    pid = args.get("pid") if "pid" in args else session.default_target.get("pid")
    if pid is not None:
        if isinstance(pid, bool) or not isinstance(pid, int) or pid < 1:
            raise ActionError(
                "infrastructure", "cua.list_windows: pid must be a positive integer"
            )
        tool_args["pid"] = pid
    if "on_screen_only" in args:
        tool_args["on_screen_only"] = bool(args["on_screen_only"])
    return _run(session, context, "list_windows", "list_windows", tool_args, args)


def accessibility_tree(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "accessibility_tree")
    return _run(
        session, context, "accessibility_tree", "get_accessibility_tree", {}, args
    )


def screen_size(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "screen_size")
    return _run(session, context, "screen_size", "get_screen_size", {}, args)


def desktop_state(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "desktop_state")
    path = _desktop_screenshot_path(context, args, "desktop_state")
    result = _run(
        session,
        context,
        "desktop_state",
        "get_desktop_state",
        {},
        args,
        screenshot_out_file=path,
    )
    return _finish_screenshot(result, path=path, action="desktop_state", context=context)


def launch_app(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "launch_app")
    if "bundle_id" not in args and "name" not in args:
        raise ActionError(
            "infrastructure", "cua.launch_app requires bundle_id or name"
        )
    tool_args: dict[str, Any] = {}
    for key in (
        "bundle_id",
        "name",
        "urls",
        "additional_arguments",
        "creates_new_application_instance",
        "webkit_inspector_port",
    ):
        if key in args:
            tool_args[key] = args[key]
    return _run(session, context, "launch_app", "launch_app", tool_args, args)


def kill_app(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "kill_app")
    scope = _scope(session, args, "kill_app", require_pid=True)
    session.note_target(scope)
    return _run(
        session, context, "kill_app", "kill_app", {"pid": scope["pid"]}, args
    )


def bring_to_front(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "bring_to_front")
    scope = _scope(session, args, "bring_to_front", require_pid=True)
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope)
    return _run(
        session, context, "bring_to_front", "bring_to_front", tool_args, args
    )


def set_window_frame(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "set_window_frame")
    scope = _scope(
        session, args, "set_window_frame", require_pid=True, require_window=True
    )
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope)
    for key in ("x", "y", "width", "height"):
        value = args[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ActionError(
                "infrastructure", f"cua.set_window_frame: {key} must be a number"
            )
        tool_args[key] = value
    return _run(
        session, context, "set_window_frame", "set_window_frame", tool_args, args
    )


def state(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "state")
    scope = _scope(session, args, "state", require_pid=True, require_window=True)
    session.note_target(scope)
    requested, path = _screenshot_plan(context, args, "state")
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope)
    for key in ("query", "max_elements", "max_depth"):
        if key in args:
            tool_args[key] = args[key]
    tool_args["include_screenshot"] = requested
    try:
        result = _run(
            session,
            context,
            "state",
            "get_window_state",
            tool_args,
            args,
            screenshot_out_file=path if requested else None,
        )
    except ActionError:
        session.forget_snapshot(scope["pid"], scope["window_id"])
        raise
    snapshot_id = result.get("snapshot_id")
    if isinstance(snapshot_id, str) and snapshot_id:
        session.remember_snapshot(scope["pid"], scope["window_id"], snapshot_id)
    else:
        session.forget_snapshot(scope["pid"], scope["window_id"])
    return _finish_screenshot(result, path=path if requested else None, action="state", context=context)


def wait(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "wait")
    scope = _scope(session, args, "wait", require_pid=True, require_window=True)
    session.note_target(scope)
    requested, path = _screenshot_plan(context, args, "wait")
    expect = args.get("expect")
    if not isinstance(expect, list) or not 1 <= len(expect) <= 8:
        raise ActionError(
            "infrastructure", "cua.wait: expect must contain 1 to 8 predicates"
        )
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope)
    tool_args["expect"] = list(expect)
    for key in ("timeout_ms", "stable_samples"):
        if key in args:
            tool_args[key] = args[key]
    if requested:
        tool_args["include_screenshot"] = True
    result = _run(
        session,
        context,
        "wait",
        "verify_state",
        tool_args,
        args,
        grace_s=1.0,
        screenshot_out_file=path if requested else None,
    )
    status = result.get("status")
    if status != "satisfied":
        predicates = result.get("predicates")
        details: list[str] = []
        if isinstance(predicates, list):
            for item in predicates:
                if isinstance(item, Mapping):
                    details.append(
                        f"#{item.get('index')}={item.get('status')}"
                        + (
                            f" ({item.get('unknown_reason')})"
                            if item.get("unknown_reason")
                            else ""
                        )
                    )
        suffix = ": " + ", ".join(details) if details else ""
        raise AssertionFailure(
            f"cua.wait did not satisfy verify_state predicates: status={status}{suffix}"
        )
    return _finish_screenshot(result, path=path if requested else None, action="wait", context=context)


def click(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "click")
    scope = _scope(
        session, args, "click", require_pid=True, allow_desktop=True
    )
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope, scope_field=True)
    tool_args.update(
        _element_fields(
            session, args, scope, "click", allow_pixel=True, require_target=True
        )
    )
    for key in ("button", "count", "modifier", "action", "delivery_mode", "from_zoom"):
        if key in args:
            tool_args[key] = args[key]
    return _run(session, context, "click", "click", tool_args, args)


def double_click(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "double_click")
    scope = _scope(session, args, "double_click", require_pid=True)
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope)
    tool_args.update(
        _element_fields(
            session, args, scope, "double_click", allow_pixel=True, require_target=True
        )
    )
    if "delivery_mode" in args:
        tool_args["delivery_mode"] = args["delivery_mode"]
    return _run(session, context, "double_click", "double_click", tool_args, args)


def right_click(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "right_click")
    scope = _scope(session, args, "right_click", require_pid=True)
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope)
    tool_args.update(
        _element_fields(
            session, args, scope, "right_click", allow_pixel=True, require_target=True
        )
    )
    for key in ("modifier", "delivery_mode"):
        if key in args:
            tool_args[key] = args[key]
    return _run(session, context, "right_click", "right_click", tool_args, args)


def drag(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "drag")
    scope = _scope(session, args, "drag", require_pid=True, allow_desktop=True)
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope, scope_field=True)
    for key in ("from_x", "from_y", "to_x", "to_y"):
        value = args[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ActionError(
                "infrastructure", f"cua.drag: {key} must be a number"
            )
        tool_args[key] = value
    for key in ("button", "duration_ms", "steps", "modifier", "delivery_mode", "from_zoom"):
        if key in args:
            tool_args[key] = args[key]
    return _run(session, context, "drag", "drag", tool_args, args)


def type_text(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "type_text")
    scope = _scope(session, args, "type_text", require_pid=True, allow_desktop=True)
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope, scope_field=True)
    tool_args["text"] = str(args["text"])
    if scope["desktop"]:
        if any(key in args for key in _ELEMENT_PROPERTIES):
            raise ActionError(
                "infrastructure",
                "cua.type_text: desktop scope cannot include element or coordinate targeting",
            )
    else:
        tool_args.update(
            _element_fields(
                session, args, scope, "type_text", allow_pixel=True, require_target=False
            )
        )
    for key in ("delay_ms", "delivery_mode"):
        if key in args:
            tool_args[key] = args[key]
    return _run(session, context, "type_text", "type_text", tool_args, args)


def press_key(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "press_key")
    scope = _scope(session, args, "press_key", require_pid=True, allow_desktop=True)
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope, scope_field=True)
    tool_args["key"] = str(args["key"])
    if scope["desktop"]:
        if any(key in args for key in _ELEMENT_PROPERTIES):
            raise ActionError(
                "infrastructure",
                "cua.press_key: desktop scope cannot include element or coordinate targeting",
            )
    else:
        tool_args.update(
            _element_fields(
                session, args, scope, "press_key", allow_pixel=True, require_target=False
            )
        )
    for key in ("modifiers", "delivery_mode"):
        if key in args:
            tool_args[key] = args[key]
    return _run(session, context, "press_key", "press_key", tool_args, args)


def hotkey(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "hotkey")
    scope = _scope(session, args, "hotkey", require_pid=True, allow_desktop=True)
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope, scope_field=True)
    tool_args["keys"] = list(args["keys"])
    if scope["desktop"]:
        if any(key in args for key in _ELEMENT_PROPERTIES):
            raise ActionError(
                "infrastructure",
                "cua.hotkey: desktop scope cannot include element or coordinate targeting",
            )
    else:
        tool_args.update(
            _element_fields(
                session, args, scope, "hotkey", allow_pixel=True, require_target=False
            )
        )
    if "delivery_mode" in args:
        tool_args["delivery_mode"] = args["delivery_mode"]
    return _run(session, context, "hotkey", "hotkey", tool_args, args)


def set_value(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "set_value")
    scope = _scope(session, args, "set_value", require_pid=True)
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope)
    tool_args["value"] = str(args["value"])
    tool_args.update(
        _element_fields(
            session, args, scope, "set_value", allow_pixel=False, require_target=True
        )
    )
    return _run(session, context, "set_value", "set_value", tool_args, args)


def scroll(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "scroll")
    scope = _scope(session, args, "scroll", require_pid=True, allow_desktop=True)
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope, scope_field=True)
    tool_args["direction"] = str(args["direction"])
    if scope["desktop"]:
        if any(key in args for key in ("element_index", "element_token", "snapshot_id")):
            raise ActionError(
                "infrastructure",
                "cua.scroll: desktop scope requires x/y coordinates, not element targeting",
            )
        if "x" not in args or "y" not in args:
            raise ActionError(
                "infrastructure", "cua.scroll: desktop scope requires x and y"
            )
    tool_args.update(
        _element_fields(
            session,
            args,
            scope,
            "scroll",
            allow_pixel=True,
            require_target=scope["desktop"],
        )
    )
    for key in ("by", "amount", "delivery_mode"):
        if key in args:
            tool_args[key] = args[key]
    return _run(session, context, "scroll", "scroll", tool_args, args)


def invoke_menu(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "invoke_menu")
    scope = _scope(
        session, args, "invoke_menu", require_pid=True, require_window=True
    )
    session.note_target(scope)
    tool_args: dict[str, Any] = {}
    _add_scope(tool_args, scope)
    tool_args["path"] = list(args["path"])
    return _run(session, context, "invoke_menu", "invoke_menu", tool_args, args)


def clipboard_read(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "clipboard_read")
    tool_args: dict[str, Any] = {}
    if "include_text" in args:
        tool_args["include_text"] = bool(args["include_text"])
    return _run(session, context, "clipboard_read", "clipboard_read", tool_args, args)


def clipboard_write(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "clipboard_write")
    present = [key for key in ("text", "image_path", "file_path") if key in args]
    if len(present) != 1:
        raise ActionError(
            "infrastructure",
            "cua.clipboard_write requires exactly one of text, image_path or file_path",
        )
    tool_args = {present[0]: args[present[0]]}
    return _run(session, context, "clipboard_write", "clipboard_write", tool_args, args)


def move_cursor(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    session = _session(context, "move_cursor")
    tool_args: dict[str, Any] = {"x": args["x"], "y": args["y"]}
    if "scope" in args:
        tool_args["scope"] = args["scope"]
    if "cursor_id" in args:
        tool_args["cursor_id"] = str(args["cursor_id"])
    return _run(session, context, "move_cursor", "move_cursor", tool_args, args)


def register(registry: ActionRegistry) -> None:
    registry.register(
        "cua.health_report",
        health_report,
        description='Return the cua-driver daemon health and capability report.',
        args_schema=_schema(
            {"include": _STRING_LIST, "skip": _STRING_LIST}
        ),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("cua",),
    )
    registry.register(
        "cua.check_permissions",
        check_permissions,
        description='Check desktop accessibility and screen permissions for the cua-driver.',
        args_schema=_schema(
            {
                "prompt": {"type": "boolean"},
                "probe_direct_capture": {"type": "boolean"},
            }
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.list_apps",
        list_apps,
        description='List applications known to cua-driver.',
        args_schema=_schema(),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("cua",),
    )
    registry.register(
        "cua.list_windows",
        list_windows,
        description='List top-level windows visible to cua-driver.',
        args_schema=_schema(
            {"pid": _PID, "on_screen_only": {"type": "boolean"}}
        ),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("cua",),
    )
    registry.register(
        "cua.accessibility_tree",
        accessibility_tree,
        description='Read the desktop accessibility tree.',
        args_schema=_schema(),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("cua",),
    )
    registry.register(
        "cua.screen_size",
        screen_size,
        description='Return the current desktop screen size.',
        args_schema=_schema(),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("cua",),
    )
    registry.register(
        "cua.desktop_state",
        desktop_state,
        description='Capture the desktop state with a screenshot artifact.',
        args_schema=_schema({"path": _NONEMPTY}),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("cua",),
    )
    registry.register(
        "cua.launch_app",
        launch_app,
        description='Launch an application through cua-driver.',
        args_schema=_schema(
            {
                "bundle_id": _NONEMPTY,
                "name": _NONEMPTY,
                "urls": _STRING_LIST,
                "additional_arguments": _STRING_LIST,
                "creates_new_application_instance": {"type": "boolean"},
                "webkit_inspector_port": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 65535,
                },
            }
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.kill_app",
        kill_app,
        description='Terminate an application process (guarded).',
        args_schema=_schema(pid=True),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        danger="destructive",
        providers=("cua",),
    )
    registry.register(
        "cua.bring_to_front",
        bring_to_front,
        description='Bring a window or application to the foreground.',
        args_schema=_schema(pid=True, window=True),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.set_window_frame",
        set_window_frame,
        description='Move or resize a window to the requested frame.',
        args_schema=_schema(
            {
                "x": _NUMBER,
                "y": _NUMBER,
                "width": {"type": "number", "minimum": 1},
                "height": {"type": "number", "minimum": 1},
            },
            required=("x", "y", "width", "height"),
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.state",
        state,
        description="Read a window's accessibility snapshot and optional screenshot.",
        args_schema=_schema(
            {
                "query": _NONEMPTY,
                "max_elements": {"type": "integer", "minimum": 1},
                "max_depth": {"type": "integer", "minimum": 0},
                "screenshot": {"type": "boolean"},
                "path": _NONEMPTY,
            },
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("cua",),
    )
    registry.register(
        "cua.wait",
        wait,
        description='Wait until verify_state predicates are satisfied on a window.',
        args_schema=_schema(
            {
                "expect": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 8,
                    "items": {"type": "object"},
                },
                "timeout_ms": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 10000,
                },
                "stable_samples": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5,
                },
                "screenshot": {"type": "boolean"},
                "path": _NONEMPTY,
            },
            required=("expect",),
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("cua",),
    )
    registry.register(
        "cua.click",
        click,
        description='Click an element or pixel position in a window or desktop.',
        args_schema=_schema(
            {
                **_ELEMENT_PROPERTIES,
                "button": {"enum": ["left", "right", "middle"]},
                "count": {"type": "integer", "minimum": 1},
                "modifier": _MODIFIERS,
                "action": _NONEMPTY,
                "delivery_mode": _DELIVERY,
                "from_zoom": {"type": "boolean"},
                "scope": _SCOPE,
            },
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.double_click",
        double_click,
        description='Double-click an element or pixel position.',
        args_schema=_schema(
            {
                **_ELEMENT_PROPERTIES,
                "delivery_mode": _DELIVERY,
            },
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.right_click",
        right_click,
        description='Right-click an element or pixel position.',
        args_schema=_schema(
            {
                **_ELEMENT_PROPERTIES,
                "modifier": _MODIFIERS,
                "delivery_mode": _DELIVERY,
            },
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.drag",
        drag,
        description='Drag from one point to another in a window or desktop.',
        args_schema=_schema(
            {
                "from_x": _NUMBER,
                "from_y": _NUMBER,
                "to_x": _NUMBER,
                "to_y": _NUMBER,
                "button": {"enum": ["left", "right", "middle"]},
                "duration_ms": {"type": "integer", "minimum": 0, "maximum": 10000},
                "steps": {"type": "integer", "minimum": 1, "maximum": 200},
                "modifier": _MODIFIERS,
                "delivery_mode": _DELIVERY,
                "from_zoom": {"type": "boolean"},
                "scope": _SCOPE,
            },
            required=("from_x", "from_y", "to_x", "to_y"),
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.type_text",
        type_text,
        description='Type text into the focused element or window.',
        args_schema=_schema(
            {
                "text": _STRING,
                **_ELEMENT_PROPERTIES,
                "delay_ms": {"type": "integer", "minimum": 0, "maximum": 200},
                "delivery_mode": _DELIVERY,
                "scope": _SCOPE,
            },
            required=("text",),
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.press_key",
        press_key,
        description='Press a single key with optional modifiers.',
        args_schema=_schema(
            {
                "key": _NONEMPTY,
                "modifiers": _MODIFIERS,
                **_ELEMENT_PROPERTIES,
                "delivery_mode": _DELIVERY,
                "scope": _SCOPE,
            },
            required=("key",),
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.hotkey",
        hotkey,
        description='Press a key combination (for example ctrl+c).',
        args_schema=_schema(
            {
                "keys": {
                    "type": "array",
                    "minItems": 2,
                    "items": _NONEMPTY,
                },
                **_ELEMENT_PROPERTIES,
                "delivery_mode": _DELIVERY,
                "scope": _SCOPE,
            },
            required=("keys",),
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.set_value",
        set_value,
        description='Set the value of an accessibility element directly.',
        args_schema=_schema(
            {
                "value": _STRING,
                "element_index": _INDEX,
                "element_token": _NONEMPTY,
                "snapshot_id": _NONEMPTY,
            },
            required=("value",),
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.scroll",
        scroll,
        description='Scroll a window or element by a delta.',
        args_schema=_schema(
            {
                "direction": {"enum": ["up", "down", "left", "right"]},
                "by": {"enum": ["line", "page"]},
                "amount": {"type": "integer", "minimum": 1, "maximum": 50},
                "element_index": _INDEX,
                "element_token": _NONEMPTY,
                "snapshot_id": _NONEMPTY,
                "x": _NUMBER,
                "y": _NUMBER,
                "delivery_mode": _DELIVERY,
                "scope": _SCOPE,
            },
            required=("direction",),
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.invoke_menu",
        invoke_menu,
        description='Invoke a menu item in the focused application.',
        args_schema=_schema(
            {
                "path": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 16,
                    "items": {"type": "string", "minLength": 1, "maxLength": 200},
                },
            },
            required=("path",),
            pid=True,
            window=True,
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.clipboard_read",
        clipboard_read,
        description='Read the desktop clipboard as text.',
        args_schema=_schema({"include_text": {"type": "boolean"}}),
        result_schema=RESULT_OBJECT,
        effects=("read",),
        providers=("cua",),
    )
    registry.register(
        "cua.clipboard_write",
        clipboard_write,
        description='Write text to the desktop clipboard.',
        args_schema=_schema(
            {
                "text": _STRING,
                "image_path": _NONEMPTY,
                "file_path": _NONEMPTY,
            },
            one_of=[
                {"required": ["text"]},
                {"required": ["image_path"]},
                {"required": ["file_path"]},
            ],
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )
    registry.register(
        "cua.move_cursor",
        move_cursor,
        description='Move the pointer to a screen coordinate.',
        args_schema=_schema(
            {
                "x": _NUMBER,
                "y": _NUMBER,
                "scope": _SCOPE,
                "cursor_id": _NONEMPTY,
            },
            required=("x", "y"),
        ),
        result_schema=RESULT_OBJECT,
        effects=("external",),
        providers=("cua",),
    )


REGISTRY_VERSION = "flowwright-extensions-cua-1"


def create_registry(options: Any = None) -> ActionRegistry:
    registry = ActionRegistry(REGISTRY_VERSION)
    register(registry)
    return registry
