"""Canonical Flow source: JSON and YAML share one key order and format check."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from . import source

ROOT_ORDER = ("schema", "id", "title", "description", "suite", "tags", "run", "inputs", "outputs", "steps", "finally")
RUN_ORDER = ("provider", "target", "contexts", "default_context", "timeout_s", "covers", "requirements")
STEP_ORDER = (
    "description",
    "timeout_s",
    "call",
    "context",
    "select",
    "if",
    "foreach",
    "parallel",
    "call_flow",
    "wait",
    "args",
    "as",
    "max_iterations",
    "then",
    "else",
    "steps",
    "inputs",
    "outputs",
    "bind",
    "assert",
    "retry",
)
SELECT_ORDER = ("from", "expand", "where", "limit")
ASSERT_ORDER = ("value", "eq", "ne", "lt", "le", "gt", "ge", "contains", "regex", "in_range", "one_of", "message", "soft")
RETRY_ORDER = ("attempts", "timeout_s", "backoff_ms", "on", "when")
PARALLEL_ORDER = ("branches", "max_concurrency")
WAIT_ORDER = (
    "call",
    "args",
    "bind",
    "until",
    "timeout_s",
    "poll_ms",
    "max_backoff_ms",
    "jitter",
    "clock",
    "message",
)
CONTEXT_ORDER = ("provider", "target", "requirements")

ORDER = {
    "root": ROOT_ORDER,
    "run": RUN_ORDER,
    "context": CONTEXT_ORDER,
    "step": STEP_ORDER,
    "select": SELECT_ORDER,
    "assert": ASSERT_ORDER,
    "retry": RETRY_ORDER,
    "parallel": PARALLEL_ORDER,
    "wait": WAIT_ORDER,
    "free": (),
}


def _child_context(context: str, key: str, value: Any) -> str:
    if context == "root":
        if key == "run":
            return "run"
        if key in ("inputs", "outputs"):
            return "free"
        if key in ("steps", "finally"):
            return "step-list"
    elif context == "run":
        if key == "contexts":
            return "contexts"
        if key in ("target", "covers", "requirements"):
            return "free"
    elif context == "step":
        if key in ("args", "inputs", "outputs"):
            return "free"
        if key == "select":
            return "select"
        if key == "assert":
            return "assert"
        if key == "retry":
            return "retry"
        if key == "parallel":
            return "parallel"
        if key == "wait":
            return "wait"
        if key in ("then", "else", "steps"):
            return "step-list"
    elif context == "select":
        return "free"
    elif context == "assert":
        if key in ("in_range", "one_of"):
            return "free"
    elif context == "retry":
        return "free"
    elif context == "parallel":
        if key == "branches":
            return "branch-list"
        return "free"
    elif context == "wait":
        if key == "args":
            return "free"
        return "free"
    elif context == "context":
        if key == "target":
            return "free"
        if key == "requirements":
            return "free"
    return "free"


def _canonical(value: Any, context: str) -> Any:
    if isinstance(value, dict):
        if context == "contexts":
            return {
                name: _canonical(entry, "context")
                for name, entry in value.items()
            }
        order = ORDER[context]
        known = [key for key in order if key in value]
        rest = sorted(key for key in value if key not in order)
        return {
            key: _canonical(value[key], _child_context(context, key, value[key]))
            for key in (*known, *rest)
        }
    if isinstance(value, list):
        if context == "step-list":
            return [_canonical(item, "step") for item in value]
        if context == "branch-list":
            return [_canonical(item, "step-list") for item in value]
        return [_canonical(item, "free") for item in value]
    return value


def canonical_object(document: Any) -> Any:
    """Canonical key order without serializing; used by the evidence hash."""
    return _canonical(document, "root")


def _represent_yaml_str(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


class _FlowYamlDumper(yaml.SafeDumper):
    def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
        return super().increase_indent(flow, False)


_FlowYamlDumper.add_representer(str, _represent_yaml_str)


def serialize_document(document: Any, source_format: str = "json") -> str:
    canonical = canonical_object(document)
    if source_format == "json":
        return json.dumps(canonical, indent=2, ensure_ascii=False) + "\n"
    if source_format == "yaml":
        text = yaml.dump(
            canonical,
            Dumper=_FlowYamlDumper,
            allow_unicode=True,
            default_flow_style=False,
            sort_keys=False,
            indent=2,
            width=10**9,
        )
        return text if text.endswith("\n") else text + "\n"
    raise ValueError(f"unknown Flow source format {source_format!r}")


def format_text(text: str, source_format: str = "json") -> str:
    """Parse *text* and return its canonical serialization in the same format."""
    return serialize_document(source.parse_flow_text(text, source_format), source_format)


def format_path(path: Path, check: bool = False) -> bool:
    """Format one file; when *check*, do not write and report whether it would change."""
    original = path.read_text(encoding="utf-8")
    formatted = format_text(original, source.flow_format(path))
    changed = original != formatted
    if changed and not check:
        path.write_text(formatted, encoding="utf-8")
    return changed
