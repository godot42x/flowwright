"""Provider descriptors: dependency-free provider metadata and target schemas.

A descriptor is static JSON a workspace can reference without importing provider code.
It declares the provider id, capabilities and the JSON Schema `run.target` (and optional
factory `options`) must satisfy, so lint can validate targets and static requirements.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import schema
from .api import check_api_compatibility
from .errors import ConfigurationError, InputError

SCHEMA = "flowwright.provider/v1"


@dataclasses.dataclass(frozen=True)
class ProviderDescriptor:
    id: str
    path: Path
    document: dict[str, Any]
    capabilities: tuple[str, ...]
    target_schema: dict[str, Any]
    options_schema: dict[str, Any] | None = None

    @property
    def title(self) -> str | None:
        value = self.document.get("title")
        return value if isinstance(value, str) else None

    @property
    def api_version(self) -> str | None:
        value = self.document.get("api_version")
        return value if isinstance(value, str) else None

    @property
    def min_api_version(self) -> str | None:
        value = self.document.get("min_api_version")
        return value if isinstance(value, str) else None

    @classmethod
    def load(cls, path: Path, *, expected_id: str | None = None) -> "ProviderDescriptor":
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            raise InputError(f"cannot read provider descriptor {path}: {error}") from error
        try:
            document = json.loads(text)
        except json.JSONDecodeError as error:
            raise ConfigurationError(
                f"{path}:{error.lineno}:{error.colno}: invalid JSON: {error.msg}"
            ) from error
        findings = schema.validate(document, "provider")
        if findings:
            first = findings[0]
            raise ConfigurationError(f"{path}{first.pointer}: {first.code} {first.message}")
        for key in ("target", "options"):
            if key in document:
                reason = schema.validate_subschema(document[key])
                if reason:
                    raise ConfigurationError(f"{path}/{key}: {reason}")
        descriptor_id = str(document["id"])
        if expected_id is not None and descriptor_id != expected_id:
            raise ConfigurationError(
                f"{path}: provider descriptor id {descriptor_id!r} does not match "
                f"workspace provider {expected_id!r}"
            )
        problem = check_api_compatibility(
            document.get("api_version"), document.get("min_api_version")
        )
        if problem:
            raise ConfigurationError(
                f"{path}: provider descriptor {descriptor_id!r} {problem}"
            )
        capabilities = tuple(document.get("capabilities", []))
        target = document.get("target") or {"type": "object"}
        options = document.get("options")
        return cls(
            id=descriptor_id,
            path=path,
            document=document,
            capabilities=capabilities,
            target_schema=dict(target),
            options_schema=dict(options) if isinstance(options, Mapping) else None,
        )

    def validate_target(self, target: Any) -> list[str]:
        if target is None:
            target = {}
        if not isinstance(target, Mapping):
            return ["run.target must be an object"]
        return schema.validate_instance(self.target_schema, dict(target))

    def validate_options(self, options: Any) -> list[str]:
        if self.options_schema is None:
            return []
        if options is None:
            options = {}
        if not isinstance(options, Mapping):
            return ["options must be an object"]
        return schema.validate_instance(self.options_schema, dict(options))

    def check_requirement(self, requirement: str) -> str | None:
        if requirement in self.capabilities:
            return None
        return f"provider descriptor {self.id!r} does not declare capability {requirement!r}"
