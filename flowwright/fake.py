"""Fake provider and Actions for Step 2 executor tests.

They are generic framework test doubles: no engine, no I/O, no project knowledge.
"""

from __future__ import annotations

import os
import time
from typing import Any, Mapping

from .actions import ActionContext, ActionRegistry
from .errors import ActionError
from .provider import BaseProvider, CloseOutcome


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
    ) -> None:
        self.close_clean = close_clean
        self.supports_events = supports_events
        self.supports_evidence = supports_evidence
        self.events: list[Any] = list(events or [])
        self.event_requests: list[Any] = []
        self.evidence_requests: list[Any] = []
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
        self.register("fake.echo", self._echo)
        self.register("fake.list", self._list)
        self.register("fake.add", self._add)
        self.register("fake.record", self._record)
        self.register("fake.fail", self._fail)
        self.register("fake.flaky", self._flaky)
        self.register("fake.sleep", self._sleep)
        self.register("fake.env", self._env)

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
