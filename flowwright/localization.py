"""Workspace localization policy: required locale contract for descriptions.

A Workspace may declare ``localization.required_locales``. When present, every Flow
and Suite declares a title and description, and every localized title/description
field carries a non-blank entry for each required locale. Flow lint reports
violations as ``FLOW-047``; ``catalog --localization`` reports the whole workspace.
Without the policy, a plain string remains valid.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from . import i18n, ir, source
from .errors import Diagnostic
from .suite import load_suite

if TYPE_CHECKING:
    from .workspace import Workspace

LOCALIZATION_SCHEMA = "flowwright.localization/v1"
LOCALE_PATTERN = re.compile(r"^[A-Za-z]{2,8}(?:[-_][A-Za-z0-9]{1,8})*$")


def is_locale_tag(value: Any) -> bool:
    return isinstance(value, str) and LOCALE_PATTERN.fullmatch(value.strip()) is not None


def normalize_locale(value: Any) -> str:
    return str(value or "").strip().replace("_", "-").lower()


@dataclasses.dataclass(frozen=True)
class LocalizationPolicy:
    required_locales: tuple[str, ...] = ()

    @classmethod
    def from_config(cls, config: Any) -> "LocalizationPolicy":
        if config is None:
            return cls()
        if not isinstance(config, Mapping):
            raise ValueError("expected an object")
        unknown = sorted(str(key) for key in config if key != "required_locales")
        if unknown:
            raise ValueError(f"unknown localization field(s): {', '.join(unknown)}")
        raw = config.get("required_locales")
        if not isinstance(raw, list) or not raw:
            raise ValueError("required_locales must be a non-empty list of locale tags")
        return cls.from_locales(raw)

    @classmethod
    def from_locales(cls, locales: Iterable[str]) -> "LocalizationPolicy":
        if isinstance(locales, (str, bytes)):
            raise ValueError("required locales must be a sequence of locale tags")
        ordered: list[str] = []
        seen: set[str] = set()
        for item in locales:
            if not is_locale_tag(item):
                raise ValueError(f"required locale {item!r} is not a valid locale tag")
            normalized = normalize_locale(item)
            if normalized in seen:
                raise ValueError(f"duplicate required locale {item!r}")
            seen.add(normalized)
            ordered.append(item.strip())
        if not ordered:
            raise ValueError("required locales must be a non-empty list of locale tags")
        return cls(tuple(ordered))

    @property
    def enabled(self) -> bool:
        return bool(self.required_locales)

    def missing(self, value: Any) -> list[str]:
        if not isinstance(value, Mapping):
            return list(self.required_locales)
        present = {
            normalize_locale(key)
            for key, text in value.items()
            if isinstance(text, str) and text.strip()
        }
        return [locale for locale in self.required_locales if normalize_locale(locale) not in present]

    def problem(self, value: Any, *, label: str) -> str | None:
        missing = self.missing(value)
        if not missing:
            return None
        required = ", ".join(self.required_locales)
        return (
            f"{label} is missing required locale(s): {', '.join(missing)}; "
            f"workspace localization.required_locales requires {required}"
        )

    def missing_field(self, *, label: str) -> str:
        required = ", ".join(self.required_locales)
        return f"{label} is missing; workspace localization.required_locales requires {required}"


def _step_diagnostic(
    description: Any,
    policy: LocalizationPolicy,
    *,
    path: str,
    pointer: str,
    require_step_description: bool,
) -> Diagnostic | None:
    if not i18n.has_text(description):
        if require_step_description:
            return None
        return Diagnostic(
            code="FLOW-047",
            message=policy.missing_field(label="step description"),
            path=path,
            pointer=pointer,
        )
    message = policy.problem(description, label="step description")
    if message is None:
        return None
    return Diagnostic(
        code="FLOW-047",
        message=message,
        path=path,
        pointer=f"{pointer}/description",
    )


def _branch_descriptions(steps: Any, pointer: str) -> Iterator[tuple[str, Any]]:
    if not isinstance(steps, list):
        return
    for index, step in enumerate(steps):
        if not isinstance(step, Mapping):
            continue
        step_pointer = f"{pointer}/{index}"
        for key in ("then", "else", "steps", "finally"):
            if isinstance(step.get(key), list):
                yield from _branch_descriptions(step[key], f"{step_pointer}/{key}")
        parallel = step.get("parallel")
        if isinstance(parallel, Mapping):
            branches = parallel.get("branches")
            if isinstance(branches, list):
                for branch_index, branch in enumerate(branches):
                    branch_pointer = f"{step_pointer}/parallel/branches/{branch_index}"
                    if isinstance(branch, Mapping):
                        if "description" in branch:
                            yield f"{branch_pointer}/description", branch["description"]
                        yield from _branch_descriptions(
                            branch.get("steps"), f"{branch_pointer}/steps"
                        )
                    else:
                        yield from _branch_descriptions(branch, branch_pointer)


def flow_localization_findings(
    document: Mapping[str, Any],
    policy: LocalizationPolicy,
    *,
    path: str = "",
    require_step_description: bool = False,
) -> list[Diagnostic]:
    """Return FLOW-047 findings for one Flow document under *policy*."""
    if not policy.enabled:
        return []
    findings: list[Diagnostic] = []
    for key in ("title", "description"):
        pointer = f"/{key}"
        if key not in document:
            findings.append(
                Diagnostic(
                    "FLOW-047",
                    policy.missing_field(label=f"Flow {key}"),
                    path=path,
                    pointer=pointer,
                )
            )
            continue
        message = policy.problem(document[key], label=f"Flow {key}")
        if message is not None:
            findings.append(Diagnostic("FLOW-047", message, path=path, pointer=pointer))
    for steps, pointer in (
        (document.get("steps", []), "/steps"),
        (document.get("finally", []), "/finally"),
    ):
        for step_pointer, step in ir.iter_step_pairs(steps, pointer):
            finding = _step_diagnostic(
                step.get("description"),
                policy,
                path=path,
                pointer=step_pointer,
                require_step_description=require_step_description,
            )
            if finding is not None:
                findings.append(finding)
        for branch_pointer, value in _branch_descriptions(steps, pointer):
            message = policy.problem(value, label="parallel branch description")
            if message is not None:
                findings.append(
                    Diagnostic("FLOW-047", message, path=path, pointer=branch_pointer)
                )
    return findings


def snapshot_localization_problems(
    snapshot: Mapping[str, Any], policy: LocalizationPolicy
) -> list[str]:
    if not policy.enabled:
        return []
    problems: list[str] = []
    actions = snapshot.get("actions")
    if not isinstance(actions, list):
        return problems
    for action in actions:
        if not isinstance(action, Mapping):
            continue
        name = str(action.get("name", "?"))
        label = f"Action {name!r} description"
        if "description" not in action:
            problems.append(policy.missing_field(label=label))
            continue
        message = policy.problem(action["description"], label=label)
        if message is not None:
            problems.append(message)
    return problems


def _relative(path: Any, root: Any) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _problem(
    kind: str,
    target: str,
    message: str,
    *,
    path: str = "",
    pointer: str = "",
) -> dict[str, Any]:
    return {
        "kind": kind,
        "target": target,
        "path": path,
        "pointer": pointer,
        "message": message,
    }


def localization_report(workspace: "Workspace") -> dict[str, Any]:
    """Report localized fields that violate the workspace localization policy."""
    policy = workspace.localization_policy
    problems: list[dict[str, Any]] = []
    if policy.enabled:
        for root in workspace.roots:
            for path in sorted(source.flow_files(root)):
                try:
                    document = source.parse_flow_file(path)
                except (OSError, source.FlowSourceError):
                    continue
                if not isinstance(document, Mapping):
                    continue
                relative = _relative(path, workspace.root)
                flow_id = str(document.get("id", relative))
                for finding in flow_localization_findings(
                    document, policy, path=relative
                ):
                    problems.append(
                        _problem(
                            "flow",
                            flow_id,
                            finding.message,
                            path=relative,
                            pointer=finding.pointer,
                        )
                    )
        for suite_file in workspace.suite_files:
            suite = load_suite(suite_file)
            relative = _relative(suite_file, workspace.root)
            for key in ("title", "description"):
                pointer = f"/{key}"
                if key not in suite.document:
                    problems.append(
                        _problem(
                            "suite",
                            suite.id,
                            policy.missing_field(label=f"suite {suite.id!r} {key}"),
                            path=relative,
                            pointer=pointer,
                        )
                    )
                    continue
                message = policy.problem(
                    suite.document[key], label=f"suite {suite.id!r} {key}"
                )
                if message is not None:
                    problems.append(
                        _problem(
                            "suite",
                            suite.id,
                            message,
                            path=relative,
                            pointer=pointer,
                        )
                    )
        for name, action in sorted(workspace.catalog.actions.items()):
            label = f"Action {name!r} description"
            if "description" not in action:
                message = policy.missing_field(label=label)
            else:
                message = policy.problem(action["description"], label=label)
            if message is not None:
                problems.append(_problem("action", name, message))
    return {
        "schema": LOCALIZATION_SCHEMA,
        "required_locales": list(policy.required_locales),
        "problems": problems,
        "ok": not problems,
    }
