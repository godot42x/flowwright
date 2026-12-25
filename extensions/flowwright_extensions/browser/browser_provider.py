"""Optional Playwright-backed generic browser Provider.

The Provider launches a local Playwright browser or attaches to an existing Chromium
remote-debugging endpoint (`connect_over_cdp`). Playwright is an optional dependency;
the rest of Flowwright keeps working without it.
"""

from __future__ import annotations

from typing import Any, Mapping

from flowwright.errors import ActionError
from flowwright.image import ImageError, read_png_bytes
from flowwright.provider import BaseProvider, CloseOutcome, ScreenshotRequest

from . import playwright_driver

BROWSER_NAMES = ("chromium", "firefox", "webkit")
_TARGET_KEYS = {
    "base_url",
    "browser",
    "channel",
    "headless",
    "connect_over_cdp",
    "viewport",
    "timeout_s",
    "startup_timeout_s",
    "existing_page",
    "executable_path",
    "args",
}


class BrowserProvider(BaseProvider):
    capabilities = frozenset({"browser", "playwright"})
    supports_screenshots = True

    def __init__(self, options: Mapping[str, Any] | None = None) -> None:
        self.options = dict(options or {})

    def build(self, run: Mapping[str, Any]) -> None:
        self._target(run)

    def setup(self, run: Mapping[str, Any]) -> None:
        self._target(run)
        try:
            playwright_driver.load_sync_playwright()
        except playwright_driver.PlaywrightUnavailable as error:
            raise ActionError("environment", str(error)) from error

    def open(self, run: Mapping[str, Any]) -> playwright_driver.PlaywrightBrowserSession:
        target = self._target(run)
        session = playwright_driver.PlaywrightBrowserSession()
        try:
            session.start(target)
        except playwright_driver.PlaywrightUnavailable as error:
            raise ActionError("environment", str(error)) from error
        except ActionError:
            raise
        except Exception as error:
            raise ActionError("environment", f"cannot start browser: {error}") from error
        return session

    def close(self, session: playwright_driver.PlaywrightBrowserSession) -> CloseOutcome:
        clean, reason, notes = session.close()
        return CloseOutcome(clean, reason, notes)

    def abort(self, session: playwright_driver.PlaywrightBrowserSession, reason: str) -> None:
        try:
            session.abort(reason)
        except Exception:
            pass

    def capture_failure(
        self, session: playwright_driver.PlaywrightBrowserSession, failure: Any
    ) -> Mapping[str, Any] | None:
        return session.capture_failure(failure)

    def capture_screenshot(
        self, session: playwright_driver.PlaywrightBrowserSession, request: ScreenshotRequest
    ) -> Mapping[str, Any] | None:
        png = session.screenshot(None, full_page=bool(request.full_page))
        try:
            request.path.parent.mkdir(parents=True, exist_ok=True)
            request.path.write_bytes(png)
        except OSError as error:
            raise ActionError(
                "environment", f"cannot write screenshot {request.path}: {error}"
            ) from error
        try:
            image = read_png_bytes(png, str(request.path))
        except ImageError:
            return None
        return {"width": image.width, "height": image.height}

    @staticmethod
    def _target(run: Mapping[str, Any]) -> dict[str, Any]:
        target = run.get("target", {})
        if not isinstance(target, Mapping):
            raise ActionError(
                "infrastructure", "run.target must be an object for provider 'browser'"
            )
        unknown = set(target) - _TARGET_KEYS
        if unknown:
            raise ActionError(
                "infrastructure",
                f"run.target has unknown key(s) {sorted(unknown)!r}",
            )
        result = dict(target)
        for key in ("base_url", "channel", "connect_over_cdp", "executable_path"):
            if key in result:
                value = result[key]
                if not isinstance(value, str) or not value:
                    raise ActionError(
                        "infrastructure", f"run.target.{key} must be a non-empty string"
                    )
        browser = result.get("browser", "chromium")
        if browser not in BROWSER_NAMES:
            raise ActionError(
                "infrastructure",
                f"run.target.browser must be one of {list(BROWSER_NAMES)!r}",
            )
        if "connect_over_cdp" in result and browser != "chromium":
            raise ActionError(
                "infrastructure",
                "run.target.connect_over_cdp requires browser 'chromium'",
            )
        for key in ("headless", "existing_page"):
            if key in result and not isinstance(result[key], bool):
                raise ActionError("infrastructure", f"run.target.{key} must be a boolean")
        for key in ("timeout_s", "startup_timeout_s"):
            if key in result:
                value = result[key]
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or value <= 0
                ):
                    raise ActionError(
                        "infrastructure", f"run.target.{key} must be positive"
                    )
        if "viewport" in result:
            viewport = result["viewport"]
            if not isinstance(viewport, Mapping):
                raise ActionError(
                    "infrastructure", "run.target.viewport must be an object"
                )
            viewport_unknown = set(viewport) - {"width", "height"}
            if viewport_unknown:
                raise ActionError(
                    "infrastructure",
                    f"run.target.viewport has unknown key(s) {sorted(viewport_unknown)!r}",
                )
            for key in ("width", "height"):
                value = viewport.get(key)
                if (
                    not isinstance(value, int)
                    or isinstance(value, bool)
                    or value < 1
                ):
                    raise ActionError(
                        "infrastructure",
                        f"run.target.viewport.{key} must be a positive integer",
                    )
            result["viewport"] = {
                "width": int(viewport["width"]),
                "height": int(viewport["height"]),
            }
        if "args" in result:
            args = result["args"]
            if not isinstance(args, list) or not all(
                isinstance(item, str) and item for item in args
            ):
                raise ActionError(
                    "infrastructure",
                    "run.target.args must be a list of non-empty strings",
                )
            result["args"] = list(args)
        return result


def create_provider(options: Mapping[str, Any] | None = None) -> BrowserProvider:
    return BrowserProvider(options)
