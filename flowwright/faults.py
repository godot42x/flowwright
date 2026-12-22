"""Deterministic Action faults for exercising retry, classification and evidence.

A fault is declared per Action occurrence: `name=category@attempt`. The registry wraps a
real one and fails exactly that call, so a Flow's retry/backoff and the runner's exit
classification can be tested without a flaky engine. It is a test tool, not a runtime
policy: the CLI exposes it only through explicit `--fault` flags.
"""

from __future__ import annotations

import dataclasses
from typing import Any, Mapping

from .actions import ActionContext, ActionRegistry, ActionSpec
from .errors import ActionError, UsageError


@dataclasses.dataclass(frozen=True)
class FaultRule:
    action: str
    category: str
    attempt: int = 1


def parse_fault(text: str) -> FaultRule:
    if "=" not in text:
        raise UsageError(f"--fault expects ACTION=CATEGORY[@ATTEMPT], got {text!r}")
    action, spec = text.split("=", 1)
    action = action.strip()
    attempt = 1
    if "@" in spec:
        spec, raw_attempt = spec.rsplit("@", 1)
        try:
            attempt = int(raw_attempt)
        except ValueError as error:
            raise UsageError(f"--fault attempt must be an integer, got {raw_attempt!r}") from error
    category = spec.strip()
    if not action:
        raise UsageError(f"--fault is missing an Action name: {text!r}")
    if category not in ActionError.CATEGORIES:
        raise UsageError(
            f"--fault category must be one of {list(ActionError.CATEGORIES)}, got {category!r}"
        )
    if attempt < 1:
        raise UsageError("--fault attempt is 1-based and must be positive")
    return FaultRule(action, category, attempt)


class FaultRegistry:
    """A registry proxy that raises on selected per-Action occurrences."""

    def __init__(self, inner: ActionRegistry, rules: list[FaultRule]) -> None:
        self.inner = inner
        self.rules = list(rules)
        self.counts: dict[str, int] = {}

    def get(self, name: str) -> ActionSpec | None:
        return self.inner.get(name)

    def snapshot(self, registry_version: str | None = None) -> dict[str, Any]:
        return self.inner.snapshot(registry_version)

    def names(self) -> tuple[str, ...]:
        return self.inner.names()

    def finish(self) -> None:
        self.inner.finish()

    def invoke(self, context: ActionContext, name: str, args: Mapping[str, Any]) -> Any:
        count = self.counts.get(name, 0) + 1
        self.counts[name] = count
        for rule in self.rules:
            if rule.action == name and rule.attempt == count:
                raise ActionError(
                    rule.category,
                    f"{context.pointer}: injected {rule.category} fault on {name} "
                    f"occurrence {count}",
                )
        return self.inner.invoke(context, name, args)
