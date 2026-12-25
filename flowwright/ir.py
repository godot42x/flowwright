"""Canonical Step IR: node kinds, stable ids and runner-level modifiers.

A step is a tagged object: ``kind`` names the node payload key (``call``, ``if``, ...),
``id`` optionally anchors the node in traces, failure contexts and evidence, and
modifiers (``assert``, ``retry``, ``timeout_s``, ``context``, ``evidence``,
``screenshot``) are runner-level semantics available to nodes without requiring
provider support.

Legacy 0.3 Flows without ``kind`` remain readable: the kind is inferred from the single
present payload key and ``fmt`` writes the canonical form with an explicit ``kind``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any

NODE_KINDS = (
    "call",
    "select",
    "if",
    "foreach",
    "parallel",
    "call_flow",
    "wait",
    "let",
    "expect",
    "await",
)
COMMON_MODIFIER_KEYS = ("assert", "retry", "timeout_s")
STEP_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def kinds_present(step: Mapping[str, Any]) -> list[str]:
    return [key for key in NODE_KINDS if key in step]


def step_kind(step: Mapping[str, Any]) -> str | None:
    """Return the node kind, or ``None`` when the step is malformed or ambiguous."""
    declared = step.get("kind")
    present = kinds_present(step)
    if declared is not None:
        if not isinstance(declared, str) or declared not in NODE_KINDS:
            return None
        if present != [declared]:
            return None
        return declared
    return present[0] if len(present) == 1 else None


def kind_problem(step: Mapping[str, Any]) -> str | None:
    """Return a human-readable problem with the step's kind tag, or ``None``."""
    declared = step.get("kind")
    present = kinds_present(step)
    if declared is not None:
        if not isinstance(declared, str) or declared not in NODE_KINDS:
            return f"unknown step kind {declared!r}"
        if present != [declared]:
            return (
                f"step kind {declared!r} must carry exactly the {declared!r} payload, "
                f"found {present or 'none'}"
            )
        return None
    if len(present) != 1:
        return (
            f"step must have exactly one node kind ({', '.join(NODE_KINDS)}), "
            f"found {present or 'none'}"
        )
    return None


def step_id(step: Mapping[str, Any]) -> str | None:
    value = step.get("id")
    if isinstance(value, str) and STEP_ID_PATTERN.fullmatch(value):
        return value
    return None


def id_problem(step: Mapping[str, Any]) -> str | None:
    if "id" not in step:
        return None
    value = step.get("id")
    if not isinstance(value, str) or not STEP_ID_PATTERN.fullmatch(value):
        return f"invalid step id {value!r}; expected {STEP_ID_PATTERN.pattern}"
    return None


def iter_step_pairs(
    steps: Any, pointer: str = "/steps"
) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """Yield (pointer, step) for every node, including branches and nested bodies."""
    if not isinstance(steps, list):
        return
    for index, step in enumerate(steps):
        if not isinstance(step, Mapping):
            continue
        step_pointer = f"{pointer}/{index}"
        yield step_pointer, step
        for key in ("then", "else", "steps", "finally"):
            if isinstance(step.get(key), list):
                yield from iter_step_pairs(step[key], f"{step_pointer}/{key}")
        parallel = step.get("parallel")
        if isinstance(parallel, Mapping) and isinstance(parallel.get("branches"), list):
            for branch_index, branch in enumerate(parallel["branches"]):
                if isinstance(branch, Mapping):
                    inner = branch.get("steps")
                    yield from iter_step_pairs(
                        inner,
                        f"{step_pointer}/parallel/branches/{branch_index}/steps",
                    )
                else:
                    yield from iter_step_pairs(
                        branch, f"{step_pointer}/parallel/branches/{branch_index}"
                    )


def flow_step_pairs(document: Mapping[str, Any]) -> Iterator[tuple[str, Mapping[str, Any]]]:
    yield from iter_step_pairs(document.get("steps", []), "/steps")
    yield from iter_step_pairs(document.get("finally", []), "/finally")


def canonical_step(step: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy of *step* with an explicit ``kind`` when one can be inferred."""
    if "kind" in step:
        return dict(step)
    kind = step_kind(step)
    if kind is None:
        return dict(step)
    result = dict(step)
    result["kind"] = kind
    return result


def output_pairs(value: Any, label: str) -> list[tuple[str, str]]:
    """Normalize an outputs mapping to ``[(from, to), ...]``.

    Canonical form is a list of ``{"from": ..., "to": ...}`` records; the legacy
    object form ``{"childOutput": "parentBinding"}`` is accepted for compatibility.
    """
    if value is None:
        return []
    if isinstance(value, Mapping):
        pairs: list[tuple[str, str]] = []
        for from_name, to_name in value.items():
            if not isinstance(from_name, str) or not from_name:
                raise ValueError(f"{label}: output source names must be non-empty strings")
            if not isinstance(to_name, str) or not to_name:
                raise ValueError(f"{label}: output binding names must be non-empty strings")
            pairs.append((from_name, to_name))
        return pairs
    if isinstance(value, list):
        pairs = []
        for index, entry in enumerate(value):
            if not isinstance(entry, Mapping):
                raise ValueError(f"{label}/{index}: output mapping must be an object")
            if set(entry) != {"from", "to"}:
                raise ValueError(
                    f"{label}/{index}: output mapping needs exactly 'from' and 'to'"
                )
            from_name = entry["from"]
            to_name = entry["to"]
            if not isinstance(from_name, str) or not from_name:
                raise ValueError(f"{label}/{index}/from: must be a non-empty string")
            if not isinstance(to_name, str) or not to_name:
                raise ValueError(f"{label}/{index}/to: must be a non-empty string")
            pairs.append((from_name, to_name))
        return pairs
    raise ValueError(f"{label}: must be an object mapping or a list of outputs")

