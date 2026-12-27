"""Stable public API contract for adapters, extensions and embedded runners.

Modules in `PUBLIC_MODULES` and symbols in `PUBLIC_SYMBOLS` are supported for project
adapters, external extension packages and project-owned runners. Other modules are
implementation details and may change without a major package version. Update
`API_VERSION` and the contract tests when this surface changes.
"""

from __future__ import annotations

from typing import Final

API_VERSION: Final = "5"

_VERSION_PATTERN = __import__("re").compile(r"^[0-9]+(?:\.[0-9]+)*$")


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def check_api_compatibility(
    api_version: str | None = None,
    min_api_version: str | None = None,
    *,
    current: str = API_VERSION,
) -> str | None:
    """Return a readable reason when an adapter's API declaration rejects `current`.

    Declarations are optional for backward compatibility. `api_version` is the target
    (upper) API version; `min_api_version` is the oldest API version still supported.
    With only `api_version`, the adapter targets that exact API version. With only
    `min_api_version`, every newer API version is accepted.
    """
    if api_version is None and min_api_version is None:
        return None
    for field, value in (
        ("api_version", api_version),
        ("min_api_version", min_api_version),
    ):
        if value is not None and (
            not isinstance(value, str) or not _VERSION_PATTERN.fullmatch(value)
        ):
            return f"{field} must be a dotted integer version, got {value!r}"
    parsed = _version_tuple(current)
    low_declared = min_api_version if min_api_version is not None else api_version
    low = _version_tuple(low_declared) if low_declared is not None else None
    high = _version_tuple(api_version) if api_version is not None else None
    if low is not None and high is not None and low > high:
        return (
            f"min_api_version {min_api_version!r} exceeds api_version {api_version!r}"
        )
    if low is not None and parsed < low:
        if min_api_version is not None and api_version is not None:
            return (
                f"requires Flowwright API between {min_api_version} and {api_version}, "
                f"but this build provides {current}"
            )
        if api_version is not None:
            return (
                f"requires Flowwright API {api_version}, "
                f"but this build provides {current}"
            )
        return (
            f"requires Flowwright API >= {min_api_version}, "
            f"but this build provides {current}"
        )
    if high is not None and parsed > high:
        if min_api_version is not None:
            return (
                f"supports Flowwright API between {min_api_version} and {api_version}, "
                f"but this build provides {current}"
            )
        return (
            f"supports Flowwright API <= {api_version}, "
            f"but this build provides {current}"
        )
    return None

PUBLIC_MODULES: Final = (
    "flowwright",
    "flowwright.actions",
    "flowwright.api",
    "flowwright.artifacts",
    "flowwright.cli",
    "flowwright.coverage",
    "flowwright.errors",
    "flowwright.fake",
    "flowwright.fmt",
    "flowwright.hooks",
    "flowwright.hosting",
    "flowwright.image",
    "flowwright.lint",
    "flowwright.matrix",
    "flowwright.process_control",
    "flowwright.provider",
    "flowwright.redaction",
    "flowwright.runner",
    "flowwright.schema",
    "flowwright.sdk",
    "flowwright.source",
    "flowwright.suite",
    "flowwright.trace",
    "flowwright.web_driver",
    "flowwright.workspace",
)

PUBLIC_SYMBOLS: Final = {
    "flowwright": ("__version__", "API_VERSION", "PUBLIC_MODULES", "PUBLIC_SYMBOLS"),
    "flowwright.actions": ("ActionContext", "ActionRegistry", "ActionSpec", "ActionCallable"),
    "flowwright.api": (
        "API_VERSION", "PUBLIC_MODULES", "PUBLIC_SYMBOLS", "check_api_compatibility",
    ),
    "flowwright.artifacts": ("EvidencePolicy", "truncate_text"),
    "flowwright.cli": ("main", "execute_matrix", "execute_suite"),
    "flowwright.coverage": ("CoveragePolicy", "CoverageWaiver"),
    "flowwright.errors": (
        "Diagnostic", "FlowwrightError", "UsageError", "InputError", "ConfigurationError",
        "ActionError", "AssertionFailure", "RetryError", "ActionTimeout", "EvaluationError",
        "ExecutionError",
    ),
    "flowwright.fake": ("FakeActionRegistry", "FakeProvider", "FakeSession"),
    "flowwright.fmt": ("format_text", "format_path", "serialize_document", "canonical_object"),
    "flowwright.hooks": (
        "DEFAULT_WORKSPACE_NAME", "check_staged_flow_descriptions", "staged_flow_paths",
        "repository_root",
    ),
    "flowwright.hosting": (
        "HostError", "HostBusyError", "HostConflictError", "HostEndpoint", "HostDiscovery",
        "HostRecord", "HostDriver", "HostLease", "HostManager", "HOSTS_SCHEMA",
        "DEFAULT_LEASE_TTL_S", "DEFAULT_IDLE_TTL_S", "HOST_OWNERSHIP_OWNED",
        "HOST_OWNERSHIP_EXTERNAL", "HOST_OWNERSHIPS", "HOST_SCOPE_PROJECT",
        "HOST_SCOPE_MACHINE", "HOST_SCOPES", "host_registry_directory",
        "format_lease_owner", "parse_lease_owner",
    ),
    "flowwright.image": (
        "Image", "ImageError", "Box", "Stats", "Diff", "SUPPORTED", "read_png",
        "read_png_bytes", "stats", "diff", "describe", "write_heatmap",
    ),
    "flowwright.lint": ("lint_files", "Linter"),
    "flowwright.matrix": (
        "MatrixCell", "execute_matrix", "load_matrix", "matrix_id", "expand", "parse_shard",
        "select_shard", "totals", "exit_code_for", "summary_document", "merge_summaries",
        "SCHEMA", "SUMMARY_SCHEMA",
    ),
    "flowwright.process_control": (
        "new_process_group_kwargs", "signal_process_tree", "terminate_process_tree",
        "terminate_process_id",
    ),
    "flowwright.provider": (
        "Provider", "BaseProvider", "CloseOutcome", "FailureContext", "EventRequest",
        "EvidenceRequest", "ScreenshotRequest",
    ),
    "flowwright.redaction": ("Redactor", "DEFAULT_KEYS", "DEFAULT_PATTERNS", "DEFAULT_REPLACEMENT"),
    "flowwright.runner": ("FlowRunner", "RunResult"),
    "flowwright.schema": ("validate", "validate_subschema", "load_schema", "SCHEMA_NAMES"),
    "flowwright.sdk": (
        "check_provider_contract", "ProviderConformanceMixin", "write_adapter_template",
        "PROVIDER_SCHEMA",
    ),
    "flowwright.source": (
        "FLOW_SUFFIXES", "FlowSourceError", "flow_files", "flow_format",
        "flow_id_from_path", "is_flow_file", "parse_flow_file", "parse_flow_text",
    ),
    "flowwright.suite": (
        "Suite", "SuitePlan", "SuiteCase", "load_suite", "resolve_suite", "expand",
        "effective_flow", "flow_tags", "matches_flow_filters", "merge_inputs",
        "modifier_for", "suite_environment", "select_flows", "SCHEMA", "SUMMARY_SCHEMA",
    ),
    "flowwright.trace": ("TraceEvent", "TraceWriter", "trace_duration_s"),
    "flowwright.web_driver": (
        "CdpConnection", "ChromeBrowser", "WebDriverError", "find_chrome",
        "image_diff_ratio", "screenshot_metrics",
    ),
    "flowwright.workspace": (
        "Workspace", "ActionCatalog", "DEFAULT_EXTENSION_ROOT", "load_workspace",
        "load_action_manifest", "load_action_manifests", "load_action_registry",
        "load_action_sources", "load_provider",
    ),
}

__all__ = ["API_VERSION", "PUBLIC_MODULES", "PUBLIC_SYMBOLS", "check_api_compatibility"]
