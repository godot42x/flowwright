"""Canonical Flow source: JSON and YAML share one key order and format check."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from . import ir, source

ROOT_ORDER = ("schema", "id", "title", "description", "suite", "tags", "run", "inputs", "outputs", "evidence", "steps", "finally")
RUN_ORDER = ("provider", "target", "contexts", "default_context", "timeout_s", "covers", "requirements")
STEP_ORDER = (
    "id",
    "description",
    "kind",
    "timeout_s",
    "call",
    "context",
    "select",
    "if",
    "foreach",
    "parallel",
    "call_flow",
    "wait",
    "let",
    "expect",
    "await",
    "args",
    "as",
    "max_iterations",
    "then",
    "else",
    "steps",
    "inputs",
    "outputs",
    "bind",
    "value",
    "checks",
    "until",
    "message",
    "assert",
    "retry",
    "evidence",
    "screenshot",
    "continue_on_failure",
    "finally",
)
SELECT_ORDER = ("from", "expand", "where", "limit")
ASSERT_ORDER = ("value", "checks", "eq", "ne", "lt", "le", "gt", "ge", "contains", "regex", "in_range", "one_of", "message", "soft")
RETRY_ORDER = ("attempts", "timeout_s", "backoff_ms", "on", "when")
PARALLEL_ORDER = ("branches", "max_concurrency")
BRANCH_ORDER = ("id", "description", "steps", "outputs")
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
AWAIT_ORDER = ("event", "filter", "timeout_s", "bind", "message", "fallback")
AWAIT_FALLBACK_ORDER = ("call", "args", "until", "poll_ms", "max_backoff_ms", "jitter", "clock")
EVIDENCE_ORDER = ("name", "label", "role", "bind", "when", "state", "capture", "provider")
SCREENSHOT_ORDER = ("name", "label", "role", "when", "full_page")
CAPTURE_ORDER = ("call", "args")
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
    "branch": BRANCH_ORDER,
    "wait": WAIT_ORDER,
    "await": AWAIT_ORDER,
    "awaitFallback": AWAIT_FALLBACK_ORDER,
    "evidenceSpec": EVIDENCE_ORDER,
    "screenshotSpec": SCREENSHOT_ORDER,
    "evidenceCapture": CAPTURE_ORDER,
    "free": (),
}


def _child_context(context: str, key: str, value: Any) -> str:
    if context == "root":
        if key == "run":
            return "run"
        if key in ("inputs", "outputs"):
            return "free"
        if key == "evidence":
            return "evidence-many"
        if key in ("steps", "finally"):
            return "step-list"
    elif context == "run":
        if key == "contexts":
            return "contexts"
        if key in ("target", "covers", "requirements"):
            return "free"
    elif context == "step":
        if key in ("args", "inputs", "outputs", "value"):
            return "free"
        if key == "select":
            return "select"
        if key in ("assert", "expect"):
            return "assert"
        if key == "retry":
            return "retry"
        if key == "screenshot":
            return "screenshot-many"
        if key == "parallel":
            return "parallel"
        if key == "wait":
            return "wait"
        if key == "await":
            return "await"
        if key in ("then", "else", "steps", "finally"):
            return "step-list"
    elif context == "select":
        return "free"
    elif context == "assert":
        if key == "checks":
            return "check-list"
        if key in ("in_range", "one_of"):
            return "free"
    elif context == "retry":
        return "free"
    elif context == "parallel":
        if key == "branches":
            return "branch-list"
        return "free"
    elif context == "branch":
        if key == "steps":
            return "step-list"
        if key == "outputs":
            return "output-mappings"
        return "free"
    elif context == "wait":
        if key == "args":
            return "free"
        return "free"
    elif context == "await":
        if key == "fallback":
            return "awaitFallback"
        return "free"
    elif context == "awaitFallback":
        if key == "args":
            return "free"
        return "free"
    elif context == "evidenceSpec":
        if key == "capture":
            return "evidenceCapture"
        return "free"
    elif context == "evidenceCapture":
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
        if context == "step":
            value = ir.canonical_step(value)
        if context == "evidence-many":
            return _canonical(value, "evidenceSpec")
        if context == "screenshot-many":
            return _canonical(value, "screenshotSpec")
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
        if context == "evidence-many":
            return [_canonical(item, "evidenceSpec") for item in value]
        if context == "screenshot-many":
            return [_canonical(item, "screenshotSpec") for item in value]
        if context == "step-list":
            return [_canonical(item, "step") for item in value]
        if context == "branch-list":
            return [
                _canonical(item, "step-list")
                if isinstance(item, list)
                else _canonical(item, "branch")
                for item in value
            ]
        if context == "output-mappings":
            return [
                _canonical(item, "free") if isinstance(item, dict) else _canonical(item, "free")
                for item in value
            ]
        if context == "check-list":
            return [_canonical(item, "assert") for item in value]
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
