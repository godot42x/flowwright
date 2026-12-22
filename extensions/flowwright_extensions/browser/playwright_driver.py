"""Optional Playwright browser driver.

Playwright is imported lazily inside a dedicated worker thread so the core package
keeps no mandatory browser dependency and parallel Flow branches never call the
thread-affine sync Playwright API from different threads.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from flowwright.actions import ActionContext
from flowwright.artifacts import truncate_text
from flowwright.errors import ActionError, ActionTimeout, AssertionFailure
from flowwright.redaction import Redactor

DEFAULT_TIMEOUT_S = 30.0
DEFAULT_STARTUP_TIMEOUT_S = 30.0
CONSOLE_ENTRY_LIMIT = 1000
PAGE_ERROR_LIMIT = 200
_CLOSE_TIMEOUT_S = 10.0


class PlaywrightUnavailable(RuntimeError):
    """The optional Playwright dependency is missing."""


def load_sync_playwright() -> Any:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise PlaywrightUnavailable(
            "Playwright is not installed; install the optional extra "
            "`flowwright-extensions[playwright]` and run `python -m playwright install chromium`"
        ) from error
    return sync_playwright


def _is_timeout(error: BaseException) -> bool:
    if isinstance(error, TimeoutError):
        return True
    if "timeout" in type(error).__name__.lower():
        return True
    return str(error).strip().lower().startswith("timeout")


class _Worker:
    """Serialize all Playwright calls onto one actor thread."""

    def __init__(self) -> None:
        self._commands: queue.Queue[tuple[Callable[[], Any], dict[str, Any]] | None] = (
            queue.Queue()
        )
        self._lock = threading.Lock()
        self._alive = True
        self._thread = threading.Thread(
            target=self._run, name="flowwright-playwright", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        while True:
            item = self._commands.get()
            if item is None:
                return
            function, slot = item
            try:
                slot["result"] = function()
            except BaseException as error:
                slot["error"] = error
            finally:
                slot["event"].set()

    def call(
        self,
        function: Callable[[], Any],
        *,
        timeout_s: float | None = None,
        cancel: threading.Event | None = None,
        deadline: float | None = None,
    ) -> Any:
        if timeout_s is not None and deadline is None:
            deadline = time.monotonic() + max(0.0, timeout_s)
        slot: dict[str, Any] = {
            "event": threading.Event(),
            "result": None,
            "error": None,
        }
        with self._lock:
            if not self._alive:
                raise RuntimeError("browser worker is not running")
            self._commands.put((function, slot))
        while not slot["event"].wait(0.05):
            if cancel is not None and cancel.is_set():
                raise ActionTimeout("browser operation was cancelled")
            if deadline is not None and time.monotonic() >= deadline:
                raise ActionTimeout("browser operation exceeded its timeout")
        if slot["error"] is not None:
            raise slot["error"]
        return slot["result"]

    def stop(self, timeout_s: float = 5.0) -> None:
        with self._lock:
            if not self._alive:
                return
            self._alive = False
            self._commands.put(None)
        self._thread.join(timeout_s)


class PlaywrightBrowserSession:
    """One Playwright browser context/page owned by a worker thread."""

    browser_session = True

    def __init__(self, factory: Callable[[], Any] | None = None) -> None:
        self._factory = factory
        self._worker = _Worker()
        self._lock = threading.Lock()
        self._started = False
        self._closed = False
        self._closed_clean = False
        self._close_reason = ""
        self._close_notes = ""
        self._aborted = False
        self._default_timeout_s = DEFAULT_TIMEOUT_S
        self._base_url: str | None = None
        self._console_entries: list[dict[str, str]] = []
        self._console_total = 0
        self._console_errors = 0
        self._page_errors: list[str] = []
        self._page_error_total = 0
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._owned_context = False
        self._owned_page = False
        self._connected_cdp = False

    @property
    def base_url(self) -> str | None:
        return self._base_url

    def start(self, target: Mapping[str, Any]) -> None:
        self._default_timeout_s = float(target.get("timeout_s", DEFAULT_TIMEOUT_S))
        self._base_url = target.get("base_url")
        startup_s = float(target.get("startup_timeout_s", DEFAULT_STARTUP_TIMEOUT_S))
        try:
            self._worker.call(lambda: self._start_impl(dict(target), startup_s), timeout_s=startup_s + 1.0)
        except Exception:
            self._worker.stop(timeout_s=1.0)
            raise

    def _new_context(self, target: Mapping[str, Any]) -> Any:
        options: dict[str, Any] = {}
        viewport = target.get("viewport")
        if viewport is not None:
            options["viewport"] = {
                "width": int(viewport["width"]),
                "height": int(viewport["height"]),
            }
        return self._browser.new_context(**options)

    def _start_impl(self, target: Mapping[str, Any], startup_s: float) -> None:
        factory = self._factory or load_sync_playwright
        sync_playwright = factory()
        self._playwright = sync_playwright().start()
        timeout_ms = max(1, int(startup_s * 1000))
        try:
            browser_name = str(target.get("browser", "chromium"))
            cdp = target.get("connect_over_cdp")
            if cdp:
                if browser_name != "chromium":
                    raise ValueError("connect_over_cdp requires browser 'chromium'")
                self._browser = self._playwright.chromium.connect_over_cdp(
                    endpoint_url=str(cdp), timeout=timeout_ms
                )
                self._connected_cdp = True
                use_existing = bool(target.get("existing_page", True))
                context = None
                page = None
                if use_existing:
                    for candidate in self._browser.contexts:
                        pages = list(candidate.pages)
                        if pages:
                            context, page = candidate, pages[0]
                            break
                if page is not None:
                    self._context = context
                    self._page = page
                    self._owned_context = False
                    self._owned_page = False
                elif use_existing and self._browser.contexts:
                    self._context = self._browser.contexts[0]
                    self._owned_context = False
                    self._page = self._context.new_page()
                    self._owned_page = True
                else:
                    self._context = self._new_context(target)
                    self._owned_context = True
                    self._page = self._context.new_page()
                    self._owned_page = True
            else:
                browser_type = getattr(self._playwright, browser_name)
                launch_kwargs: dict[str, Any] = {
                    "headless": bool(target.get("headless", True)),
                    "timeout": timeout_ms,
                }
                for key in ("channel", "executable_path"):
                    if target.get(key):
                        launch_kwargs[key] = target[key]
                if target.get("args"):
                    launch_kwargs["args"] = list(target["args"])
                self._browser = browser_type.launch(**launch_kwargs)
                self._context = self._new_context(target)
                self._owned_context = True
                self._page = self._context.new_page()
                self._owned_page = True
            self._attach_listeners(self._page)
            self._started = True
        except BaseException:
            try:
                self._shutdown_impl()
            except Exception:
                pass
            raise

    def _attach_listeners(self, page: Any) -> None:
        def on_console(message: Any) -> None:
            try:
                kind = str(getattr(message, "type", "log"))
                text = str(getattr(message, "text", ""))
            except Exception:
                kind, text = "log", str(message)
            with self._lock:
                self._console_total += 1
                if kind == "error":
                    self._console_errors += 1
                if len(self._console_entries) < CONSOLE_ENTRY_LIMIT:
                    self._console_entries.append({"type": kind, "text": text})

        def on_pageerror(error: Any) -> None:
            self._record_page_error(str(error))

        def on_crash(_page: Any = None) -> None:
            self._record_page_error("page crashed")

        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("crash", on_crash)

    def _record_page_error(self, text: str) -> None:
        with self._lock:
            self._page_error_total += 1
            if len(self._page_errors) < PAGE_ERROR_LIMIT:
                self._page_errors.append(text)

    def _require_page(self) -> Any:
        if self._closed or self._aborted or self._page is None:
            raise RuntimeError("browser session is not open")
        return self._page

    def _locator(self, target: Mapping[str, Any]) -> Any:
        page = self._require_page()
        kind = target["kind"]
        value = target["value"]
        if kind == "selector":
            return page.locator(value)
        if kind == "role":
            name = target.get("name")
            if name is not None:
                return page.get_by_role(value, name=name, exact=bool(target.get("exact", False)))
            return page.get_by_role(value)
        if kind == "label":
            return page.get_by_label(value, exact=bool(target.get("exact", False)))
        if kind == "text":
            return page.get_by_text(value, exact=bool(target.get("exact", False)))
        if kind == "test_id":
            return page.get_by_test_id(value)
        raise ValueError(f"unknown browser target kind {kind!r}")

    def _call(
        self,
        action: str,
        context: ActionContext | None,
        timeout_s: float | None,
        function: Callable[[int], Any],
    ) -> Any:
        if context is not None:
            context.check_active()
        requested = self._default_timeout_s if timeout_s is None else float(timeout_s)
        if requested <= 0:
            raise ActionError("environment", f"browser.{action}: timeout_s must be positive")
        effective = requested
        wait_deadline = time.monotonic() + requested + 1.0
        if context is not None and context.deadline is not None:
            remaining = context.deadline - time.monotonic()
            if remaining <= 0:
                context.check_active()
            effective = min(effective, max(0.001, remaining))
            wait_deadline = min(wait_deadline, context.deadline)
        timeout_ms = max(1, int(effective * 1000))
        try:
            return self._worker.call(
                lambda: function(timeout_ms),
                timeout_s=effective + 1.0,
                cancel=context.cancel if context is not None else None,
                deadline=wait_deadline,
            )
        except ActionTimeout:
            raise
        except Exception as error:
            if context is not None:
                if context.cancelled:
                    raise ActionTimeout(f"browser.{action}: cancelled") from error
                if context.deadline is not None and time.monotonic() >= context.deadline:
                    raise ActionTimeout(f"browser.{action}: timeout exceeded") from error
            if _is_timeout(error):
                raise AssertionFailure(
                    f"browser.{action} timed out after {effective:g}s: {error}"
                ) from error
            if isinstance(error, PlaywrightUnavailable):
                raise ActionError("environment", str(error)) from error
            raise ActionError("environment", f"browser.{action}: {error}") from error

    def goto(
        self,
        context: ActionContext,
        url: str,
        *,
        wait_until: str = "load",
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        def action(timeout_ms: int) -> dict[str, Any]:
            page = self._require_page()
            response = page.goto(url, wait_until=wait_until, timeout=timeout_ms)
            status = getattr(response, "status", None) if response is not None else None
            return {"url": page.url, "status": status, "title": page.title()}

        return self._call("goto", context, timeout_s, action)

    def page_info(self, context: ActionContext) -> dict[str, Any]:
        def action(_timeout_ms: int) -> dict[str, Any]:
            page = self._require_page()
            return {"url": page.url, "title": page.title()}

        return self._call("page_info", context, None, action)

    def wait_for(
        self,
        context: ActionContext,
        target: Mapping[str, Any],
        *,
        state: str = "visible",
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        def action(timeout_ms: int) -> dict[str, Any]:
            self._locator(target).wait_for(state=state, timeout=timeout_ms)
            return {"state": state}

        return self._call("wait_for", context, timeout_s, action)

    def click(
        self,
        context: ActionContext,
        target: Mapping[str, Any],
        *,
        button: str = "left",
        click_count: int = 1,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        def action(timeout_ms: int) -> dict[str, Any]:
            self._locator(target).click(
                timeout=timeout_ms, button=button, click_count=int(click_count)
            )
            return {"button": button, "click_count": int(click_count)}

        return self._call("click", context, timeout_s, action)

    def fill(
        self,
        context: ActionContext,
        target: Mapping[str, Any],
        value: str,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        def action(timeout_ms: int) -> dict[str, Any]:
            self._locator(target).fill(value, timeout=timeout_ms)
            return {"filled": True}

        return self._call("fill", context, timeout_s, action)

    def press(
        self,
        context: ActionContext,
        key: str,
        *,
        target: Mapping[str, Any] | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        def action(timeout_ms: int) -> dict[str, Any]:
            if target is None:
                self._require_page().keyboard.press(key)
            else:
                self._locator(target).press(key, timeout=timeout_ms)
            return {"key": key}

        return self._call("press", context, timeout_s, action)

    def hover(
        self,
        context: ActionContext,
        target: Mapping[str, Any],
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        def action(timeout_ms: int) -> dict[str, Any]:
            self._locator(target).hover(timeout=timeout_ms)
            return {"hovered": True}

        return self._call("hover", context, timeout_s, action)

    def select_option(
        self,
        context: ActionContext,
        target: Mapping[str, Any],
        value: str | list[str],
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        def action(timeout_ms: int) -> dict[str, Any]:
            selected = self._locator(target).select_option(value=value, timeout=timeout_ms)
            return {"selected": list(selected) if isinstance(selected, list) else selected}

        return self._call("select_option", context, timeout_s, action)

    def text(
        self,
        context: ActionContext,
        target: Mapping[str, Any],
        *,
        trim: bool = True,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        def action(timeout_ms: int) -> dict[str, Any]:
            value = self._locator(target).inner_text(timeout=timeout_ms)
            return {"text": str(value).strip() if trim else str(value)}

        return self._call("text", context, timeout_s, action)

    def attribute(
        self,
        context: ActionContext,
        target: Mapping[str, Any],
        name: str,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        def action(timeout_ms: int) -> dict[str, Any]:
            return {"value": self._locator(target).get_attribute(name, timeout=timeout_ms)}

        return self._call("attribute", context, timeout_s, action)

    def count(self, context: ActionContext, target: Mapping[str, Any]) -> dict[str, Any]:
        def action(_timeout_ms: int) -> dict[str, Any]:
            return {"count": int(self._locator(target).count())}

        return self._call("count", context, None, action)

    def screenshot(
        self,
        context: ActionContext,
        *,
        full_page: bool = False,
        timeout_s: float | None = None,
    ) -> bytes:
        def action(timeout_ms: int) -> bytes:
            return bytes(
                self._require_page().screenshot(full_page=bool(full_page), timeout=timeout_ms)
            )

        return self._call("screenshot", context, timeout_s, action)

    def console_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "entries": [dict(entry) for entry in self._console_entries],
                "total": self._console_total,
                "console_errors": self._console_errors,
                "page_errors": list(self._page_errors),
                "page_error_total": self._page_error_total,
            }

    def _page_info_impl(self) -> dict[str, Any]:
        page = self._require_page()
        return {"url": page.url, "title": page.title()}

    def _screenshot_bytes_impl(self) -> bytes:
        return bytes(self._require_page().screenshot(full_page=False, timeout=5000))

    def _shutdown_impl(self) -> tuple[bool, str]:
        notes: list[str] = []
        failed = False
        if self._page is not None and self._owned_page:
            try:
                closed = getattr(self._page, "is_closed", False)
                is_closed = closed() if callable(closed) else bool(closed)
                if not is_closed:
                    self._page.close()
                    notes.append("closed page")
            except Exception as error:
                failed = True
                notes.append(f"page close failed: {error}")
        if self._context is not None and self._owned_context:
            try:
                self._context.close()
                notes.append("closed context")
            except Exception as error:
                failed = True
                notes.append(f"context close failed: {error}")
        if self._browser is not None:
            try:
                self._browser.close()
                notes.append("closed browser")
            except Exception as error:
                failed = True
                notes.append(f"browser close failed: {error}")
        if self._playwright is not None:
            try:
                self._playwright.stop()
                notes.append("stopped Playwright")
            except Exception as error:
                failed = True
                notes.append(f"Playwright stop failed: {error}")
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        return failed, "; ".join(notes)

    def close(self) -> tuple[bool, str, str]:
        if self._closed:
            return self._closed_clean, self._close_reason, self._close_notes
        self._closed = True
        notes: list[str] = []
        failed = False
        if self._started or self._browser is not None or self._playwright is not None:
            try:
                failed, note = self._worker.call(self._shutdown_impl, timeout_s=_CLOSE_TIMEOUT_S)
                if note:
                    notes.append(note)
            except Exception as error:
                failed = True
                notes.append(f"browser shutdown failed: {error}")
        self._worker.stop(timeout_s=1.0)
        self._closed_clean = not failed
        self._close_reason = "browser closed" if self._closed_clean else "browser did not close cleanly"
        self._close_notes = "\n".join(notes)
        return self._closed_clean, self._close_reason, self._close_notes

    def abort(self, reason: str) -> None:
        self._aborted = True
        self.close()

    def capture_failure(self, failure: Any) -> dict[str, Any]:
        metadata: dict[str, Any] = {"provider": "browser"}
        console = self.console_snapshot()
        png: bytes | None = None
        if self._started and not self._closed and not self._aborted:
            try:
                metadata.update(
                    self._worker.call(self._page_info_impl, timeout_s=2.0)
                )
            except Exception:
                pass
            try:
                png = self._worker.call(self._screenshot_bytes_impl, timeout_s=5.0)
            except Exception:
                pass
        metadata.update({
            "console_errors": console["console_errors"],
            "page_errors": console["page_error_total"],
            "console_entries": len(console["entries"]),
        })
        artifacts = getattr(failure, "artifacts", None)
        if artifacts is not None:
            root = Path(artifacts)
            root.mkdir(parents=True, exist_ok=True)
            if png is not None:
                try:
                    (root / "failure.png").write_bytes(png)
                    metadata["screenshot"] = "failure.png"
                except OSError:
                    pass
            payload: dict[str, Any] = {
                "provider": "browser",
                "url": metadata.get("url"),
                "title": metadata.get("title"),
                "console_errors": console["console_errors"],
                "page_errors": console["page_errors"][-20:],
                "console": console["entries"][-80:],
            }
            redactor = getattr(failure, "redactor", None) or Redactor()
            redacted = redactor.redact(payload)
            text = json.dumps(redacted, indent=2, ensure_ascii=False) + "\n"
            max_bytes = getattr(failure, "max_log_bytes", None)
            if max_bytes is not None and len(text.encode("utf-8")) > max_bytes:
                payload["console"] = []
                payload["truncated"] = True
                text = json.dumps(redactor.redact(payload), indent=2, ensure_ascii=False) + "\n"
                if len(text.encode("utf-8")) > max_bytes:
                    text = truncate_text(text, max_bytes, keep="head")
            try:
                (root / "failure.json").write_text(text, encoding="utf-8")
                metadata["details"] = "failure.json"
            except OSError:
                pass
        return {key: value for key, value in metadata.items() if value is not None}
