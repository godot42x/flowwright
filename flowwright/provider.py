"""The provider-owned session lifecycle.

A runner never starts a session itself: it asks the provider selected by the Flow's
`run.provider` to build, set up, open and close. Providers may also implement the optional
`capture_failure` hook to write evidence while the failed session is still open, and the
optional `abort` hook to stop a timed-out or cancelled session before close. Providers
that drive real-time systems may implement the optional `clock` hook to expose a
monotonic provider/game clock for `wait` timeouts.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any, Mapping, Protocol

from .redaction import Redactor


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


class Provider(Protocol):
    def build(self, run: Mapping[str, Any]) -> None: ...

    def setup(self, run: Mapping[str, Any]) -> None: ...

    def open(self, run: Mapping[str, Any]) -> Any: ...

    def close(self, session: Any) -> CloseOutcome: ...


class BaseProvider:
    """No-op defaults for tests and providers that do not need a phase."""

    capabilities: frozenset[str] = frozenset()

    def build(self, run: Mapping[str, Any]) -> None:
        pass

    def setup(self, run: Mapping[str, Any]) -> None:
        pass

    def open(self, run: Mapping[str, Any]) -> Any:
        return object()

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
