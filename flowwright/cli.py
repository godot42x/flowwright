"""The Flowwright command line.

The `flowwright` console script and `python -m flowwright` forward argv here: static
tools (`fmt`, `lint`, `actions`, `catalog`, `coverage`, `graph`), the Action snapshot
generator, and `run`.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import threading
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from . import __version__, source
from .artifacts import EvidencePolicy
from ._execution import filter_flow_ids, load_flow_runtime
from .contexts import named_context_outcomes_payload, parse_run_contexts
from .catalog import build_graph, build_inventory, flow_documents, load_flow
from .console import serve as serve_console
from .errors import ActionError, ConfigurationError, FlowwrightError, InputError, UsageError
from .evidence import run_directory, write_evidence
from .faults import FaultRegistry, parse_fault
from .fmt import format_text
from .hooks import check_staged_flow_descriptions
from .lint import lint_files
from .matrix import execute_matrix, merge_summaries
from .otel import load_and_validate, write_otel
from .recording import Recorder, load_recording, recording_for, replay as replay_run, write_recording
from .redaction import Redactor
from .reports import (
    from_matrix_summary,
    from_result,
    from_suite_summary,
    load_report_source,
    render_annotations,
    render_markdown,
    write_report_bundle,
    write_report_files,
)
from .runner import FlowRunner
from .sdk import write_adapter_template
from .trace import trace_duration_s
from .suite import (
    SUMMARY_SCHEMA as SUITE_SUMMARY_SCHEMA,
    SuiteCase,
    SuitePlan,
    effective_flow,
    expand,
    flow_tags,
    load_suite,
    matches_flow_filters,
    merge_inputs,
    modifier_for,
    resolve_suite,
    suite_environment,
)
from .workspace import (
    ActionCatalog,
    load_action_manifest,
    load_action_registry,
    load_action_sources,
    load_provider,
    load_workspace,
)


def _expand(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for value in paths:
        path = Path(value)
        if path.is_dir():
            files.extend(source.flow_files(path))
        elif path.is_file():
            files.append(path)
        else:
            raise InputError(f"no such file or directory: {value}")
    unique = sorted({path.resolve() for path in files})
    if not unique:
        raise UsageError("no Flow files found (*.flow.json, *.flow.yaml, *.flow.yml)")
    return unique


def _load_catalog(
    workspace: str | None, manifests: list[str]
) -> tuple[
    ActionCatalog | None,
    list[Path],
    dict[str, tuple[str, ...]],
    dict[str, Mapping[str, Any]],
]:
    catalog: ActionCatalog | None = None
    roots: list[Path] = []
    capabilities: dict[str, tuple[str, ...]] = {}
    provider_targets: dict[str, Mapping[str, Any]] = {}
    if workspace:
        loaded = load_workspace(Path(workspace))
        catalog = loaded.catalog
        roots.extend(loaded.roots)
        capabilities = dict(loaded.provider_capabilities)
        provider_targets = {
            provider_id: descriptor.target_schema
            for provider_id, descriptor in loaded.provider_descriptors.items()
        }
    if manifests:
        catalog = catalog or ActionCatalog()
        for value in manifests:
            load_action_manifest(Path(value), catalog)
    return catalog, roots, capabilities, provider_targets


def _cmd_fmt(args: argparse.Namespace) -> int:
    files = _expand(args.paths)
    if args.stdout and len(files) != 1:
        raise UsageError("--stdout requires exactly one Flow")
    changed = 0
    errors = 0
    for path in files:
        original = path.read_text(encoding="utf-8")
        try:
            formatted = format_text(original, source.flow_format(path))
        except source.FlowSourceError as error:
            location = str(path)
            if error.line is not None:
                location += f":{error.line}"
                if error.column is not None:
                    location += f":{error.column}"
            print(f"{location}: {error.message}", file=sys.stderr)
            errors += 1
            continue
        if args.stdout:
            sys.stdout.write(formatted)
            continue
        if original == formatted:
            continue
        changed += 1
        if not args.check:
            path.write_text(formatted, encoding="utf-8")
            print(f"formatted {path}")
        else:
            print(f"{path}: not canonical")
    return 1 if errors or (args.check and changed) else 0


def _cmd_lint(args: argparse.Namespace) -> int:
    files = _expand(args.paths)
    catalog, roots, provider_capabilities, provider_targets = _load_catalog(
        args.workspace, args.actions
    )
    roots.extend(Path(root) for root in args.root)
    if catalog is None:
        print("flowwright: no Action manifest; Action and covers checks are skipped", file=sys.stderr)
    findings = lint_files(
        files,
        roots=roots,
        catalog=catalog,
        check_format=not args.no_format,
        require_step_descriptions=args.require_step_descriptions,
        provider_capabilities=provider_capabilities or None,
        provider_targets=provider_targets or None,
    )
    if args.json:
        json.dump([finding.as_dict() for finding in findings], sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
    else:
        for finding in findings:
            print(finding.render())
    return 1 if findings else 0


def _cmd_hook_step_descriptions(args: argparse.Namespace) -> int:
    checked, findings = check_staged_flow_descriptions(
        root=Path(args.root) if args.root else None,
        workspace=Path(args.workspace) if args.workspace else None,
    )
    if not checked:
        print("flowwright: no staged new or modified workspace Flows")
        return 0
    if not findings:
        print(f"flowwright: {checked} staged workspace Flow(s) lint clean")
        return 0
    for finding in findings:
        print(finding.render(), file=sys.stderr)
    print(
        "flowwright: staged workspace Flow lint failed; every step in a new or edited "
        "Flow needs a description",
        file=sys.stderr,
    )
    print(
        "  fix: add descriptions (what, why, expected), run `flowwright fmt`, stage, and retry",
        file=sys.stderr,
    )
    return 1


def _cmd_actions(args: argparse.Namespace) -> int:
    catalog, _roots, _capabilities, _targets = _load_catalog(args.workspace, args.actions)
    snapshot = catalog.snapshot() if catalog is not None else {
        "schema": "flowwright.actions/v1",
        "registry_version": "",
        "actions": [],
    }
    json.dump(snapshot, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


def _cmd_snapshot(args: argparse.Namespace) -> int:
    workspace_path = Path(args.workspace)
    sources = load_action_sources(workspace_path)
    if args.source:
        sources = tuple(source for source in sources if source.get("module") == args.source)
        if not sources:
            raise UsageError(f"no Action source with module {args.source!r} in {args.workspace}")
    else:
        module_sources = tuple(source for source in sources if "module" in source)
        if len(module_sources) > 1:
            modules = ", ".join(str(source.get("module", "?")) for source in module_sources)
            raise UsageError(
                f"workspace has {len(module_sources)} Action sources ({modules}); "
                "pass --source MODULE to snapshot one manifest"
            )
    registry = load_action_registry(sources, workspace_path.parent)
    if not registry.names():
        raise UsageError("workspace Action sources define no module-backed Actions")
    text = json.dumps(registry.snapshot(), indent=2, ensure_ascii=False) + "\n"
    out = Path(args.out)
    if args.check:
        try:
            current = out.read_text(encoding="utf-8")
        except OSError as error:
            print(f"{out}: cannot read the Action snapshot: {error}", file=sys.stderr)
            return 1
        if current != text:
            source_hint = f" --source {args.source}" if args.source else ""
            print(
                f"{out}: Action snapshot is stale; regenerate it with "
                f"flowwright snapshot --workspace {args.workspace}{source_hint} --out {args.out}",
                file=sys.stderr,
            )
            return 1
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


def _cmd_matrix(args: argparse.Namespace) -> int:
    if args.merge:
        if not args.out:
            raise UsageError("matrix --merge needs --out FILE")
        documents = []
        for value in args.merge:
            path = Path(value)
            try:
                documents.append(json.loads(path.read_text(encoding="utf-8")))
            except OSError as error:
                raise InputError(f"cannot read matrix summary {path}: {error}") from error
            except json.JSONDecodeError as error:
                raise UsageError(f"{path}: invalid JSON: {error}") from error
        merged = merge_summaries(documents)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if args.report_dir:
            redactor = _report_redactor(args.workspace)
            document = redactor.redact(from_matrix_summary(merged))
            write_report_bundle(Path(args.report_dir), document)
        json.dump(merged, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return int(merged["exit_code"])

    if not args.workspace or not args.matrix_file:
        raise UsageError("matrix needs --workspace and --matrix (or --merge summaries --out FILE)")
    summary = execute_matrix(
        args.workspace,
        args.matrix_file,
        artifacts=args.artifacts,
        shard=args.shard,
        repeat=args.repeat,
        flake_budget=args.flake_budget,
        allow_danger=args.allow_danger,
        suite_path=args.suite,
        flow_patterns=args.flow_patterns,
        suite_patterns=args.suite_patterns,
        tags=args.tags,
    )
    if args.report_dir:
        redactor = _report_redactor(args.workspace)
        document = redactor.redact(from_matrix_summary(summary))
        write_report_bundle(Path(args.report_dir), document)
    json.dump(summary, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return int(summary["exit_code"])


def _suite_base(
    flow_id: str,
    role: str,
    document: Mapping[str, Any],
    *,
    case: SuiteCase | None = None,
) -> dict[str, Any]:
    base = {
        "id": flow_id,
        "flow_id": flow_id,
        "role": role,
        "tags": flow_tags(document),
    }
    if case is not None:
        base["id"] = case.id
        base["index"] = case.index
        base["axis_values"] = copy.deepcopy(case.axis_values)
    return base


def _skipped_suite_entry(
    flow_id: str,
    role: str,
    document: Mapping[str, Any],
    *,
    reason: str,
    modifier: str | None = None,
    case: SuiteCase | None = None,
) -> dict[str, Any]:
    return {
        **_suite_base(flow_id, role, document, case=case),
        "status": "skipped",
        "exit_code": 0,
        "flow_status": "skipped",
        "flow_exit_code": None,
        "error_category": None,
        "error": None,
        "cleanup_error": None,
        "cleanup_category": None,
        "failure_capture": None,
        "soft_failures": [],
        "duration_s": None,
        "artifacts": None,
        "modifier": modifier,
        "reason": reason,
    }


def _error_suite_entry(
    flow_id: str,
    role: str,
    document: Mapping[str, Any],
    error: FlowwrightError,
    *,
    modifier: str | None = None,
    reason: str | None = None,
    case: SuiteCase | None = None,
) -> dict[str, Any]:
    return {
        **_suite_base(flow_id, role, document, case=case),
        "status": "error",
        "exit_code": 2,
        "flow_status": "error",
        "flow_exit_code": 2,
        "error_category": "infrastructure",
        "error": str(error),
        "cleanup_error": None,
        "cleanup_category": None,
        "failure_capture": None,
        "soft_failures": [],
        "duration_s": None,
        "artifacts": None,
        "modifier": modifier,
        "reason": reason,
    }


def _result_suite_entry(
    flow_id: str,
    role: str,
    document: Mapping[str, Any],
    result: Any,
    artifacts: Path,
    *,
    modifier: str | None = None,
    case: SuiteCase | None = None,
) -> dict[str, Any]:
    entry = {
        **_suite_base(flow_id, role, document, case=case),
        "status": result.status,
        "exit_code": result.exit_code,
        "flow_status": result.status,
        "flow_exit_code": result.exit_code,
        "error_category": result.error_category,
        "error": result.error,
        "cleanup_error": result.cleanup_error,
        "cleanup_category": result.cleanup_category,
        "failure_capture": result.failure_capture,
        "soft_failures": list(result.soft_failures),
        "contexts": named_context_outcomes_payload(result.contexts),
        "duration_s": trace_duration_s(result.trace),
        "artifacts": str(artifacts),
        "modifier": modifier,
        "reason": None,
    }
    if modifier == "xfail" and result.status != "passed":
        entry["status"] = "xfailed"
        entry["exit_code"] = 0
        entry["reason"] = "expected failure"
    elif modifier == "xfail":
        entry["status"] = "xpassed"
        entry["exit_code"] = 1
        entry["reason"] = "expected failure but passed"
        entry["error"] = "unexpected pass: flow is marked xfail"
    elif modifier == "quarantine" and result.status != "passed":
        entry["status"] = "quarantined"
        entry["exit_code"] = 0
        entry["reason"] = "quarantined failure"
    return entry


def _case_inputs(
    suite: Any,
    case: SuiteCase,
    cli_inputs: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if not suite.axes:
        return merge_inputs(suite, cli_inputs)
    combined = copy.deepcopy(case.axis_values)
    if cli_inputs:
        combined.update(copy.deepcopy(dict(cli_inputs)))
    return merge_inputs(suite, combined)


def _run_suite_flow(
    workspace: Any,
    flows: Mapping[str, Mapping[str, Any]],
    suite: Any,
    flow_id: str,
    role: str,
    inputs: Mapping[str, Any],
    approvals: tuple[str, ...],
    suite_dir: Path,
    *,
    modifier: str | None = None,
    case: SuiteCase | None = None,
) -> dict[str, Any]:
    document = flows[flow_id]
    try:
        effective = effective_flow(suite, document, flow_id)
        (
            provider_name,
            providers,
            actions,
            catalog,
            declared_capabilities,
        ) = load_flow_runtime(workspace, effective)
        directory_id = case.id if case is not None else flow_id
        directory = run_directory(suite_dir, f"{role}-{directory_id}")
        directory.mkdir(parents=True, exist_ok=True)
        suite_meta: dict[str, Any] = {"id": suite.id, "role": role}
        if case is not None:
            suite_meta["cell"] = case.id
            suite_meta["axis_values"] = copy.deepcopy(case.axis_values)
        runner = FlowRunner(
            actions,
            providers,
            flows,
            artifacts=directory,
            approvals=approvals,
            redactor=workspace.redactor,
            max_log_bytes=workspace.evidence_policy.max_log_bytes,
            declared_capabilities=declared_capabilities,
        )
        result = runner.run(effective, inputs=inputs)
        write_evidence(
            result,
            effective,
            flows,
            catalog,
            directory,
            provider_name,
            extra={"suite": suite_meta},
            redactor=workspace.redactor,
            policy=workspace.evidence_policy,
        )
    except FlowwrightError as error:
        return _error_suite_entry(
            flow_id, role, document, error, modifier=modifier, case=case
        )
    return _result_suite_entry(
        flow_id, role, document, result, directory, modifier=modifier, case=case
    )


def _suite_totals(entries: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    totals = {
        "entries": 0,
        "passed": 0,
        "failed": 0,
        "error": 0,
        "skipped": 0,
        "xfailed": 0,
        "xpassed": 0,
        "quarantined": 0,
    }
    for entry in entries:
        totals["entries"] += 1
        status = str(entry.get("status", "error"))
        if status in totals and status != "entries":
            totals[status] += 1
    return totals


def execute_suite(
    workspace_path: str | Path,
    suite_path: str | Path,
    *,
    artifacts: str | Path | None = None,
    inputs: Mapping[str, Any] | None = None,
    allow_danger: Iterable[str] = (),
    flow_patterns: Iterable[str] = (),
    suite_patterns: Iterable[str] = (),
    tags: Iterable[str] = (),
) -> dict[str, Any]:
    """Run a suite document and return its summary.

    Setup and teardown Flows each get their own provider session, separate from every
    selected Flow. Environment values apply only around the suite execution.
    """
    workspace = load_workspace(Path(workspace_path))
    suite = load_suite(Path(suite_path))
    flows = flow_documents(workspace)
    plan = resolve_suite(suite, flows)
    filtered_flows = filter_flow_ids(
        plan.flows,
        flows,
        flow_patterns=flow_patterns,
        suite_patterns=suite_patterns,
        tags=tags,
    )
    if not filtered_flows:
        raise ConfigurationError("suite CLI filters select no Flows")
    plan = SuitePlan(tuple(filtered_flows), plan.setup, plan.teardown)
    cases = expand(suite, flows, flow_ids=filtered_flows)
    artifact_root = Path(artifacts) if artifacts else workspace.artifact_root
    if artifact_root is None:
        raise UsageError("--artifacts or workspace artifact_root is required")
    suite_dir = run_directory(
        artifact_root, f"suite-{suite.id}", keep=workspace.evidence_policy.keep_runs
    )
    suite_dir.mkdir(parents=True, exist_ok=True)
    approvals = tuple(allow_danger)
    shared_inputs = merge_inputs(suite, inputs)
    entries: list[dict[str, Any]] = []
    with suite_environment(suite.environment):
        setup_failed = False
        for flow_id in plan.setup:
            entry = _run_suite_flow(
                workspace, flows, suite, flow_id, "setup",
                shared_inputs, approvals, suite_dir,
            )
            entries.append(entry)
            if entry["status"] != "passed":
                setup_failed = True
                break
        if setup_failed:
            for case in cases:
                entries.append(
                    _skipped_suite_entry(
                        case.flow_id, "flow", flows[case.flow_id],
                        reason="setup failed",
                        case=case if suite.axes else None,
                    )
                )
        else:
            for case in cases:
                flow_id = case.flow_id
                entry_case = case if suite.axes else None
                case_id = entry_case.id if entry_case is not None else None
                modifier = modifier_for(suite, flow_id, case_id)
                if modifier == "skip":
                    entries.append(
                        _skipped_suite_entry(
                            flow_id, "flow", flows[flow_id],
                            reason="suite skip", modifier="skip", case=entry_case,
                        )
                    )
                else:
                    entries.append(
                        _run_suite_flow(
                            workspace, flows, suite, flow_id, "flow",
                            _case_inputs(suite, case, inputs), approvals, suite_dir,
                            modifier=modifier, case=entry_case,
                        )
                    )
        for flow_id in plan.teardown:
            entries.append(
                _run_suite_flow(
                    workspace, flows, suite, flow_id, "teardown",
                    shared_inputs, approvals, suite_dir,
                )
            )
    summary = {
        "schema": SUITE_SUMMARY_SCHEMA,
        "suite": {
            "id": suite.id,
            "title": suite.document.get("title"),
            "tags": list(suite.tags),
        },
        "axes": copy.deepcopy(list(suite.axes)),
        "flows": list(plan.flows),
        "setup": list(plan.setup),
        "teardown": list(plan.teardown),
        "environment_keys": sorted(suite.environment),
        "entries": entries,
        "totals": _suite_totals(entries),
        "exit_code": max((int(entry["exit_code"]) for entry in entries), default=0),
        "artifacts": str(suite_dir),
    }
    summary = workspace.redactor.redact(summary)
    (suite_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return summary


def _cmd_suite(args: argparse.Namespace) -> int:
    summary = execute_suite(
        args.workspace,
        args.suite,
        artifacts=args.artifacts,
        inputs=_parse_inputs(args.inputs),
        allow_danger=args.allow_danger,
        flow_patterns=args.flow_patterns,
        suite_patterns=args.suite_patterns,
        tags=args.tags,
    )
    if args.report_dir:
        redactor = _report_redactor(args.workspace)
        document = redactor.redact(from_suite_summary(summary))
        write_report_bundle(Path(args.report_dir), document)
    json.dump(summary, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return int(summary["exit_code"])


def _cmd_adapter_template(args: argparse.Namespace) -> int:
    destination = Path(args.destination)
    written = write_adapter_template(destination, args.id)
    payload = {
        "schema": "flowwright.adapter-template/v1",
        "id": args.id,
        "destination": str(destination),
        "files": sorted(path.name for path in written),
    }
    json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


def _report_redactor(workspace_path: str | None) -> Redactor:
    if not workspace_path:
        return Redactor()
    return load_workspace(Path(workspace_path)).redactor


def _cmd_report(args: argparse.Namespace) -> int:
    redactor = _report_redactor(args.workspace)
    document = load_report_source(Path(args.source), redactor=redactor)
    wrote_file = False
    if args.report_dir:
        write_report_bundle(Path(args.report_dir), document)
        wrote_file = True
    if args.junit or args.markdown or args.html_path:
        write_report_files(
            document,
            junit=Path(args.junit) if args.junit else None,
            markdown=Path(args.markdown) if args.markdown else None,
            html_path=Path(args.html_path) if args.html_path else None,
        )
        wrote_file = True
    annotations = render_annotations(document)
    if args.annotations:
        for line in annotations:
            print(line)
    elif not wrote_file:
        sys.stdout.write(render_markdown(document))
    return int(document.get("exit_code", 0))


def _cmd_otel_check(args: argparse.Namespace) -> int:
    document, problems = load_and_validate(Path(args.path))
    if problems:
        for problem in problems:
            print(f"otel-check: {problem}", file=sys.stderr)
        return 1
    spans = sum(
        len(scope.get("spans", []))
        for resource in document.get("resourceSpans", [])
        for scope in resource.get("scopeSpans", [])
    )
    print(f"otel-check: {spans} span(s), structure OK")
    return 0


def _cmd_console(args: argparse.Namespace) -> int:
    return serve_console(
        Path(args.workspace), host=args.host, port=args.port, open_browser=args.open
    )


def _cmd_catalog(args: argparse.Namespace) -> int:
    workspace = load_workspace(Path(args.workspace))
    inventory = build_inventory(
        workspace,
        flow_patterns=args.flow_patterns,
        suite_patterns=args.suite_patterns,
        tags=args.tags,
    )
    json.dump(inventory, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


def _cmd_coverage(args: argparse.Namespace) -> int:
    workspace = load_workspace(Path(args.workspace))
    inventory = build_inventory(
        workspace,
        flow_patterns=args.flow_patterns,
        suite_patterns=args.suite_patterns,
        tags=args.tags,
    )
    payload = {"schema": "flowwright.coverage/v1", **inventory["coverage"]}
    json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    if args.check:
        problems = (
            payload["required_uncovered"]
            or payload["expired_waivers"]
            or payload["unmatched_required"]
        )
        return 1 if problems else 0
    return 0


def _cmd_graph(args: argparse.Namespace) -> int:
    workspace = load_workspace(Path(args.workspace)) if args.workspace else None
    document, workspace = load_flow(args.flow, workspace)
    json.dump(build_graph(document, workspace), sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


def _parse_inputs(values: list[str]) -> dict[str, object]:
    inputs: dict[str, object] = {}
    for item in values:
        if "=" not in item:
            raise UsageError(f"--input expects KEY=JSON, got {item!r}")
        key, raw = item.split("=", 1)
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        inputs[key] = value
    return inputs


def _artifact_root(args, workspace) -> Path:
    root = Path(args.artifacts) if args.artifacts else (
        workspace.artifact_root if workspace is not None else None
    )
    if root is None:
        raise UsageError("--artifacts or workspace artifact_root is required")
    return root


def _cmd_run(args: argparse.Namespace) -> int:
    workspace = load_workspace(Path(args.workspace)) if args.workspace else None
    redactor = workspace.redactor if workspace else Redactor()
    policy = workspace.evidence_policy if workspace else EvidencePolicy()
    document, workspace = load_flow(args.flow, workspace)
    flow_id = str(document.get("id", "<flow>"))
    if workspace is not None:
        seed = [Path(args.flow)] if Path(args.flow).is_file() else []
        flows = flow_documents(workspace, seed)
    else:
        flows = {flow_id: document}
    (
        provider_name,
        providers,
        actions,
        catalog,
        declared_capabilities,
    ) = load_flow_runtime(workspace, document)
    faults = None
    if args.fault:
        faults = FaultRegistry(actions, [parse_fault(text) for text in args.fault])
        actions = faults
    recorder = Recorder() if args.record else None
    directory = run_directory(
        _artifact_root(args, workspace), flow_id, keep=policy.keep_runs
    )
    directory.mkdir(parents=True, exist_ok=True)
    runner = FlowRunner(
        actions,
        providers,
        flows,
        artifacts=directory,
        approvals=args.allow_danger,
        recorder=recorder,
        redactor=redactor,
        max_log_bytes=policy.max_log_bytes,
        declared_capabilities=declared_capabilities,
    )
    inputs = _parse_inputs(args.inputs)
    progress_stream = None
    progress_lock = threading.Lock()
    on_trace = None
    if args.progress:
        progress_path = Path(args.progress)
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            progress_stream = progress_path.open("w", encoding="utf-8", newline="\n")
        except OSError as error:
            raise InputError(f"cannot write progress stream {progress_path}: {error}") from error

        def on_trace(event):
            payload = redactor.redact(event.as_dict())
            line = json.dumps(payload, ensure_ascii=False, default=str) + "\n"
            with progress_lock:
                if progress_stream is None:
                    return
                try:
                    progress_stream.write(line)
                    progress_stream.flush()
                except OSError:
                    pass

        runner.on_trace = on_trace
    try:
        result = runner.run(document, inputs=inputs)
    finally:
        if progress_stream is not None:
            with progress_lock:
                progress_stream.close()
                progress_stream = None
    if faults is not None:
        for rule in faults.rules:
            if faults.counts.get(rule.action, 0) < rule.attempt:
                print(
                    f"flowwright: fault {rule.action}@{rule.attempt} never fired",
                    file=sys.stderr,
                )
    extra = {}
    if recorder is not None:
        write_recording(
            Path(args.record),
            recording_for(
                recorder,
                document=document,
                flows=flows,
                catalog=catalog,
                provider=provider_name,
                inputs=inputs,
                result=result,
            ),
            redactor=redactor,
        )
        extra["recording"] = str(Path(args.record))
    paths = write_evidence(
        result,
        document,
        flows,
        catalog,
        directory,
        provider_name,
        extra=extra or None,
        redactor=redactor,
        policy=policy,
    )
    otel_path = None
    if args.otel:
        otel_path = Path(args.otel)
        write_otel(otel_path, result.trace, flow_id=result.flow_id, redactor=redactor)
    payload = {
        "schema": "flowwright.run/v1",
        "flow_id": result.flow_id,
        "status": result.status,
        "exit_code": result.exit_code,
        "error": result.error,
        "artifacts": str(paths.directory),
    }
    if recorder is not None:
        payload["recording"] = str(Path(args.record))
    if otel_path is not None:
        payload["otel"] = str(otel_path)
    if args.report_dir:
        report_document = redactor.redact(from_result(
            result,
            kind="run",
            artifacts=paths.directory,
            inputs=inputs,
            provider=provider_name,
        ))
        write_report_bundle(Path(args.report_dir), report_document)
        payload["reports"] = str(Path(args.report_dir))
    json.dump(redactor.redact(payload), sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return result.exit_code


def _cmd_replay(args: argparse.Namespace) -> int:
    workspace = load_workspace(Path(args.workspace))
    redactor = workspace.redactor
    policy = workspace.evidence_policy
    recording = load_recording(Path(args.recording))
    flow_id = str(recording["flow_id"])
    directory = run_directory(
        _artifact_root(args, workspace), flow_id, keep=policy.keep_runs
    )
    directory.mkdir(parents=True, exist_ok=True)
    result, _registry, flows = replay_run(
        workspace,
        recording,
        artifacts=directory,
        approvals=tuple(args.allow_danger),
        redactor=redactor,
    )
    document = flows[flow_id]
    replay_info = {
        "recording": str(Path(args.recording)),
        "flow_hash": recording.get("flow_hash"),
        "registry_hash": recording.get("registry_hash"),
    }
    paths = write_evidence(
        result,
        document,
        flows,
        workspace.catalog,
        directory,
        "replay",
        extra={"replay": replay_info},
        redactor=redactor,
        policy=policy,
    )
    otel_path = None
    if args.otel:
        otel_path = Path(args.otel)
        write_otel(otel_path, result.trace, flow_id=result.flow_id, redactor=redactor)
    payload = {
        "schema": "flowwright.replay/v1",
        "flow_id": result.flow_id,
        "status": result.status,
        "exit_code": result.exit_code,
        "error": result.error,
        "artifacts": str(paths.directory),
        "recording": str(Path(args.recording)),
    }
    if otel_path is not None:
        payload["otel"] = str(otel_path)
    if args.report_dir:
        report_document = redactor.redact(from_result(
            result,
            kind="replay",
            artifacts=paths.directory,
            provider="replay",
        ))
        write_report_bundle(Path(args.report_dir), report_document)
        payload["reports"] = str(Path(args.report_dir))
    json.dump(redactor.redact(payload), sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return result.exit_code


def _add_report_dir(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--report-dir",
        metavar="DIR",
        help="Write junit.xml, summary.md, summary.html and annotations.txt here.",
    )


def _add_flow_filters(
    parser: argparse.ArgumentParser, *, suite_flag: str = "--flow-suite"
) -> None:
    parser.add_argument(
        "--flow",
        dest="flow_patterns",
        action="append",
        default=[],
        metavar="GLOB",
        help="Select Flow ids matching this glob (repeatable).",
    )
    flags = [suite_flag] if suite_flag == "--flow-suite" else [suite_flag, "--flow-suite"]
    parser.add_argument(
        *flags,
        dest="suite_patterns",
        action="append",
        default=[],
        metavar="GLOB",
        help="Select Flows whose metadata suite matches this glob (repeatable).",
    )
    parser.add_argument(
        "--tag",
        dest="tags",
        action="append",
        default=[],
        metavar="TAG",
        help="Require this Flow tag (repeatable, all required).",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="flowwright", description="Flowwright static tools.")
    parser.add_argument("--version", action="version", version=f"flowwright {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    fmt = subparsers.add_parser("fmt", help="Canonicalize Flow JSON or YAML.")
    fmt.add_argument("paths", nargs="+", metavar="PATH")
    fmt.add_argument("--check", action="store_true", help="Do not write; exit 1 if a file would change.")
    fmt.add_argument("--stdout", action="store_true", help="Print the canonical form instead of writing.")
    fmt.set_defaults(func=_cmd_fmt)

    lint = subparsers.add_parser("lint", help="Validate Flow JSON or YAML, bindings and references.")
    lint.add_argument("paths", nargs="+", metavar="PATH")
    lint.add_argument("--actions", action="append", default=[], metavar="MANIFEST",
                      help="Action manifest snapshot (repeatable).")
    lint.add_argument("--workspace", metavar="FILE", help="flowwright.workspace.json.")
    lint.add_argument("--root", action="append", default=[], metavar="DIR",
                      help="Additional root to index for call_flow resolution.")
    lint.add_argument("--no-format", action="store_true", help="Skip the canonical-format check.")
    lint.add_argument(
        "--require-step-descriptions",
        action="store_true",
        help="Report steps without a non-blank description as FLOW-035.",
    )
    lint.add_argument("--json", action="store_true", help="Print diagnostics as JSON.")
    lint.set_defaults(func=_cmd_lint)

    hook = subparsers.add_parser(
        "hook-step-descriptions",
        help="Commit-time check: lint staged new/modified workspace Flows with FLOW-035.",
    )
    hook.add_argument(
        "--workspace", metavar="FILE",
        help="Workspace file; defaults to flowwright.workspace.json at the repository root.",
    )
    hook.add_argument(
        "--root", metavar="DIR",
        help="Repository root; defaults to the git top-level directory.",
    )
    hook.set_defaults(func=_cmd_hook_step_descriptions)

    actions = subparsers.add_parser("actions", help="Print the merged Action manifest snapshot.")
    actions.add_argument("--actions", action="append", default=[], metavar="MANIFEST")
    actions.add_argument("--workspace", metavar="FILE")
    actions.set_defaults(func=_cmd_actions)

    snapshot = subparsers.add_parser(
        "snapshot", help="Write or check the Action manifest snapshot built from code."
    )
    snapshot.add_argument("--workspace", required=True, metavar="FILE")
    snapshot.add_argument("--out", required=True, metavar="FILE")
    snapshot.add_argument("--source", metavar="MODULE",
                          help="Snapshot only the Action source with this module name.")
    snapshot.add_argument("--check", action="store_true", help="Exit 1 when the file is stale.")
    snapshot.set_defaults(func=_cmd_snapshot)

    matrix = subparsers.add_parser("matrix", help="Run a Flow/input matrix or merge shard summaries.")
    matrix.add_argument("--workspace", metavar="FILE")
    matrix.add_argument("--matrix", dest="matrix_file", metavar="FILE")
    matrix.add_argument("--artifacts", metavar="DIR")
    matrix.add_argument("--shard", metavar="I/N")
    matrix.add_argument("--repeat", type=int, default=1, metavar="N")
    matrix.add_argument("--flake-budget", type=float, default=0.0, metavar="RATIO")
    matrix.add_argument("--allow-danger", action="append", default=[], metavar="ACTION")
    matrix.add_argument("--merge", nargs="+", default=None, metavar="SUMMARY")
    matrix.add_argument("--out", metavar="FILE")
    matrix.add_argument(
        "--suite", metavar="FILE",
        help="Filter matrix flows by a suite document and apply its defaults/variables/environment.",
    )
    _add_flow_filters(matrix)
    _add_report_dir(matrix)
    matrix.set_defaults(func=_cmd_matrix)

    suite = subparsers.add_parser("suite", help="Run a suite document's selected Flows.")
    suite.add_argument("suite", metavar="FILE")
    suite.add_argument("--workspace", required=True, metavar="FILE")
    suite.add_argument("--artifacts", metavar="DIR", help="Evidence root; defaults to workspace.artifact_root.")
    suite.add_argument("--input", dest="inputs", action="append", default=[], metavar="KEY=JSON")
    suite.add_argument(
        "--allow-danger",
        action="append",
        default=[],
        metavar="ACTION",
        help="Approve one destructive Action for this suite run (repeatable).",
    )
    _add_flow_filters(suite)
    _add_report_dir(suite)
    suite.set_defaults(func=_cmd_suite)

    report = subparsers.add_parser(
        "report",
        help="Render JUnit/Markdown/HTML reports or CI annotations from evidence or a summary.",
    )
    report.add_argument(
        "source", metavar="PATH",
        help="Run evidence directory, or matrix/suite summary JSON (or its directory).",
    )
    report.add_argument("--workspace", metavar="FILE", help="Workspace whose redaction policy applies.")
    report.add_argument("--report-dir", metavar="DIR",
                        help="Write junit.xml, summary.md, summary.html and annotations.txt here.")
    report.add_argument("--junit", metavar="FILE")
    report.add_argument("--markdown", metavar="FILE")
    report.add_argument("--html", dest="html_path", metavar="FILE")
    report.add_argument("--annotations", choices=["github"], metavar="FORMAT",
                        help="Print CI annotations (currently: github).")
    report.set_defaults(func=_cmd_report)

    adapter_template = subparsers.add_parser(
        "adapter-template", help="Scaffold a provider descriptor, SDK provider, Actions and conformance test."
    )
    adapter_template.add_argument("destination", metavar="DIR")
    adapter_template.add_argument("--id", required=True, metavar="ID",
                                  help="Provider id / capability token (lowercase).")
    adapter_template.set_defaults(func=_cmd_adapter_template)

    otel_check = subparsers.add_parser("otel-check", help="Validate an OTLP/JSON trace document.")
    otel_check.add_argument("path", metavar="FILE")
    otel_check.set_defaults(func=_cmd_otel_check)

    console = subparsers.add_parser("console", help="Serve the local workspace console and execution queue.")
    console.add_argument("--workspace", required=True, metavar="FILE")
    console.add_argument("--host", default="127.0.0.1", help="Bind address (default: loopback).")
    console.add_argument("--port", type=int, default=0, help="Port; 0 picks a free one.")
    console.add_argument("--open", action="store_true", help="Open the page in the default browser.")
    console.set_defaults(func=_cmd_console)

    catalog = subparsers.add_parser("catalog", aliases=["inventory"],
                                    help="Print the read-only Flow/Action inventory and coverage.")
    catalog.add_argument("--workspace", required=True, metavar="FILE")
    _add_flow_filters(catalog, suite_flag="--suite")
    catalog.set_defaults(func=_cmd_catalog)

    coverage = subparsers.add_parser("coverage", help="Print coverage derived from Actions and covers.")
    coverage.add_argument("--workspace", required=True, metavar="FILE")
    coverage.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 when required Actions are uncovered, waivers expired or required patterns match nothing.",
    )
    _add_flow_filters(coverage, suite_flag="--suite")
    coverage.set_defaults(func=_cmd_coverage)

    graph = subparsers.add_parser("graph", help="Print one Flow's static graph as JSON.")
    graph.add_argument("flow", metavar="FLOW", help="Flow id under the workspace roots, or a flow file.")
    graph.add_argument("--workspace", metavar="FILE")
    graph.set_defaults(func=_cmd_graph)

    run = subparsers.add_parser("run", help="Run a Flow with its provider and write evidence.")
    run.add_argument("flow", metavar="FLOW", help="Flow id under the workspace roots, or a flow file.")
    run.add_argument("--workspace", metavar="FILE")
    run.add_argument("--artifacts", metavar="DIR", help="Evidence root; defaults to workspace.artifact_root.")
    run.add_argument("--input", dest="inputs", action="append", default=[], metavar="KEY=JSON")
    run.add_argument(
        "--allow-danger",
        action="append",
        default=[],
        metavar="ACTION",
        help="Approve one destructive Action for this run (repeatable).",
    )
    run.add_argument("--record", metavar="FILE", help="Write the Action stream to a recording.")
    run.add_argument("--otel", metavar="FILE", help="Write the run trace as OTLP/JSON.")
    run.add_argument(
        "--progress",
        metavar="FILE",
        help="Stream redacted trace events as JSON lines while the Flow runs.",
    )
    run.add_argument(
        "--fault",
        action="append",
        default=[],
        metavar="ACTION=CATEGORY[@N]",
        help="Inject a deterministic Action failure on one occurrence (repeatable).",
    )
    _add_report_dir(run)
    run.set_defaults(func=_cmd_run)

    replay = subparsers.add_parser(
        "replay", help="Replay a recording without an engine and compare the verdict."
    )
    replay.add_argument("recording", metavar="RECORDING")
    replay.add_argument("--workspace", required=True, metavar="FILE")
    replay.add_argument("--artifacts", metavar="DIR")
    replay.add_argument("--otel", metavar="FILE", help="Write the replay trace as OTLP/JSON.")
    replay.add_argument(
        "--allow-danger",
        action="append",
        default=[],
        metavar="ACTION",
        help="Approve one destructive Action for this replay (repeatable).",
    )
    _add_report_dir(replay)
    replay.set_defaults(func=_cmd_replay)

    return parser


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--list-actions" in raw:
        raw = ["actions", *[item for item in raw if item != "--list-actions"]]
    parser = build_parser()
    args = parser.parse_args(raw)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except FlowwrightError as error:
        print(f"flowwright: {error}", file=sys.stderr)
        return error.exit_code
    except OSError as error:
        print(f"flowwright: {error}", file=sys.stderr)
        return 2
