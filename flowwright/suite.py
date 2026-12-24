"""Flow suites: select Flows, shared defaults and lifecycle policies.

A suite is a JSON document separate from Workspace and matrix files. It selects
runnable Flows by id glob, optional metadata and tags; carries defaults, shared input
variables and environment; and declares setup/teardown Flows plus skip/xfail/quarantine
policies. The runner executes each Flow in its own provider session, including setup and
teardown Flows.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import fnmatch
import itertools
import json
import os
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from . import schema
from .errors import ConfigurationError, InputError

SCHEMA = "flowwright.suite/v1"
SUMMARY_SCHEMA = "flowwright.suite-summary/v1"
MODIFIERS = ("skip", "xfail", "quarantine")


@dataclasses.dataclass(frozen=True)
class Suite:
    path: Path
    document: dict[str, Any]
    id: str
    tags: tuple[str, ...]
    flows: tuple[str, ...]
    axes: tuple[dict[str, Any], ...]
    exclude: tuple[str, ...]
    flow_tags: tuple[str, ...]
    flow_suite: str | None
    defaults: dict[str, Any]
    variables: dict[str, Any]
    environment: dict[str, str]
    setup: tuple[str, ...]
    teardown: tuple[str, ...]
    skip: tuple[str, ...]
    xfail: tuple[str, ...]
    quarantine: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class SuitePlan:
    flows: tuple[str, ...]
    setup: tuple[str, ...]
    teardown: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class SuiteCase:
    index: int
    id: str
    flow_id: str
    axis_values: dict[str, Any]


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def load_suite(path: Path) -> Suite:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise InputError(f"cannot read suite {path}: {error}") from error
    try:
        document = json.loads(text)
    except json.JSONDecodeError as error:
        raise ConfigurationError(
            f"{path}:{error.lineno}:{error.colno}: invalid JSON: {error.msg}"
        ) from error
    findings = schema.validate(document, "suite")
    if findings:
        first = findings[0]
        raise ConfigurationError(f"{path}{first.pointer}: {first.code} {first.message}")
    defaults = document.get("defaults", {})
    variables = document.get("variables", {})
    environment = document.get("environment", {})
    raw_axes = document.get("axes", [])
    axes = tuple(copy.deepcopy(axis) for axis in raw_axes) if isinstance(raw_axes, list) else ()
    names = [axis.get("name") for axis in axes]
    if len(names) != len(set(names)):
        raise ConfigurationError(f"{path}: suite axis names must be unique: {names}")
    return Suite(
        path=path,
        document=document,
        id=str(document.get("id") or path.stem),
        tags=_strings(document.get("tags")),
        flows=_strings(document.get("flows")),
        axes=axes,
        exclude=_strings(document.get("exclude")),
        flow_tags=_strings(document.get("flow_tags")),
        flow_suite=document.get("flow_suite"),
        defaults=dict(defaults) if isinstance(defaults, Mapping) else {},
        variables=dict(variables) if isinstance(variables, Mapping) else {},
        environment=dict(environment) if isinstance(environment, Mapping) else {},
        setup=_strings(document.get("setup")),
        teardown=_strings(document.get("teardown")),
        skip=_strings(document.get("skip")),
        xfail=_strings(document.get("xfail")),
        quarantine=_strings(document.get("quarantine")),
    )


def matches(patterns: Sequence[str], value: str) -> bool:
    return any(fnmatch.fnmatchcase(value, pattern) for pattern in patterns)


def flow_tags(document: Mapping[str, Any]) -> list[str]:
    tags = document.get("tags")
    if not isinstance(tags, list):
        return []
    return [tag for tag in tags if isinstance(tag, str)]


def matches_flow_filters(
    document: Mapping[str, Any],
    flow_id: str,
    *,
    flow_patterns: Sequence[str] = (),
    suite_patterns: Sequence[str] = (),
    tags: Sequence[str] = (),
) -> bool:
    if flow_patterns and not matches(flow_patterns, flow_id):
        return False
    if suite_patterns:
        metadata = document.get("suite")
        if not isinstance(metadata, str) or not matches(suite_patterns, metadata):
            return False
    if tags and not set(tags).issubset(set(flow_tags(document))):
        return False
    return True


def _flow_matches(suite: Suite, flow_id: str, document: Mapping[str, Any]) -> bool:
    if matches(suite.exclude, flow_id):
        return False
    if suite.flow_suite is not None:
        metadata = document.get("suite")
        if not isinstance(metadata, str) or not fnmatch.fnmatchcase(metadata, suite.flow_suite):
            return False
    if suite.flow_tags:
        present = set(flow_tags(document))
        if not set(suite.flow_tags).issubset(present):
            return False
    return True


def _expand_patterns(
    patterns: Sequence[str], flows: Mapping[str, Mapping[str, Any]], label: str
) -> list[str]:
    resolved: list[str] = []
    for pattern in patterns:
        found = [flow_id for flow_id in sorted(flows) if fnmatch.fnmatchcase(flow_id, pattern)]
        if not found:
            raise ConfigurationError(f"suite {label} pattern {pattern!r} matches no Flow")
        for flow_id in found:
            if flow_id not in resolved:
                resolved.append(flow_id)
    return resolved


def select_flows(suite: Suite, flows: Mapping[str, Mapping[str, Any]]) -> list[str]:
    selected: list[str] = []
    for pattern in suite.flows:
        found = [flow_id for flow_id in sorted(flows) if fnmatch.fnmatchcase(flow_id, pattern)]
        if not found:
            raise ConfigurationError(f"suite flow pattern {pattern!r} matches no Flow")
        for flow_id in found:
            if flow_id in selected:
                continue
            if _flow_matches(suite, flow_id, flows[flow_id]):
                selected.append(flow_id)
    return selected


def _require_runnable(
    suite: Suite, flow_id: str, document: Mapping[str, Any], role: str
) -> None:
    run = document.get("run")
    if not isinstance(run, Mapping):
        if isinstance(suite.defaults.get("provider"), str) and suite.defaults["provider"]:
            return
        raise ConfigurationError(
            f"suite {role} Flow {flow_id!r} has no run block and suite defaults.provider "
            "is not set"
        )


def resolve_suite(suite: Suite, flows: Mapping[str, Mapping[str, Any]]) -> SuitePlan:
    selected = select_flows(suite, flows)
    if not selected:
        raise ConfigurationError("suite selects no Flows")
    setup = _expand_patterns(suite.setup, flows, "setup")
    teardown = _expand_patterns(suite.teardown, flows, "teardown")
    for flow_id in selected:
        _require_runnable(suite, flow_id, flows[flow_id], "selected")
    for flow_id in setup:
        _require_runnable(suite, flow_id, flows[flow_id], "setup")
    for flow_id in teardown:
        _require_runnable(suite, flow_id, flows[flow_id], "teardown")
    return SuitePlan(tuple(selected), tuple(setup), tuple(teardown))


def expand(
    suite: Suite,
    flows: Mapping[str, Mapping[str, Any]],
    *,
    flow_ids: Sequence[str] | None = None,
) -> list[SuiteCase]:
    selected = list(select_flows(suite, flows)) if flow_ids is None else list(flow_ids)
    axes = list(suite.axes)
    names = [str(axis.get("name", "")) for axis in axes]
    combinations = (
        list(itertools.product(*(axis.get("values", []) for axis in axes)))
        if axes
        else [()]
    )
    cases: list[SuiteCase] = []
    for flow_id in selected:
        for combination in combinations:
            index = len(cases)
            case_id = f"{flow_id}#{index}" if axes else flow_id
            cases.append(
                SuiteCase(
                    index=index,
                    id=case_id,
                    flow_id=flow_id,
                    axis_values=copy.deepcopy(dict(zip(names, combination))),
                )
            )
    return cases


def _matches_any(patterns: Sequence[str], values: Sequence[str | None]) -> bool:
    return any(matches(patterns, value) for value in values if value)


def modifier_for(
    suite: Suite, flow_id: str, case_id: str | None = None
) -> str | None:
    targets = (flow_id, case_id)
    if _matches_any(suite.skip, targets):
        return "skip"
    if _matches_any(suite.xfail, targets):
        return "xfail"
    if _matches_any(suite.quarantine, targets):
        return "quarantine"
    return None


def merge_inputs(suite: Suite, inputs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    merged = copy.deepcopy(suite.variables)
    if inputs:
        merged.update(copy.deepcopy(dict(inputs)))
    return merged


def effective_flow(suite: Suite, document: Mapping[str, Any], flow_id: str = "<flow>") -> dict[str, Any]:
    effective = copy.deepcopy(dict(document))
    run = effective.get("run")
    if run is None and "run" not in effective:
        merged: dict[str, Any] = {}
    elif isinstance(run, Mapping):
        merged = dict(run)
    else:
        raise ConfigurationError(f"Flow {flow_id!r} run block must be an object")
    defaults = suite.defaults
    if isinstance(merged.get("contexts"), Mapping):
        if "timeout_s" in defaults and "timeout_s" not in merged:
            merged["timeout_s"] = defaults["timeout_s"]
        effective["run"] = merged
        return effective
    if defaults.get("provider") and not merged.get("provider"):
        merged["provider"] = defaults["provider"]
    if "timeout_s" in defaults and "timeout_s" not in merged:
        merged["timeout_s"] = defaults["timeout_s"]
    default_target = defaults.get("target")
    flow_target = merged.get("target")
    if isinstance(default_target, Mapping):
        target = copy.deepcopy(dict(default_target))
        if isinstance(flow_target, Mapping):
            target.update(copy.deepcopy(dict(flow_target)))
        merged["target"] = target
    if not isinstance(merged.get("provider"), str) or not merged["provider"]:
        raise ConfigurationError(
            f"Flow {flow_id!r} has no provider; set run.provider or suite defaults.provider"
        )
    effective["run"] = merged
    return effective


@contextlib.contextmanager
def suite_environment(environment: Mapping[str, str]) -> Iterator[None]:
    missing = object()
    previous: dict[str, Any] = {}
    for key, value in environment.items():
        previous[key] = os.environ.get(key, missing)
        os.environ[key] = str(value)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is missing:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(value)
