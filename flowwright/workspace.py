"""Workspace and Action-manifest snapshots.

Lint never imports project Action code. It reads the snapshot the provider published,
so the static tool and the executor cannot disagree about what an Action is.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import importlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import schema
from .actions import ActionRegistry
from .artifacts import EvidencePolicy
from .coverage import CoveragePolicy
from .descriptor import ProviderDescriptor
from .localization import LocalizationPolicy
from .api import check_api_compatibility
from .errors import ConfigurationError, InputError
from .provider import Provider
from .redaction import Redactor

_DEFAULT_EXTENSION_INCLUDE = ("*.extension.json", "**/*.extension.json")


def _default_extension_root(package_dir: Path | None = None) -> Path:
    package_dir = Path(__file__).resolve().parent if package_dir is None else package_dir
    source_root = package_dir.parent / "extensions"
    if source_root.is_dir():
        return source_root.resolve()
    try:
        spec = importlib.util.find_spec("flowwright_extensions")
    except (ImportError, ValueError):
        spec = None
    locations: list[Path] = []
    origin = getattr(spec, "origin", None)
    if isinstance(origin, str) and origin:
        locations.append(Path(origin).resolve().parent)
    for location in getattr(spec, "submodule_search_locations", None) or ():
        locations.append(Path(location).resolve())
    for location in locations:
        if location.is_dir():
            return location
    return source_root.resolve()


DEFAULT_EXTENSION_ROOT = _default_extension_root()


@dataclasses.dataclass(frozen=True)
class Workspace:
    root: Path
    roots: tuple[Path, ...]
    catalog: "ActionCatalog"
    artifact_root: Path | None = None
    providers: tuple[dict[str, Any], ...] = ()
    action_sources: tuple[dict[str, Any], ...] = ()
    extension_files: tuple[Path, ...] = ()
    suite_files: tuple[Path, ...] = ()
    path: Path | None = None
    redactor: Redactor = dataclasses.field(default_factory=Redactor)
    evidence_policy: EvidencePolicy = dataclasses.field(default_factory=EvidencePolicy)
    provider_descriptors: Mapping[str, ProviderDescriptor] = dataclasses.field(
        default_factory=dict
    )
    coverage_policy: CoveragePolicy = dataclasses.field(default_factory=CoveragePolicy)
    localization_policy: LocalizationPolicy = dataclasses.field(
        default_factory=LocalizationPolicy
    )

    @property
    def provider_capabilities(self) -> dict[str, tuple[str, ...]]:
        capabilities: dict[str, tuple[str, ...]] = {}
        for entry in self.providers:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                continue
            provider_id = entry["id"]
            declared = {
                capability for capability in entry.get("capabilities", [])
                if isinstance(capability, str)
            }
            descriptor = self.provider_descriptors.get(provider_id)
            if descriptor is not None:
                declared.update(descriptor.capabilities)
            capabilities[provider_id] = tuple(sorted(declared))
        return capabilities


@dataclasses.dataclass
class ActionCatalog:
    actions: dict[str, dict[str, Any]] = dataclasses.field(default_factory=dict)
    registry_version: str = ""

    def add(self, action: dict[str, Any], source: Path) -> None:
        name = action.get("name")
        if not isinstance(name, str):
            raise ConfigurationError(f"{source}: action without a name")
        if name in self.actions:
            raise ConfigurationError(f"{source}: duplicate action {name!r}")
        self.actions[name] = action
        version = action.get("registry_version")
        if isinstance(version, str) and version:
            self.registry_version = version

    def has(self, name: str) -> bool:
        return name in self.actions

    def get(self, name: str) -> dict[str, Any] | None:
        return self.actions.get(name)

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": "flowwright.actions/v1",
            "registry_version": self.registry_version,
            "actions": [self.actions[name] for name in sorted(self.actions)],
        }

    @classmethod
    def from_snapshot(cls, document: Mapping[str, Any]) -> "ActionCatalog":
        """A catalog over a registry's own snapshot, for run-time evidence."""
        catalog = cls(registry_version=str(document.get("registry_version", "")))
        for action in document.get("actions", []):
            name = action.get("name")
            if isinstance(name, str):
                catalog.actions[name] = dict(action)
        return catalog


def _read_json(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise InputError(f"cannot read {path}: {error}") from error
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise ConfigurationError(
            f"{path}:{error.lineno}:{error.colno}: invalid JSON: {error.msg}"
        ) from error


def _validate(document: Any, name: str, path: Path) -> None:
    findings = schema.validate(document, name)
    if findings:
        first = findings[0]
        raise ConfigurationError(f"{path}{first.pointer}: {first.code} {first.message}")


def _extension_manifest_paths(
    workspace_path: Path,
    roots: tuple[Path, ...],
    include: tuple[str, ...],
    exclude: tuple[str, ...],
) -> tuple[Path, ...]:
    files: dict[Path, None] = {}
    for root in roots:
        if not root.exists():
            raise ConfigurationError(
                f"{workspace_path}: workspace extension path does not exist: {root}"
            )
        if root.is_file():
            relative = root.name
            if any(fnmatch.fnmatchcase(relative, pattern) for pattern in exclude):
                continue
            files[root.resolve()] = None
            continue
        if not root.is_dir():
            raise ConfigurationError(
                f"{workspace_path}: workspace extension path is not a directory or file: {root}"
            )
        matched_any = False
        for pattern in include:
            try:
                candidates = list(root.glob(pattern))
            except (ValueError, NotImplementedError) as error:
                raise ConfigurationError(
                    f"{workspace_path}: invalid extension include pattern {pattern!r}: {error}"
                ) from error
            for candidate in candidates:
                if not candidate.is_file():
                    continue
                matched_any = True
                relative = candidate.relative_to(root).as_posix()
                if any(fnmatch.fnmatchcase(relative, item) for item in exclude):
                    continue
                files[candidate.resolve()] = None
        if not matched_any:
            raise ConfigurationError(
                f"{workspace_path}: extension path {root} matched no extension descriptors"
            )
    return tuple(sorted(files))


def _collect_extension_entries(
    path: Path, document: Mapping[str, Any]
) -> tuple[tuple[Path, ...], tuple[dict[str, Any], ...], tuple[dict[str, Any], ...]]:
    raw = document.get("extensions")
    if raw is None:
        return (), (), ()
    base = path.parent
    if "paths" in raw:
        roots: list[Path] = []
        for value in raw["paths"]:
            root = Path(value)
            if not root.is_absolute():
                root = base / root
            roots.append(root.resolve())
    else:
        roots = [DEFAULT_EXTENSION_ROOT.resolve()]
    if not roots:
        return (), (), ()
    include = tuple(raw.get("include", _DEFAULT_EXTENSION_INCLUDE))
    exclude = tuple(raw.get("exclude", ()))
    files = _extension_manifest_paths(path, tuple(roots), include, exclude)
    provider_entries: list[dict[str, Any]] = []
    action_entries: list[dict[str, Any]] = []
    extension_ids: set[str] = set()
    for extension_path in files:
        extension = _read_json(extension_path)
        _validate(extension, "extension", extension_path)
        extension_id = str(extension["id"])
        if extension_id in extension_ids:
            raise ConfigurationError(
                f"{extension_path}: duplicate extension id {extension_id!r}"
            )
        problem = check_api_compatibility(
            extension.get("api_version"), extension.get("min_api_version")
        )
        if problem:
            raise ConfigurationError(
                f"{extension_path}: extension {extension_id!r} {problem}"
            )
        extension_ids.add(extension_id)
        manifest_base = extension_path.parent.resolve()
        root_value = extension.get("root", ".")
        import_root = Path(str(root_value))
        if not import_root.is_absolute():
            import_root = manifest_base / import_root
        import_root = import_root.resolve()
        if not import_root.is_dir():
            raise ConfigurationError(
                f"{extension_path}: extension root does not exist: {import_root}"
            )
        if str(import_root) not in sys.path:
            sys.path.insert(0, str(import_root))
        for entry in extension.get("providers", []):
            item = dict(entry)
            descriptor = item.get("descriptor")
            if isinstance(descriptor, str) and descriptor:
                descriptor_path = Path(descriptor)
                if not descriptor_path.is_absolute():
                    descriptor_path = manifest_base / descriptor_path
                item["descriptor"] = str(descriptor_path.resolve())
            if isinstance(item.get("path"), str) and item["path"]:
                import_path = Path(item["path"])
                if not import_path.is_absolute():
                    import_path = manifest_base / import_path
                item["path"] = str(import_path.resolve())
            else:
                item["path"] = str(import_root)
            provider_entries.append(item)
        for entry in extension.get("actions", []):
            item = dict(entry)
            manifest_path = Path(item["manifest"])
            if not manifest_path.is_absolute():
                manifest_path = manifest_base / manifest_path
            item["manifest"] = str(manifest_path.resolve())
            if isinstance(item.get("path"), str) and item["path"]:
                import_path = Path(item["path"])
                if not import_path.is_absolute():
                    import_path = manifest_base / import_path
                item["path"] = str(import_path.resolve())
            else:
                item["path"] = str(import_root)
            action_entries.append(item)
    return files, tuple(provider_entries), tuple(action_entries)


def load_action_manifest(path: Path, catalog: ActionCatalog | None = None) -> ActionCatalog:
    document = _read_json(path)
    _validate(document, "actions", path)
    result = catalog or ActionCatalog()
    version = document.get("registry_version")
    if isinstance(version, str) and version and not result.registry_version:
        result.registry_version = version
    for action in document["actions"]:
        for key in ("args", "result"):
            if key in action:
                reason = schema.validate_subschema(action[key])
                if reason:
                    raise ConfigurationError(f"{path}: Action {action.get('name')}: {key} schema: {reason}")
        result.add(action, path)
    return result


def load_action_manifests(paths: Iterable[Path]) -> ActionCatalog:
    catalog = ActionCatalog()
    for path in paths:
        load_action_manifest(path, catalog)
    return catalog


def _load_factory(
    entry: dict[str, Any], default: str, label: str, base: Path | None = None
) -> Any:
    module_name = entry.get("module")
    if not isinstance(module_name, str):
        raise ConfigurationError(f"{label}: missing module")
    factory_name = entry.get("factory", default)
    if not isinstance(factory_name, str):
        raise ConfigurationError(f"{label}: factory must be a string")
    import_path = entry.get("path")
    if import_path is not None:
        if not isinstance(import_path, str) or not import_path:
            raise ConfigurationError(f"{label}: path must be a non-empty string")
        resolved = Path(import_path)
        if not resolved.is_absolute():
            if base is None:
                raise ConfigurationError(f"{label}: relative path needs a workspace base")
            resolved = base / resolved
        resolved = resolved.resolve()
        if not resolved.is_dir():
            raise ConfigurationError(f"{label}: import path does not exist: {resolved}")
        if str(resolved) not in sys.path:
            sys.path.insert(0, str(resolved))
    try:
        module = importlib.import_module(module_name)
    except ImportError as error:
        raise ConfigurationError(f"{label}: cannot import {module_name!r}: {error}") from error
    factory = getattr(module, factory_name, None)
    if not callable(factory):
        raise ConfigurationError(f"{label}: {module_name}.{factory_name} is not callable")
    options = entry.get("options", {})
    if not isinstance(options, dict):
        raise ConfigurationError(f"{label}: options must be an object")
    return factory(dict(options))


def load_provider(entry: dict[str, Any], base: Path | None = None) -> Provider:
    return _load_factory(entry, "create_provider", f"provider {entry.get('id')!r}", base)


def load_action_registry(
    sources: Iterable[dict[str, Any]], base: Path | None = None
) -> ActionRegistry:
    registry = ActionRegistry()
    for source in sources:
        if "module" not in source:
            continue
        loaded = _load_factory(source, "create_registry", "Action source", base)
        if not isinstance(loaded, ActionRegistry):
            raise ConfigurationError("Action factory must return an ActionRegistry")
        registry.merge(loaded)
    return registry


def _workspace_document(path: Path) -> tuple[Path, dict[str, Any]]:
    path = path.resolve()
    document = _read_json(path)
    _validate(document, "workspace", path)
    return path, document


def load_action_sources(path: Path) -> tuple[dict[str, Any], ...]:
    """The Action source entries, without reading their manifests.

    The snapshot generator needs these to import the registry that writes the very
    manifest `load_workspace` consumes, so it cannot go through `load_workspace`.
    """
    _, document = _workspace_document(path)
    _files, _providers, extensions = _collect_extension_entries(path, document)
    return tuple(document.get("actions", [])) + extensions


def load_localization_policy(path: Path) -> LocalizationPolicy:
    path, document = _workspace_document(path)
    return _localization_policy(document, path)


def _localization_policy(document: Mapping[str, Any], path: Path) -> LocalizationPolicy:
    try:
        return LocalizationPolicy.from_config(document.get("localization"))
    except ValueError as error:
        raise ConfigurationError(f"{path}: localization: {error}") from error


def _suite_files(base: Path, patterns: Iterable[str]) -> tuple[Path, ...]:
    files: list[Path] = []
    for pattern in patterns:
        raw = Path(pattern)
        if raw.is_absolute():
            matches = [raw] if raw.is_file() else []
        elif any(character in pattern for character in "*?["):
            matches = sorted(path for path in base.glob(pattern) if path.is_file())
        else:
            candidate = base / pattern
            matches = [candidate] if candidate.is_file() else []
        if not matches:
            raise ConfigurationError(f"workspace suite path {pattern!r} matched no file")
        for match in matches:
            resolved = match.resolve()
            if resolved not in files:
                files.append(resolved)
    return tuple(files)


def load_workspace(path: Path) -> Workspace:
    path, document = _workspace_document(path)
    base = path.parent
    roots = tuple((base / root).resolve() for root in document["roots"])
    extension_files, extension_providers, extension_actions = (
        _collect_extension_entries(path, document)
    )
    action_sources = tuple(document.get("actions", [])) + extension_actions
    catalog = ActionCatalog()
    for source in action_sources:
        manifest = Path(source["manifest"])
        if not manifest.is_absolute():
            manifest = base / manifest
        load_action_manifest(manifest, catalog)
    artifact_root = document.get("artifact_root")
    try:
        redactor = Redactor.from_config(document.get("redaction"))
    except ValueError as error:
        raise ConfigurationError(f"{path}: redaction: {error}") from error
    try:
        evidence_policy = EvidencePolicy.from_config(document.get("evidence"))
    except ValueError as error:
        raise ConfigurationError(f"{path}: evidence: {error}") from error
    try:
        coverage_policy = CoveragePolicy.from_config(document.get("coverage"))
    except ValueError as error:
        raise ConfigurationError(f"{path}: coverage: {error}") from error
    localization_policy = _localization_policy(document, path)
    provider_entries = tuple(document.get("providers", [])) + extension_providers
    descriptors: dict[str, ProviderDescriptor] = {}
    provider_ids: set[str] = set()
    for entry in provider_entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            continue
        provider_id = entry["id"]
        if provider_id in provider_ids:
            raise ConfigurationError(f"{path}: duplicate provider id {provider_id!r}")
        provider_ids.add(provider_id)
        descriptor_path = entry.get("descriptor")
        if not isinstance(descriptor_path, str) or not descriptor_path:
            continue
        raw_path = Path(descriptor_path)
        if not raw_path.is_absolute():
            raw_path = base / raw_path
        descriptor = ProviderDescriptor.load(raw_path.resolve(), expected_id=provider_id)
        problems = descriptor.validate_options(entry.get("options", {}))
        if problems:
            raise ConfigurationError(
                f"{path}: provider {provider_id!r} options: {problems[0]}"
            )
        descriptors[provider_id] = descriptor
    return Workspace(
        root=base,
        roots=roots,
        catalog=catalog,
        artifact_root=(base / artifact_root).resolve() if artifact_root else None,
        providers=provider_entries,
        action_sources=action_sources,
        extension_files=extension_files,
        suite_files=_suite_files(base, document.get("suites", [])),
        path=path,
        redactor=redactor,
        evidence_policy=evidence_policy,
        provider_descriptors=descriptors,
        coverage_policy=coverage_policy,
        localization_policy=localization_policy,
    )
