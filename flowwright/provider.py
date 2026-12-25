"""The provider-owned session lifecycle.

A runner never starts a session itself: it asks the provider selected by the Flow's
`run.provider` to build, set up, open and close. Providers may also implement the optional
`capture_failure` hook to write evidence while the failed session is still open, the
optional `capture_screenshot` hook for step-level screenshots, and the
optional `abort` hook to stop a timed-out or cancelled session before close. Providers
that keep hosts warm across Flows may implement the optional `prepare` hook (run after
open, before the first Flow step) and `session_report` hook (recorded in trace/outcome).
Providers that drive real-time systems may implement the optional `clock` hook to expose
a monotonic provider/game clock for `wait` timeouts.
"""

from __future__ import annotations

import dataclasses
import threading
from pathlib import Path
from typing import Any, Mapping, Protocol

from .redaction import Redactor


@dataclasses.dataclass(frozen=True)
class EventRequest:
    """One ``await`` request passed to a provider that opts into event sources.

    Providers that set ``supports_events = True`` implement ``await_event`` and return
    the matching event payload (any JSON value). Returning ``None`` or raising
    ``AssertionFailure`` signals timeout. ``filter`` is already interpolated from the
    Flow expression environment; providers may use it to select events or the runner
    may rely on the provider matching the next matching event.
    """

    event: str
    filter: Mapping[str, Any] | None = None
    timeout_s: float = 0.0
    deadline: float | None = None
    cancel: threading.Event | None = None
    flow_id: str = ""
    pointer: str = ""
    step_id: str | None = None


@dataclasses.dataclass(frozen=True)
class EvidenceRequest:
    """One declarative ``evidence`` capture handed to an optional provider hook."""

    name: str
    label: str
    role: str
    status: str
    flow_id: str
    pointer: str
    context: str | None = None
    step_id: str | None = None
    state: Mapping[str, Any] = dataclasses.field(default_factory=dict)
    artifacts: Path | None = None


@dataclasses.dataclass(frozen=True)
class ScreenshotRequest:
    """One step-level ``screenshot`` capture handed to an optional provider hook.

    ``path`` is an absolute target file inside the run artifacts directory. ``when`` is
    the matched step outcome (``success`` or ``failure``) that triggered the capture.
    Providers that set ``supports_screenshots = True`` write the image there (PNG by
    default) and may return a mapping with extra metadata such as ``width``/``height``,
    a path inside the artifacts directory, raw PNG bytes, or ``None``.
    """

    name: str
    label: str
    role: str
    when: str
    flow_id: str
    pointer: str
    path: Path
    context: str | None = None
    step_id: str | None = None
    full_page: bool = False
    artifacts: Path | None = None


@dataclasses.dataclass(frozen=True)
class CloseOutcome:
    clean: bool
    reason: str = ""
    notes: str = ""


@dataclasses.dataclass(frozen=True)
class FailureContext:
    """What went wrong after the provider opened, for optional failure capture.

    ``pointer``/``context``/``action``/``args``/``last_result`` describe the last
    Action reached before failure (or the failed step when no Action ran). ``args`` and
    ``last_result`` are redacted and bounded by the runner.
    """

    flow_id: str
    error: str
    error_category: str | None
    exit_code: int
    artifacts: Path | None = None
    redactor: Redactor | None = None
    max_log_bytes: int | None = None
    pointer: str = ""
    context: str | None = None
    action: str | None = None
    args: Mapping[str, Any] | None = None
    last_result: Any = None
    step_id: str | None = None


class Provider(Protocol):
    def build(self, run: Mapping[str, Any]) -> None: ...

    def setup(self, run: Mapping[str, Any]) -> None: ...

    def open(self, run: Mapping[str, Any]) -> Any: ...

    def close(self, session: Any) -> CloseOutcome: ...


class BaseProvider:
    """No-op defaults for tests and providers that do not need a phase."""

    capabilities: frozenset[str] = frozenset()
    supports_events: bool = False
    supports_evidence: bool = False
    supports_screenshots: bool = False

    def build(self, run: Mapping[str, Any]) -> None:
        pass

    def setup(self, run: Mapping[str, Any]) -> None:
        pass

    def open(self, run: Mapping[str, Any]) -> Any:
        return object()

    def prepare(self, session: Any, run: Mapping[str, Any]) -> None:
        """Optional hook to reset an opened session before the first Flow step.

        Called once per opened session, after ``open`` and before any step or
        ``finally`` block executes. Providers that keep a host warm across Flows use
        this to bring an adopted host back to a known starting state; raising from the
        hook fails the run without executing Flow steps. The default is a no-op.
        """

    def session_report(self, session: Any) -> Mapping[str, Any] | None:
        """Optional session metadata recorded in the run trace and context outcome.

        Providers report whether the session was reused or launched, its endpoint,
        pid, ownership, keep-alive state and idle deadline. The default returns None.
        """
        return None

    def close(self, session: Any) -> CloseOutcome:
        return CloseOutcome(True)

    def capture_failure(
        self, session: Any, failure: FailureContext
    ) -> Mapping[str, Any] | None:
        """Optional hook to write failure evidence before cleanup; no-op by default."""
        return None

    def abort(self, session: Any, reason: str) -> None:
        """Optional hook to stop a timed-out session before close; no-op by default."""

    def clock(self, session: Any) -> float | None:
        """Optional monotonic provider/game clock in seconds; None means unsupported."""
        return None

    def await_event(self, session: Any, request: EventRequest) -> Any:
        """Optional event-source hook used by ``await`` nodes.

        Providers opt in by setting ``supports_events = True`` and overriding this
        method. Providers without event sources remain valid; Flows can configure a
        polling ``fallback`` instead.
        """
        raise AssertionError("await_event must be overridden when supports_events is True")

    def capture_evidence(
        self, session: Any, request: EvidenceRequest
    ) -> Mapping[str, Any] | None:
        """Optional hook for ``evidence`` entries that set ``provider: true``.

        Providers opt in by setting ``supports_evidence = True`` and overriding this
        method. The returned mapping is recorded under ``provider`` in the state
        document; providers that only need runner-level state capture remain valid.
        """
        raise AssertionError(
            "capture_evidence must be overridden when supports_evidence is True"
        )

    def capture_screenshot(self, session: Any, request: ScreenshotRequest) -> Any:
        """Optional hook for step-level ``screenshot`` modifiers.

        Providers opt in by setting ``supports_screenshots = True`` and overriding this
        method. Write the image to ``request.path`` (or return bytes) and optionally
        return a mapping with extra metadata. Runs without screenshots stay valid.
        """
        raise AssertionError(
            "capture_screenshot must be overridden when supports_screenshots is True"
        )

    def check_requirement(
        self, requirement: str, run: Mapping[str, Any]
    ) -> str | None:
        """Return None when a Flow requirement is met, or a reason it is not.

        Providers with dynamic checks override this; the default checks the class-level
        `capabilities` set. False/strings from overrides mean unmet.
        """
        if requirement in self.capabilities:
            return None
        return f"provider does not declare capability {requirement!r}"
