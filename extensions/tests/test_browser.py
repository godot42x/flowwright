from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import flowwright_extensions
from flowwright.actions import ActionContext
from flowwright.errors import ActionError, ActionTimeout, AssertionFailure, ExecutionError
from flowwright.redaction import Redactor
from flowwright.sdk import ProviderConformanceMixin
from flowwright.trace import TraceWriter
from flowwright_extensions.browser import playwright_driver
from flowwright_extensions.browser.browser_actions import create_registry
from flowwright_extensions.browser.browser_provider import BrowserProvider, create_provider
from flowwright_extensions.browser.playwright_driver import (
    PlaywrightUnavailable,
    load_sync_playwright,
)

from .helpers import png_rgb

CONTRIB = Path(flowwright_extensions.__file__).resolve().parent / "browser"


def context(artifacts: Path | None = None, *, session=None, cancel=None, deadline=None):
    values = {
        "session": session,
        "flow_id": "browser.test",
        "pointer": "/steps/0",
        "trace": TraceWriter(),
        "artifacts": artifacts,
        "deadline": deadline,
    }
    if cancel is not None:
        values["cancel"] = cancel
    return ActionContext(**values)


class FakePlaywrightError(Exception):
    pass


class FakePlaywrightTimeout(FakePlaywrightError):
    pass


class FakeResponse:
    status = 200


class FakeMessage:
    def __init__(self, kind: str, text: str) -> None:
        self.type = kind
        self.text = text


class FakeLocator:
    def __init__(self, page: "FakePage", spec: tuple) -> None:
        self.page = page
        self.spec = spec

    def _element(self):
        self.page.threads.add(threading.get_ident())
        self.page.calls.append(("locator", self.spec))
        element = self.page.elements.get(self.spec)
        if element is None:
            raise FakePlaywrightTimeout(f"Timeout waiting for locator {self.spec!r}")
        return element

    def click(self, *, timeout=None, button="left", click_count=1):
        element = self._element()
        self.page.clicks.append((self.spec, button, click_count, timeout))
        element["clicked"] = element.get("clicked", 0) + click_count
        callback = element.get("on_click")
        if callback is not None:
            callback(self.page)

    def fill(self, value, timeout=None):
        element = self._element()
        element["value"] = value

    def press(self, key, timeout=None):
        self._element()
        self.page.keys.append(("locator", self.spec, key))

    def hover(self, timeout=None):
        self._element()

    def select_option(self, value, timeout=None):
        element = self._element()
        selected = value if isinstance(value, list) else [value]
        element["selected"] = list(selected)
        return selected

    def wait_for(self, *, state="visible", timeout=None):
        if state == "detached":
            if self.spec in self.page.elements:
                raise FakePlaywrightTimeout("still attached")
            return
        self._element()

    def inner_text(self, *, timeout=None):
        return str(self._element().get("text", ""))

    def get_attribute(self, name, timeout=None):
        return self._element().get("attrs", {}).get(name)

    def count(self):
        self.page.threads.add(threading.get_ident())
        self.page.calls.append(("count", self.spec))
        element = self.page.elements.get(self.spec)
        return int(element.get("count", 0)) if element is not None else 0


class FakeKeyboard:
    def __init__(self, page: "FakePage") -> None:
        self.page = page

    def press(self, key):
        self.page.threads.add(threading.get_ident())
        self.page.keys.append(("page", None, key))


class FakePage:
    def __init__(self, png: bytes, label: str = "page") -> None:
        self.png = png
        self.label = label
        self.url = "about:blank"
        self.title_value = ""
        self.elements: dict[tuple, dict] = {}
        self.calls: list[tuple] = []
        self.clicks: list[tuple] = []
        self.keys: list[tuple] = []
        self.threads: set[int] = set()
        self.listeners: dict[str, object] = {}
        self.closed = False
        self.keyboard = FakeKeyboard(self)

    def on(self, event: str, handler) -> None:
        self.listeners[event] = handler

    def goto(self, url, *, wait_until="load", timeout=None):
        self.threads.add(threading.get_ident())
        self.calls.append(("goto", url, wait_until, timeout))
        self.url = url
        callback = getattr(self, "on_goto", None)
        if callable(callback):
            callback(url)
        return FakeResponse()

    def title(self) -> str:
        self.threads.add(threading.get_ident())
        return self.title_value

    def locator(self, selector: str):
        return FakeLocator(self, ("selector", selector))

    def get_by_role(self, role: str, name=None, exact=False):
        return FakeLocator(self, ("role", role, name, bool(exact)))

    def get_by_label(self, value: str, exact=False):
        return FakeLocator(self, ("label", value, bool(exact)))

    def get_by_text(self, value: str, exact=False):
        return FakeLocator(self, ("text", value, bool(exact)))

    def get_by_test_id(self, value: str):
        return FakeLocator(self, ("test_id", value))

    def screenshot(self, *, full_page=False, timeout=None):
        self.threads.add(threading.get_ident())
        self.calls.append(("screenshot", bool(full_page), timeout))
        return self.png

    def close(self) -> None:
        self.closed = True

    def is_closed(self) -> bool:
        return self.closed

    def emit_console(self, kind: str, text: str) -> None:
        handler = self.listeners.get("console")
        if callable(handler):
            handler(FakeMessage(kind, text))

    def emit_page_error(self, text: str) -> None:
        handler = self.listeners.get("pageerror")
        if callable(handler):
            handler(FakePlaywrightError(text))

    def emit_crash(self) -> None:
        handler = self.listeners.get("crash")
        if callable(handler):
            handler(self)


class FakeContext:
    def __init__(self, browser: "FakeBrowser", pages: list[FakePage] | None = None,
                 options: dict | None = None) -> None:
        self.browser = browser
        self.pages = list(pages or [])
        self.options = dict(options or {})
        self.closed = False

    def new_page(self):
        page = FakePage(self.browser.state.png, f"page-{len(self.browser.state.pages)}")
        self.pages.append(page)
        self.browser.state.pages.append(page)
        if self.browser.state.on_page is not None:
            self.browser.state.on_page(page)
        return page

    def close(self) -> None:
        self.closed = True


class FakeBrowser:
    def __init__(self, state: "FakePlaywrightState", contexts: list[FakeContext] | None = None):
        self.state = state
        self.contexts = list(contexts or [])
        self.closed = False

    def new_context(self, **options):
        context = FakeContext(self, options=options)
        self.contexts.append(context)
        self.state.contexts.append(context)
        return context

    def close(self) -> None:
        self.closed = True
        self.state.closed_browsers += 1


class FakeBrowserType:
    def __init__(self, state: "FakePlaywrightState", name: str) -> None:
        self.state = state
        self.name = name

    def launch(self, **kwargs):
        self.state.launch_calls.append((self.name, dict(kwargs)))
        browser = FakeBrowser(self.state)
        self.state.browsers.append(browser)
        self.state.last_browser = browser
        return browser

    def connect_over_cdp(self, *, endpoint_url, timeout=None):
        self.state.cdp_calls.append((endpoint_url, timeout))
        contexts = []
        if self.state.cdp_existing_page is not None:
            contexts.append(FakeContext(FakeBrowser(self.state, []), pages=[self.state.cdp_existing_page]))
        browser = FakeBrowser(self.state, contexts)
        self.state.browsers.append(browser)
        self.state.last_browser = browser
        return browser


class FakePlaywright:
    def __init__(self, state: "FakePlaywrightState") -> None:
        self.state = state
        self.chromium = FakeBrowserType(state, "chromium")
        self.firefox = FakeBrowserType(state, "firefox")
        self.webkit = FakeBrowserType(state, "webkit")
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True
        self.state.stop_calls += 1


class FakeSyncFactory:
    def __init__(self, state: "FakePlaywrightState") -> None:
        self.state = state

    def __call__(self):
        return self

    def start(self):
        self.state.start_calls += 1
        return FakePlaywright(self.state)


class FakePlaywrightState:
    def __init__(self) -> None:
        self.png = png_rgb(4, 3, lambda _x, _y: (10, 20, 30))
        self.pages: list[FakePage] = []
        self.contexts: list[FakeContext] = []
        self.browsers: list[FakeBrowser] = []
        self.launch_calls: list[tuple] = []
        self.cdp_calls: list[tuple] = []
        self.start_calls = 0
        self.stop_calls = 0
        self.closed_browsers = 0
        self.cdp_existing_page: FakePage | None = None
        self.last_browser: FakeBrowser | None = None
        self.on_page = None


class BrowserProviderConformance(ProviderConformanceMixin, unittest.TestCase):
    provider_factory = staticmethod(create_provider)
    provider_descriptor_path = CONTRIB / "browser.provider.json"
    sample_target = {"browser": "chromium", "headless": True, "base_url": "http://127.0.0.1/"}


class BrowserProviderTests(unittest.TestCase):
    def test_target_validation_rejects_bad_shapes(self):
        provider = BrowserProvider()
        bad_targets = [
            {"unknown": True},
            {"browser": "opera"},
            {"browser": "firefox", "connect_over_cdp": "http://127.0.0.1:9222"},
            {"viewport": {"width": 0, "height": 10}},
            {"viewport": {"width": 10, "height": 10, "scale": 2}},
            {"args": ["ok", 1]},
            {"timeout_s": 0},
            {"startup_timeout_s": -1},
            {"headless": "yes"},
            {"base_url": ""},
        ]
        for target in bad_targets:
            with self.subTest(target=target):
                with self.assertRaises(ActionError) as caught:
                    provider.build({"target": target})
                self.assertEqual(caught.exception.category, "infrastructure")

    def test_missing_playwright_is_an_environment_error(self):
        provider = BrowserProvider()
        with mock.patch.object(
            playwright_driver,
            "load_sync_playwright",
            side_effect=PlaywrightUnavailable("install flowwright-extensions[playwright]"),
        ):
            with self.assertRaises(ActionError) as caught:
                provider.setup({"target": {}})
            self.assertEqual(caught.exception.category, "environment")
            self.assertIn("flowwright-extensions[playwright]", str(caught.exception))
            with self.assertRaises(ActionError) as open_error:
                provider.open({"target": {}})
            self.assertEqual(open_error.exception.category, "environment")

    def test_explicit_loader_raises_playwright_unavailable(self):
        with mock.patch.dict("sys.modules", {"playwright": None, "playwright.sync_api": None}):
            with self.assertRaises(PlaywrightUnavailable) as caught:
                load_sync_playwright()
        self.assertIn("flowwright-extensions[playwright]", str(caught.exception))


class BrowserProviderActionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.state = FakePlaywrightState()
        self.sync = FakeSyncFactory(self.state)
        self.patcher = mock.patch.object(
            playwright_driver, "load_sync_playwright", return_value=self.sync
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.provider = BrowserProvider()
        self.run = {
            "provider": "browser",
            "target": {
                "browser": "chromium",
                "headless": True,
                "base_url": "http://127.0.0.1:8000/app/",
                "viewport": {"width": 640, "height": 480},
                "timeout_s": 1.0,
                "startup_timeout_s": 1.0,
            },
        }
        self.provider.setup(self.run)
        self.session = self.provider.open(self.run)
        self.page = self.state.pages[0]
        self.registry = create_registry()
        self.addCleanup(self._close_session)

    def _close_session(self):
        try:
            self.provider.close(self.session)
        except Exception:
            pass

    def invoke(self, name, args, *, ctx=None):
        return self.registry.invoke(ctx or context(self.artifacts, session=self.session), name, args)

    def test_launch_options_and_full_action_round_trip(self):
        self.assertEqual(self.state.start_calls, 1)
        launch_name, launch_kwargs = self.state.launch_calls[0]
        self.assertEqual(launch_name, "chromium")
        self.assertTrue(launch_kwargs["headless"])
        self.assertEqual(launch_kwargs["timeout"], 1000)
        self.assertEqual(
            self.state.contexts[0].options["viewport"], {"width": 640, "height": 480}
        )

        self.page.title_value = "Demo"
        self.page.elements[("selector", "#name")] = {"value": "", "attrs": {"placeholder": "Name"}}
        self.page.elements[("role", "button", "Save", False)] = {
            "on_click": lambda page: page.elements.__setitem__(
                ("selector", "#out"), {"text": "  saved \n"}
            )
        }
        self.page.elements[("selector", "#out")] = {"text": "  saved \n"}
        self.page.elements[("selector", "#choice")] = {"count": 2}
        self.page.elements[("test_id", "name")] = {}

        goto = self.invoke("browser.goto", {
            "url": "page.html", "wait_until": "domcontentloaded", "timeout_s": 0.5,
        })
        self.assertEqual(goto["url"], "http://127.0.0.1:8000/app/page.html")
        self.assertEqual(goto["status"], 200)
        self.assertEqual(goto["title"], "Demo")
        self.assertEqual(self.page.calls[-1], ("goto", "http://127.0.0.1:8000/app/page.html", "domcontentloaded", 500))

        info = self.invoke("browser.page_info", {})
        self.assertEqual(info, {"url": "http://127.0.0.1:8000/app/page.html", "title": "Demo"})

        waited = self.invoke("browser.wait_for", {
            "role": "button", "name": "Save", "state": "visible",
        })
        self.assertEqual(waited["target"], {"kind": "role", "value": "button", "name": "Save"})

        clicked = self.invoke("browser.click", {
            "role": "button", "name": "Save", "button": "left", "click_count": 2,
        })
        self.assertEqual(clicked["click_count"], 2)
        self.assertEqual(self.page.elements[("role", "button", "Save", False)]["clicked"], 2)

        filled = self.invoke("browser.fill", {"selector": "#name", "value": "Ada"})
        self.assertTrue(filled["filled"])
        self.assertEqual(self.page.elements[("selector", "#name")]["value"], "Ada")

        self.invoke("browser.press", {"selector": "#name", "key": "Enter"})
        self.invoke("browser.press", {"key": "Escape"})
        self.assertEqual(self.page.keys, [
            ("locator", ("selector", "#name"), "Enter"),
            ("page", None, "Escape"),
        ])

        self.invoke("browser.hover", {"test_id": "name"})
        selected = self.invoke("browser.select_option", {
            "selector": "#choice", "value": ["a", "b"],
        })
        self.assertEqual(selected["selected"], ["a", "b"])
        self.assertEqual(self.page.elements[("selector", "#choice")]["selected"], ["a", "b"])

        self.assertEqual(self.invoke("browser.text", {"selector": "#out"})["text"], "saved")
        self.assertEqual(
            self.invoke("browser.text", {"selector": "#out", "trim": False})["text"],
            "  saved \n",
        )
        self.assertEqual(
            self.invoke("browser.attribute", {"selector": "#name", "attribute": "placeholder"})["value"],
            "Name",
        )
        self.assertEqual(self.invoke("browser.count", {"selector": "#choice"})["count"], 2)
        self.assertIsNone(
            self.invoke("browser.attribute", {"selector": "#out", "attribute": "missing"})["value"]
        )

        shot = self.invoke("browser.screenshot", {
            "path": "shots/main.png", "full_page": True, "timeout_s": 0.5,
            "name": "main-shot", "label": "Main view", "role": "stage-screenshot",
        })
        shot_path = self.artifacts / "shots" / "main.png"
        self.assertEqual(shot["path"], str(shot_path))
        self.assertTrue(shot_path.is_file())
        self.assertEqual((shot["width"], shot["height"]), (4, 3))
        self.assertGreater(shot["bytes"], 0)
        self.assertEqual(shot["artifact"]["name"], "main-shot")
        self.assertEqual(shot["artifact"]["path"], "shots/main.png")
        self.assertEqual(shot["artifact"]["role"], "stage-screenshot")
        self.assertEqual(shot["artifact"]["label"], "Main view")
        self.assertEqual(shot["artifact"]["media_type"], "image/png")
        self.assertEqual(shot["artifact"]["pointer"], "/steps/0")
        default_shot = self.invoke("browser.screenshot", {})
        self.assertEqual(
            Path(default_shot["path"]),
            self.artifacts / "browser-steps-0.png",
        )
        self.assertTrue(Path(default_shot["path"]).is_file())
        self.assertEqual(default_shot["artifact"]["name"], "browser-steps-0")
        self.assertEqual(default_shot["artifact"]["role"], "screenshot")

        self.assertEqual(len(self.page.threads), 1)
        self.assertNotIn(threading.get_ident(), self.page.threads)

        outcome = self.provider.close(self.session)
        self.assertTrue(outcome.clean, outcome.notes)
        self.assertTrue(self.state.browsers[0].closed)
        self.assertEqual(self.state.stop_calls, 1)
        self.assertFalse(self.session._worker._thread.is_alive())

    def test_wrong_provider_session_and_target_shape_errors(self):
        with self.assertRaises(ActionError) as caught:
            self.invoke("browser.goto", {"url": "page.html"}, ctx=context(self.artifacts))
        self.assertEqual(caught.exception.category, "environment")
        with self.assertRaises(ExecutionError):
            self.invoke("browser.click", {"selector": "#a", "role": "button"})
        with self.assertRaises(ActionError) as caught:
            self.invoke("browser.goto", {"url": "relative.html"}, ctx=context(
                self.artifacts, session=SimpleNamespace(base_url=None, console_snapshot=lambda: {}, goto=lambda *a, **k: {})
            ))
        self.assertEqual(caught.exception.category, "environment")
        self.assertIn("base_url", str(caught.exception))

    def test_console_actions_and_assert_clean(self):
        self.page.title_value = "Console"
        self.invoke("browser.goto", {"url": "/"})
        self.page.emit_console("log", "started")
        self.page.emit_console("error", "boom")
        self.page.emit_console("error", "second")
        console = self.invoke("browser.console", {"level": "error", "limit": 1})
        self.assertEqual(console["entries"][-1]["text"], "second")
        self.assertEqual(console["consoleErrors"], 2)
        self.assertEqual(console["pageErrors"], 0)
        self.assertEqual(console["allTotal"], 3)

        with self.assertRaises(AssertionFailure) as caught:
            self.invoke("browser.assert_clean", {})
        self.assertIn("console errors 2", str(caught.exception))
        passed = self.invoke("browser.assert_clean", {"max_console_errors": 2})
        self.assertEqual(passed["consoleErrors"], 2)
        log_path = Path(passed["console"])
        self.assertTrue(log_path.is_file())
        self.assertIn("boom", log_path.read_text(encoding="utf-8"))

        self.page.emit_page_error("uncaught failure")
        with self.assertRaises(AssertionFailure) as caught:
            self.invoke("browser.assert_clean", {
                "max_console_errors": 2, "max_page_errors": 0,
            })
        self.assertIn("page errors 1", str(caught.exception))
        self.page.emit_crash()
        self.assertEqual(self.invoke("browser.console", {})["pageErrors"], 2)

    def test_console_log_redacts_sensitive_text(self):
        self.page.emit_console("error", "password=secret-value")
        ctx = ActionContext(
            session=self.session,
            flow_id="browser.test",
            pointer="/steps/0",
            trace=TraceWriter(),
            artifacts=self.artifacts,
            redactor=Redactor(),
        )
        result = self.invoke("browser.assert_clean", {"max_console_errors": 1}, ctx=ctx)
        content = Path(result["console"]).read_text(encoding="utf-8")
        self.assertIn("[REDACTED]", content)
        self.assertNotIn("secret-value", content)

    def test_playwright_timeout_is_assertion_failure_and_cancel_is_timeout(self):
        with self.assertRaises(AssertionFailure) as caught:
            self.invoke("browser.wait_for", {
                "selector": "#missing", "timeout_s": 0.05,
            })
        self.assertIn("timed out", str(caught.exception))

        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(ActionTimeout) as cancelled:
            self.invoke(
                "browser.goto",
                {"url": "page.html"},
                ctx=context(self.artifacts, session=self.session, cancel=cancel),
            )
        self.assertEqual(cancelled.exception.category, "timeout")

        expired = time.monotonic() - 1.0
        with self.assertRaises(ActionTimeout):
            self.invoke(
                "browser.goto",
                {"url": "page.html"},
                ctx=context(self.artifacts, session=self.session, deadline=expired),
            )

    def test_failure_capture_redacts_and_writes_screenshot(self):
        self.page.title_value = "Failure Page"
        self.invoke("browser.goto", {"url": "/"})
        self.page.emit_console("error", "password=secret-token")
        self.page.emit_page_error("uncaught boom")
        failure = SimpleNamespace(
            artifacts=self.artifacts,
            redactor=Redactor(),
            max_log_bytes=4096,
        )
        captured = self.provider.capture_failure(self.session, failure)
        self.assertEqual(captured["provider"], "browser")
        self.assertEqual(captured["url"], "http://127.0.0.1:8000/")
        self.assertEqual(captured["title"], "Failure Page")
        self.assertEqual(captured["screenshot"], "failure.png")
        self.assertEqual(captured["details"], "failure.json")
        self.assertEqual(captured["console_errors"], 1)
        self.assertEqual(captured["page_errors"], 1)
        self.assertTrue((self.artifacts / "failure.png").is_file())
        details = (self.artifacts / "failure.json").read_text(encoding="utf-8")
        self.assertIn("[REDACTED]", details)
        self.assertNotIn("secret-token", details)
        self.assertIn("uncaught boom", details)

    def test_abort_stops_session_and_close_is_idempotent(self):
        self.provider.abort(self.session, "step timeout")
        outcome = self.provider.close(self.session)
        self.assertTrue(outcome.clean, outcome.notes)
        self.assertTrue(self.state.browsers[0].closed)
        captured = self.provider.capture_failure(
            self.session, SimpleNamespace(artifacts=self.artifacts, redactor=Redactor())
        )
        self.assertEqual(captured["provider"], "browser")
        self.assertNotIn("screenshot", captured)
        self.assertIs(self.provider.close(self.session).clean, True)

    def test_target_exact_and_name_validation(self):
        self.page.elements[("label", "Name", True)] = {}
        target = self.invoke("browser.click", {
            "label": "Name", "exact": True,
        })
        self.assertEqual(target["target"]["exact"], True)
        with self.assertRaises(ActionError):
            self.invoke("browser.click", {"selector": "#x", "name": "Name"})
        with self.assertRaises(ActionError):
            self.invoke("browser.click", {"role": "button", "exact": True})
        with self.assertRaises(ActionError):
            self.invoke("browser.click", {"selector": "#x", "exact": True})


class BrowserFlowRunnerTests(unittest.TestCase):
    def setUp(self):
        from flowwright.runner import FlowRunner

        self.FlowRunner = FlowRunner
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.artifacts = Path(self.directory.name) / "run"
        self.artifacts.mkdir()
        self.state = FakePlaywrightState()
        self.sync = FakeSyncFactory(self.state)
        self.patcher = mock.patch.object(
            playwright_driver, "load_sync_playwright", return_value=self.sync
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.provider = BrowserProvider()
        self.registry = create_registry()
        self.state.on_page = lambda page: page.elements.update({
            ("selector", "#name"): {},
            ("role", "button", "Save", False): {},
            ("selector", "#out"): {"text": "saved"},
        })

    def flow(self, steps):
        return {
            "schema": "flowwright.flow/v1",
            "id": "browser.flow",
            "run": {
                "provider": "browser",
                "target": {
                    "browser": "chromium",
                    "headless": True,
                    "base_url": "http://127.0.0.1:8000/",
                    "timeout_s": 1.0,
                },
            },
            "steps": steps,
        }

    def test_flow_runner_uses_browser_provider_and_closes_cleanly(self):
        result = self.FlowRunner(
            self.registry, {"browser": self.provider}, artifacts=self.artifacts
        ).run(self.flow([
            {
                "call": "browser.goto",
                "args": {"url": "/"},
                "description": "Open the app page",
            },
            {
                "call": "browser.fill",
                "args": {"selector": "#name", "value": "Ada"},
                "description": "Type the name",
            },
            {
                "call": "browser.click",
                "args": {"role": "button", "name": "Save"},
                "description": "Click save",
            },
            {
                "call": "browser.text",
                "args": {"selector": "#out"},
                "bind": "output",
                "description": "Read the output",
                "assert": {"value": "${output.text}", "eq": "saved"},
            },
        ]))
        self.assertTrue(result.passed, result.error)
        self.assertTrue(result.trace)
        self.assertTrue(self.state.browsers[0].closed)
        self.assertEqual(self.state.stop_calls, 1)
        self.assertEqual(len(self.state.pages[0].threads), 1)

    def test_flow_runner_step_screenshot_uses_provider_hook(self):
        result = self.FlowRunner(
            self.registry, {"browser": self.provider}, artifacts=self.artifacts
        ).run(self.flow([
            {
                "id": "land",
                "call": "browser.goto",
                "args": {"url": "/"},
                "description": "Open the app page",
                "screenshot": {"name": "landed", "label": "Landed on the page"},
            },
        ]))
        self.assertTrue(result.passed, result.error)
        shot_path = self.artifacts / "landed.png"
        self.assertTrue(shot_path.is_file())
        artifacts = [event.detail for event in result.trace if event.kind == "artifact"]
        self.assertEqual(len(artifacts), 1)
        self.assertEqual(artifacts[0]["name"], "landed")
        self.assertEqual(artifacts[0]["path"], "landed.png")
        self.assertEqual(artifacts[0]["label"], "Landed on the page")
        self.assertEqual(artifacts[0]["pointer"], "/steps/0/screenshot")
        self.assertEqual(artifacts[0]["step_id"], "land")
        shots = [event.detail for event in result.trace if event.kind == "screenshot"]
        self.assertEqual(len(shots), 1)
        self.assertEqual(shots[0]["outcome"], "success")
        self.assertEqual(shots[0]["width"], 4)
        self.assertEqual(shots[0]["height"], 3)

    def test_flow_runner_captures_browser_failure_evidence(self):
        self.state.on_page = lambda page: setattr(
            page, "on_goto", lambda _url: page.emit_console("error", "expected fail")
        )
        result = self.FlowRunner(
            self.registry, {"browser": self.provider}, artifacts=self.artifacts
        ).run(self.flow([
            {
                "call": "browser.goto",
                "args": {"url": "/"},
                "description": "Open the page before asserting cleanliness",
            },
            {
                "call": "browser.assert_clean",
                "args": {},
                "description": "Assert no console errors",
            },
        ]))
        self.assertFalse(result.passed)
        self.assertEqual(result.error_category, "assertion")
        self.assertIsNotNone(result.failure_capture)
        self.assertEqual(result.failure_capture["provider"], "browser")
        self.assertEqual(result.failure_capture["screenshot"], "failure.png")
        self.assertTrue((self.artifacts / "failure.png").is_file())
        self.assertTrue((self.artifacts / "failure.json").is_file())
        self.assertTrue(self.state.browsers[0].closed)


class BrowserConnectTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.artifacts = Path(self.directory.name)
        self.state = FakePlaywrightState()
        self.sync = FakeSyncFactory(self.state)
        self.patcher = mock.patch.object(
            playwright_driver, "load_sync_playwright", return_value=self.sync
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.provider = BrowserProvider()
        self.registry = create_registry()

    def test_connect_over_cdp_attaches_existing_page_and_does_not_close_it(self):
        existing = FakePage(self.state.png, "app-page")
        existing.url = "http://app.local/"
        existing.title_value = "App"
        self.state.cdp_existing_page = existing
        run = {
            "provider": "browser",
            "target": {
                "connect_over_cdp": "http://127.0.0.1:9222",
                "existing_page": True,
                "timeout_s": 2.0,
                "startup_timeout_s": 2.0,
            },
        }
        self.provider.setup(run)
        session = self.provider.open(run)
        self.assertEqual(self.state.cdp_calls, [("http://127.0.0.1:9222", 2000)])
        info = self.registry.invoke(
            context(self.artifacts, session=session), "browser.page_info", {}
        )
        self.assertEqual(info, {"url": "http://app.local/", "title": "App"})
        self.assertEqual(self.state.contexts, [])
        outcome = self.provider.close(session)
        self.assertTrue(outcome.clean, outcome.notes)
        self.assertTrue(self.state.browsers[0].closed)
        self.assertFalse(existing.closed)
        self.assertFalse(session._worker._thread.is_alive())

    def test_connect_without_existing_page_creates_owned_page(self):
        self.state.cdp_existing_page = None
        run = {
            "provider": "browser",
            "target": {"connect_over_cdp": "http://127.0.0.1:9222", "existing_page": False},
        }
        self.provider.setup(run)
        session = self.provider.open(run)
        self.assertEqual(len(self.state.contexts), 1)
        page = self.state.pages[0]
        outcome = self.provider.close(session)
        self.assertTrue(outcome.clean, outcome.notes)
        self.assertTrue(page.closed)
        self.assertTrue(self.state.contexts[0].closed)


LIVE = os.environ.get("FLOWWRIGHT_PLAYWRIGHT_LIVE") == "1"


@unittest.skipUnless(LIVE, "set FLOWWRIGHT_PLAYWRIGHT_LIVE=1 with Playwright installed")
class PlaywrightLiveTests(unittest.TestCase):
    def test_launch_navigate_fill_click_text_screenshot_and_clean(self):
        html = (
            "<!doctype html><html><body>"
            "<input id='name' aria-label='Name'/>"
            "<button id='greet' onclick=\"document.querySelector('#out').textContent="
            "'Hello '+document.querySelector('#name').value\">Greet</button>"
            "<div id='out'></div></body></html>"
        ).encode("utf-8")

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)

            def log_message(self, _format, *_args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        port = server.server_address[1]
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        artifacts = Path(directory.name)
        provider = BrowserProvider()
        run = {
            "provider": "browser",
            "target": {
                "browser": "chromium",
                "headless": True,
                "base_url": f"http://127.0.0.1:{port}/",
                "viewport": {"width": 500, "height": 320},
                "timeout_s": 10.0,
            },
        }
        provider.setup(run)
        session = provider.open(run)
        try:
            registry = create_registry()
            ctx = context(artifacts, session=session)
            registry.invoke(ctx, "browser.goto", {"url": "/", "wait_until": "load"})
            registry.invoke(ctx, "browser.wait_for", {"selector": "#name", "state": "visible"})
            registry.invoke(ctx, "browser.fill", {"selector": "#name", "value": "Ada"})
            registry.invoke(ctx, "browser.click", {"role": "button", "name": "Greet"})
            text = registry.invoke(ctx, "browser.text", {"selector": "#out"})
            self.assertEqual(text["text"], "Hello Ada")
            shot = registry.invoke(ctx, "browser.screenshot", {"path": "live.png"})
            self.assertTrue((artifacts / "live.png").is_file())
            self.assertEqual((shot["width"], shot["height"]), (500, 320))
            clean = registry.invoke(ctx, "browser.assert_clean", {})
            self.assertEqual(clean["consoleErrors"], 0)
            outcome = provider.close(session)
            self.assertTrue(outcome.clean, outcome.notes)
        finally:
            provider.close(session)


if __name__ == "__main__":
    unittest.main()
