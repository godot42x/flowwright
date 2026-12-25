"""Fake provider and Actions for Step 2 executor tests.

They are generic framework test doubles: no engine, no I/O, no project knowledge.
"""

from __future__ import annotations

import base64
import os
import time
from typing import Any, Mapping

from .actions import ActionContext, ActionRegistry
from .errors import ActionError
from .provider import BaseProvider, CloseOutcome

_FAKE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAEElEQVR4nGP4H6ABRAwQCgAsbgXdBmoXvwAAAABJRU5ErkJggg=="
)


class FakeSession:
    def __init__(self, identifier: int) -> None:
        self.identifier = identifier
        self.closed = False


class FakeProvider(BaseProvider):
    capabilities = frozenset({"fake"})

    def __init__(
        self,
        close_clean: bool = True,
        *,
        supports_events: bool = False,
        events: list[Any] | None = None,
        supports_evidence: bool = False,
        supports_screenshots: bool = False,
    ) -> None:
        self.close_clean = close_clean
        self.supports_events = supports_events
        self.supports_evidence = supports_evidence
        self.supports_screenshots = supports_screenshots
        self.events: list[Any] = list(events or [])
        self.event_requests: list[Any] = []
        self.evidence_requests: list[Any] = []
        self.screenshot_requests: list[Any] = []
        self.calls: list[str] = []
        self.session: FakeSession | None = None
        self._next_session = 1

    def await_event(self, session: Any, request: Any) -> Any:
        self.event_requests.append(request)
        if not self.events:
            return None
        return self.events.pop(0)

    def capture_evidence(self, session: Any, request: Any) -> Any:
        self.evidence_requests.append(request)
        return {"fake_provider": request.name}

    def capture_screenshot(self, session: Any, request: Any) -> Any:
        self.screenshot_requests.append(request)
        request.path.parent.mkdir(parents=True, exist_ok=True)
        request.path.write_bytes(_FAKE_PNG)
        return {"width": 2, "height": 2}

    def build(self, run: Mapping[str, Any]) -> None:
        self.calls.append("build")

    def setup(self, run: Mapping[str, Any]) -> None:
        self.calls.append("setup")

    def open(self, run: Mapping[str, Any]) -> FakeSession:
        self.calls.append("open")
        self.session = FakeSession(self._next_session)
        self._next_session += 1
        return self.session

    def close(self, session: FakeSession) -> CloseOutcome:
        self.calls.append("close")
        session.closed = True
        if self.close_clean:
            return CloseOutcome(True)
        return CloseOutcome(False, "fake provider refused a clean close")


class FakeActionRegistry(ActionRegistry):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[Any] = []
        self._flaky_counts: dict[str, int] = {}
        self.register("fake.echo", self._echo, description="Return args.value unchanged for runner assertions.")
        self.register("fake.list", self._list, description="Return args.items (or an empty list).")
        self.register("fake.add", self._add, description="Add numeric args.a and args.b.")
        self.register("fake.record", self._record, description="Record args.value in the fake registry and return it.")
        self.register("fake.fail", self._fail, description="Raise an ActionError with args.category and args.message.")
        self.register("fake.flaky", self._flaky, description="Fail the first args.failures calls, then return args.value.")
        self.register("fake.sleep", self._sleep, description="Sleep for args.seconds without blocking fake semantics.")
        self.register("fake.env", self._env, description="Read an environment variable named by args.name.")

    def _echo(self, _context: ActionContext, args: dict[str, Any]) -> Any:
        return args.get("value")

    def _list(self, _context: ActionContext, args: dict[str, Any]) -> Any:
        return args.get("items", [])

    def _add(self, _context: ActionContext, args: dict[str, Any]) -> Any:
        return args.get("a", 0) + args.get("b", 0)

    def _record(self, _context: ActionContext, args: dict[str, Any]) -> Any:
        value = args.get("value")
        self.records.append(value)
        return value

    def _fail(self, _context: ActionContext, args: dict[str, Any]) -> Any:
        category = args.get("category", "assertion")
        raise ActionError(category, args.get("message", "fake failure"))

    def _flaky(self, _context: ActionContext, args: dict[str, Any]) -> Any:
        key = str(args.get("key", "default"))
        count = self._flaky_counts.get(key, 0) + 1
        self._flaky_counts[key] = count
        failures = int(args.get("failures", 0))
        if count <= failures:
            raise ActionError(args.get("category", "assertion"), args.get("message", "not yet"))
        return args.get("value")

    def _sleep(self, _context: ActionContext, args: dict[str, Any]) -> Any:
        time.sleep(float(args.get("seconds", 0)))
        return args.get("value")

    def _env(self, _context: ActionContext, args: dict[str, Any]) -> Any:
        return os.environ.get(str(args.get("name", "")))
