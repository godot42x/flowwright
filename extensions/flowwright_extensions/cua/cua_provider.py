"""Optional external cua-driver desktop Provider.

The Provider owns one serialized cua-driver MCP session and can start/stop a private
daemon (or attach to an existing one) when none is running. No Python package dependency
is required: the CLI is resolved from `run.target.command`, `FLOWWRIGHT_CUA_COMMAND`,
`cua-driver` on PATH or `~/.local/bin/cua-driver`.
"""

from __future__ import annotations

from typing import Any, Mapping

from flowwright.actions import ActionContext
from flowwright.errors import ActionError
from flowwright.image import ImageError, read_png_bytes
from flowwright.provider import BaseProvider, CloseOutcome, ScreenshotRequest
from flowwright.trace import TraceWriter

from . import cua_driver

_TARGET_KEYS = {
    "command",
    "env",
    "socket",
    "start_daemon",
    "permissions_gate",
    "session",
    "pid",
    "window_id",
    "timeout_s",
    "startup_timeout_s",
}
_STRING_KEYS = ("socket", "session")


class CuaProvider(BaseProvider):
    capabilities = frozenset({"cua", "desktop", "accessibility"})
    supports_screenshots = True

    def __init__(self, options: Mapping[str, Any] | None = None) -> None:
        self.options = dict(options or {})

    def build(self, run: Mapping[str, Any]) -> None:
        self._target(run)

    def setup(self, run: Mapping[str, Any]) -> None:
        target = self._target(run)
        try:
            cua_driver.resolve_command(target.get("command"))
        except cua_driver.CuaUnavailable as error:
            raise ActionError("environment", str(error)) from error

    def open(self, run: Mapping[str, Any]) -> cua_driver.CuaSession:
        target = self._target(run)
        try:
            command = cua_driver.resolve_command(target.get("command"))
        except cua_driver.CuaUnavailable as error:
            raise ActionError("environment", str(error)) from error
        session = cua_driver.CuaSession(command, env=target.get("env"))
        try:
            session.start(target)
        except cua_driver.CuaUnavailable as error:
            raise ActionError("environment", str(error)) from error
        except ActionError:
            raise
        except Exception as error:
            raise ActionError("environment", f"cannot start cua session: {error}") from error
        return session

    def close(self, session: cua_driver.CuaSession) -> CloseOutcome:
        clean, reason, notes = session.close()
        return CloseOutcome(clean, reason, notes)

    def abort(self, session: cua_driver.CuaSession, reason: str) -> None:
        try:
            session.abort(reason)
        except Exception:
            pass

    def capture_failure(
        self, session: cua_driver.CuaSession, failure: Any
    ) -> Mapping[str, Any] | None:
        return session.capture_failure(failure)

    def capture_screenshot(
        self, session: cua_driver.CuaSession, request: ScreenshotRequest
    ) -> Mapping[str, Any] | None:
        try:
            request.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ActionError(
                "environment", f"cannot prepare screenshot {request.path}: {error}"
            ) from error
        context = ActionContext(
            session=session,
            flow_id=request.flow_id,
            pointer=request.pointer,
            trace=TraceWriter(),
            context=request.context,
            artifacts=request.artifacts,
            step_id=request.step_id,
        )
        session.call(
            context,
            "screenshot",
            "get_desktop_state",
            {},
            timeout_s=15.0,
            screenshot_out_file=request.path,
        )
        try:
            data = request.path.read_bytes()
        except OSError as error:
            raise ActionError(
                "environment", f"cua.screenshot did not write {request.path}: {error}"
            ) from error
        try:
            image = read_png_bytes(data, str(request.path))
        except ImageError as error:
            raise ActionError(
                "environment", f"cua.screenshot wrote an unreadable PNG: {error}"
            ) from error
        return {"width": image.width, "height": image.height}

    @staticmethod
    def _target(run: Mapping[str, Any]) -> dict[str, Any]:
        target = run.get("target", {})
        if not isinstance(target, Mapping):
            raise ActionError(
                "infrastructure", "run.target must be an object for provider 'cua'"
            )
        unknown = set(target) - _TARGET_KEYS
        if unknown:
            raise ActionError(
                "infrastructure",
                f"run.target has unknown key(s) {sorted(unknown)!r}",
            )
        result = dict(target)
        for key in _STRING_KEYS:
            if key in result and (
                not isinstance(result[key], str) or not result[key]
            ):
                raise ActionError(
                    "infrastructure", f"run.target.{key} must be a non-empty string"
                )
        if "command" in result:
            command = result["command"]
            if isinstance(command, str) and command:
                result["command"] = command
            elif (
                isinstance(command, list)
                and command
                and all(isinstance(item, str) and item for item in command)
            ):
                result["command"] = list(command)
            else:
                raise ActionError(
                    "infrastructure",
                    "run.target.command must be a non-empty string or string list",
                )
        if "env" in result:
            extra = result["env"]
            if not isinstance(extra, Mapping) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in extra.items()
            ):
                raise ActionError(
                    "infrastructure",
                    "run.target.env must map strings to strings",
                )
            result["env"] = dict(extra)
        for key in ("start_daemon", "permissions_gate"):
            if key in result and not isinstance(result[key], bool):
                raise ActionError("infrastructure", f"run.target.{key} must be a boolean")
        if "pid" in result:
            pid = result["pid"]
            if isinstance(pid, bool) or not isinstance(pid, int) or pid < 1:
                raise ActionError(
                    "infrastructure", "run.target.pid must be a positive integer"
                )
        if "window_id" in result:
            window_id = result["window_id"]
            if (
                isinstance(window_id, bool)
                or not isinstance(window_id, int)
                or window_id < 0
            ):
                raise ActionError(
                    "infrastructure",
                    "run.target.window_id must be a non-negative integer",
                )
        for key, default in (
            ("timeout_s", cua_driver.DEFAULT_TIMEOUT_S),
            ("startup_timeout_s", cua_driver.DEFAULT_STARTUP_TIMEOUT_S),
        ):
            value = result.get(key, default)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ActionError(
                    "infrastructure", f"run.target.{key} must be positive"
                )
            result[key] = float(value)
        return result


def create_provider(options: Mapping[str, Any] | None = None) -> CuaProvider:
    return CuaProvider(options)
