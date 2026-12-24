"""Turn a run, matrix or suite verdict into JUnit XML, Markdown, HTML and CI annotations."""

from __future__ import annotations

import html
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable, Mapping

from .contexts import named_context_outcomes_payload
from .errors import ConfigurationError, InputError
from .matrix import SUMMARY_SCHEMA as MATRIX_SUMMARY_SCHEMA
from .redaction import Redactor
from .suite import SUMMARY_SCHEMA as SUITE_SUMMARY_SCHEMA
from .trace import trace_duration_s

REPORT_SCHEMA = "flowwright.report/v1"


def _case(
    *,
    group: str,
    name: str,
    status: str,
    exit_code: int,
    error: str | None = None,
    error_category: str | None = None,
    cleanup_error: str | None = None,
    cleanup_category: str | None = None,
    failure_capture: Any = None,
    soft_failures: Iterable[str] = (),
    artifacts: str | None = None,
    duration_s: float | None = None,
    inputs: Any = None,
    attempts: int = 1,
    flaky: bool = False,
    modifier: str | None = None,
    reason: str | None = None,
    contexts: Any = None,
    axis_values: Any = None,
) -> dict[str, Any]:
    return {
        "group": group,
        "name": name,
        "status": status,
        "exit_code": int(exit_code),
        "error": error,
        "error_category": error_category,
        "cleanup_error": cleanup_error,
        "cleanup_category": cleanup_category,
        "failure_capture": failure_capture,
        "soft_failures": list(soft_failures),
        "contexts": list(contexts or []),
        "axis_values": axis_values,
        "artifacts": artifacts,
        "duration_s": duration_s,
        "inputs": inputs,
        "attempts": int(attempts),
        "flaky": bool(flaky),
        "modifier": modifier,
        "reason": reason,
    }


def _status_for_exit(exit_code: int) -> str:
    if exit_code == 0:
        return "passed"
    return "error" if exit_code == 2 else "failed"


def _totals(cases: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    totals = {"cases": 0, "passed": 0, "failed": 0, "error": 0, "skipped": 0, "flaky": 0}
    for case in cases:
        totals["cases"] += 1
        status = str(case.get("status", "error"))
        if status in ("failed", "xpassed"):
            totals["failed"] += 1
        elif status == "error":
            totals["error"] += 1
        elif status in ("skipped", "xfailed", "quarantined"):
            totals["skipped"] += 1
        elif status == "passed":
            totals["passed"] += 1
        if case.get("flaky"):
            totals["flaky"] += 1
    return totals


def _document(kind: str, name: str, exit_code: int, cases: list[dict[str, Any]], status: str | None = None) -> dict[str, Any]:
    return {
        "schema": REPORT_SCHEMA,
        "kind": kind,
        "name": name,
        "status": status or _status_for_exit(exit_code),
        "exit_code": int(exit_code),
        "totals": _totals(cases),
        "cases": cases,
    }


def from_result(
    result: Any,
    *,
    kind: str = "run",
    name: str | None = None,
    artifacts: str | Path | None = None,
    inputs: Any = None,
    provider: str | None = None,
) -> dict[str, Any]:
    case = _case(
        group=provider or kind,
        name=name or str(result.flow_id),
        status=result.status,
        exit_code=result.exit_code,
        error=result.error,
        error_category=result.error_category,
        cleanup_error=result.cleanup_error,
        cleanup_category=result.cleanup_category,
        failure_capture=result.failure_capture,
        soft_failures=result.soft_failures,
        artifacts=None if artifacts is None else str(artifacts),
        duration_s=trace_duration_s(result.trace),
        inputs=inputs,
        contexts=named_context_outcomes_payload(getattr(result, "contexts", ())),
    )
    return _document(kind, name or str(result.flow_id), result.exit_code, [case], result.status)


def from_matrix_summary(summary: Mapping[str, Any]) -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    for cell in summary.get("cells", []):
        attempts = cell.get("attempts") or []
        duration = cell.get("duration_s")
        if duration is None and attempts:
            duration = attempts[-1].get("duration_s")
        cases.append(_case(
            group="matrix",
            name=str(cell.get("id") or cell.get("flow_id") or "cell"),
            status=str(cell.get("status", "error")),
            exit_code=int(cell.get("exit_code", 2)),
            error=cell.get("error"),
            error_category=cell.get("error_category"),
            cleanup_error=cell.get("cleanup_error"),
            cleanup_category=cell.get("cleanup_category"),
            failure_capture=cell.get("failure_capture"),
            soft_failures=cell.get("soft_failures") or (),
            artifacts=cell.get("artifacts"),
            duration_s=duration,
            inputs=cell.get("inputs"),
            attempts=len(attempts),
            flaky=bool(cell.get("flaky")),
            modifier=cell.get("modifier"),
            reason=cell.get("reason"),
            contexts=named_context_outcomes_payload(cell.get("contexts") or []),
            axis_values=(
                dict(cell["inputs"])
                if isinstance(cell.get("inputs"), Mapping) and cell.get("inputs")
                else None
            ),
        ))
    lifecycle = summary.get("lifecycle")
    if isinstance(lifecycle, Mapping):
        for phase in ("setup", "teardown"):
            entries = lifecycle.get(phase)
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, Mapping):
                    continue
                cases.append(_case(
                    group=phase,
                    name=str(entry.get("id") or entry.get("flow_id") or phase),
                    status=str(entry.get("status", "error")),
                    exit_code=int(entry.get("exit_code", 2)),
                    error=entry.get("error"),
                    error_category=entry.get("error_category"),
                    cleanup_error=entry.get("cleanup_error"),
                    cleanup_category=entry.get("cleanup_category"),
                    failure_capture=entry.get("failure_capture"),
                    soft_failures=entry.get("soft_failures") or (),
                    artifacts=entry.get("artifacts"),
                    duration_s=entry.get("duration_s"),
                    modifier=entry.get("modifier"),
                    reason=entry.get("reason"),
                    contexts=named_context_outcomes_payload(entry.get("contexts") or []),
                ))
    exit_code = int(summary.get("exit_code", 0))
    matrix_id = str(summary.get("matrix_id") or "matrix")
    return _document("matrix", matrix_id, exit_code, cases)


def from_suite_summary(summary: Mapping[str, Any]) -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    for entry in summary.get("entries", []):
        role = str(entry.get("role", "flow"))
        flow_id = str(entry.get("id") or entry.get("flow_id") or "flow")
        cases.append(_case(
            group=role,
            name=flow_id,
            status=str(entry.get("status", "error")),
            exit_code=int(entry.get("exit_code", 2)),
            error=entry.get("error"),
            error_category=entry.get("error_category"),
            cleanup_error=entry.get("cleanup_error"),
            cleanup_category=entry.get("cleanup_category"),
            failure_capture=entry.get("failure_capture"),
            soft_failures=entry.get("soft_failures") or (),
            artifacts=entry.get("artifacts"),
            duration_s=entry.get("duration_s"),
            modifier=entry.get("modifier"),
            reason=entry.get("reason"),
            contexts=named_context_outcomes_payload(entry.get("contexts") or []),
            axis_values=(
                dict(entry["axis_values"])
                if isinstance(entry.get("axis_values"), Mapping)
                else None
            ),
            attempts=len(entry.get("attempts") or []) or 1,
            flaky=bool(entry.get("flaky")),
        ))
    exit_code = int(summary.get("exit_code", 0))
    suite = summary.get("suite") if isinstance(summary.get("suite"), Mapping) else {}
    name = str(suite.get("id") or summary.get("suite_id") or "suite")
    return _document("suite", name, exit_code, cases)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise InputError(f"cannot read report input {path}: {error}") from error
    except json.JSONDecodeError as error:
        raise ConfigurationError(f"{path}:{error.lineno}:{error.colno}: invalid JSON: {error.msg}") from error


def from_evidence_directory(directory: Path) -> dict[str, Any]:
    directory = Path(directory)
    outcome = _read_json(directory / "outcome.json") if (directory / "outcome.json").is_file() else {}
    manifest = _read_json(directory / "manifest.json") if (directory / "manifest.json").is_file() else {}
    if not isinstance(outcome, dict) or not isinstance(manifest, dict) or not (outcome or manifest):
        raise InputError(f"{directory}: no outcome.json or manifest.json")
    trace_path = directory / "trace.jsonl"
    trace: list[Any] = []
    if trace_path.is_file():
        for line in trace_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                trace.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    flow_id = str(outcome.get("flow_id") or manifest.get("flow_id") or directory.name)
    provider = str(manifest.get("provider") or "run")
    exit_code = int(outcome.get("exit_code", 0))
    status = str(outcome.get("status") or _status_for_exit(exit_code))
    kind = "replay" if provider == "replay" else "run"
    case = _case(
        group=provider,
        name=flow_id,
        status=status,
        exit_code=exit_code,
        error=outcome.get("error"),
        error_category=outcome.get("error_category"),
        cleanup_error=outcome.get("cleanup_error"),
        cleanup_category=outcome.get("cleanup_category"),
        failure_capture=outcome.get("failure_capture"),
        soft_failures=outcome.get("soft_failures") or (),
        artifacts=str(directory),
        duration_s=trace_duration_s(trace),
        contexts=named_context_outcomes_payload(outcome.get("contexts") or []),
    )
    return _document(kind, flow_id, exit_code, [case], status)


def load_report_source(path: Path, *, redactor: Redactor | None = None) -> dict[str, Any]:
    path = Path(path)
    if path.is_dir():
        if (path / "outcome.json").is_file() or (path / "manifest.json").is_file():
            document = from_evidence_directory(path)
            return (redactor or Redactor()).redact(document)
        summary = path / "summary.json"
        if summary.is_file():
            path = summary
        else:
            raise InputError(f"{path}: no run evidence or summary.json")
    document = _read_json(path)
    if not isinstance(document, dict):
        raise ConfigurationError(f"{path}: report input must be a JSON object")
    schema = document.get("schema")
    if schema == REPORT_SCHEMA:
        report = document
    elif schema == MATRIX_SUMMARY_SCHEMA:
        report = from_matrix_summary(document)
    elif schema == SUITE_SUMMARY_SCHEMA:
        report = from_suite_summary(document)
    else:
        raise ConfigurationError(f"{path}: unsupported report input schema {schema!r}")
    return (redactor or Redactor()).redact(report)


def _context_lines(case: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    for context in case.get("contexts") or []:
        if not isinstance(context, Mapping):
            continue
        name = str(context.get("name", "context"))
        provider = str(context.get("provider", ""))
        parts: list[str] = []
        if provider:
            parts.append(f"provider={provider}")
        close = context.get("close")
        if isinstance(close, Mapping):
            state = "clean" if close.get("clean", True) else "failed"
            detail = close.get("reason") or close.get("notes")
            parts.append(f"close={state}" + (f" ({detail})" if detail else ""))
        if context.get("close_error"):
            parts.append(f"close_error={context['close_error']}")
        if context.get("failure_capture") is not None:
            parts.append(
                "failure_capture="
                + json.dumps(context["failure_capture"], ensure_ascii=False, sort_keys=True)
            )
        if context.get("artifacts"):
            parts.append(f"artifacts={context['artifacts']}")
        head = f"context {name}" + (f" [{provider}]" if provider else "")
        lines.append(head + (": " + "; ".join(parts) if parts else ""))
    return lines


def _details_lines(case: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    if case.get("error"):
        lines.append(f"error: {case['error']}")
    if case.get("cleanup_error"):
        lines.append(f"cleanup error: {case['cleanup_error']}")
    for failure in case.get("soft_failures") or []:
        lines.append(f"soft failure: {failure}")
    if case.get("failure_capture"):
        lines.append(
            "failure capture: "
            + json.dumps(case["failure_capture"], ensure_ascii=False, sort_keys=True)
        )
    axis_values = case.get("axis_values")
    if isinstance(axis_values, Mapping) and axis_values:
        lines.append(
            "axis_values: "
            + json.dumps(axis_values, ensure_ascii=False, sort_keys=True)
        )
    lines.extend(_context_lines(case))
    if case.get("reason"):
        lines.append(f"reason: {case['reason']}")
    if case.get("artifacts"):
        lines.append(f"artifacts: {case['artifacts']}")
    return lines


def _junit_kind(status: str) -> str:
    if status == "passed":
        return "passed"
    if status in ("failed", "xpassed"):
        return "failure"
    if status == "error":
        return "error"
    return "skipped"


def _seconds(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{max(0.0, float(value)):.3f}"
    return "0.000"


def render_junit(document: Mapping[str, Any]) -> str:
    cases = list(document.get("cases", []))
    totals = _totals(cases)
    total_seconds = sum(float(case.get("duration_s") or 0.0) for case in cases)
    root = ET.Element("testsuites", {
        "name": "flowwright",
        "tests": str(totals["cases"]),
        "failures": str(totals["failed"]),
        "errors": str(totals["error"]),
        "skipped": str(totals["skipped"]),
        "time": _seconds(total_seconds),
    })
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for case in cases:
        groups.setdefault(str(case.get("group", "flowwright")), []).append(case)
    for group, group_cases in groups.items():
        group_totals = _totals(group_cases)
        group_seconds = sum(float(case.get("duration_s") or 0.0) for case in group_cases)
        suite = ET.SubElement(root, "testsuite", {
            "name": group,
            "tests": str(group_totals["cases"]),
            "failures": str(group_totals["failed"]),
            "errors": str(group_totals["error"]),
            "skipped": str(group_totals["skipped"]),
            "time": _seconds(group_seconds),
        })
        for case in group_cases:
            testcase = ET.SubElement(suite, "testcase", {
                "classname": group,
                "name": str(case.get("name", "case")),
                "time": _seconds(case.get("duration_s")),
            })
            kind = _junit_kind(str(case.get("status", "error")))
            detail = "\n".join(_details_lines(case))
            if kind == "failure":
                element = ET.SubElement(testcase, "failure", {
                    "message": str(case.get("error") or case.get("reason") or case.get("status")),
                    "type": str(case.get("error_category") or case.get("status")),
                })
                element.text = detail
            elif kind == "error":
                element = ET.SubElement(testcase, "error", {
                    "message": str(case.get("error") or case.get("status")),
                    "type": str(case.get("error_category") or "error"),
                })
                element.text = detail
            elif kind == "skipped":
                message = case.get("reason") or case.get("error") or case.get("status")
                ET.SubElement(testcase, "skipped", {"message": str(message)})
            system_lines: list[str] = []
            if case.get("inputs") is not None:
                system_lines.append(
                    "inputs: " + json.dumps(case["inputs"], ensure_ascii=False, sort_keys=True)
                )
            axis_values = case.get("axis_values")
            if isinstance(axis_values, Mapping) and axis_values:
                system_lines.append(
                    "axis_values: "
                    + json.dumps(axis_values, ensure_ascii=False, sort_keys=True)
                )
            system_lines.extend(_context_lines(case))
            if system_lines:
                ET.SubElement(testcase, "system-out").text = "\n".join(system_lines)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True).decode("utf-8") + "\n"


def _md(text: Any) -> str:
    value = str(text).replace("\r\n", "\n").replace("\r", "\n")
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>")


def render_markdown(document: Mapping[str, Any]) -> str:
    cases = list(document.get("cases", []))
    totals = _totals(cases)
    counts = (
        f"{totals['cases']} case(s): {totals['passed']} passed, {totals['failed']} failed, "
        f"{totals['error']} error, {totals['skipped']} skipped"
    )
    if totals["flaky"]:
        counts += f", {totals['flaky']} flaky"
    lines = [
        f"# Flowwright {document.get('kind', 'run')} report: {_md(document.get('name', ''))}",
        "",
        f"**Status:** {document.get('status', 'unknown')} · exit {document.get('exit_code', 0)} · {counts}",
        "",
        "| Case | Group | Status | Category | Time | Details |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for case in cases:
        details = [line for line in _details_lines(case) if not line.startswith("artifacts:")]
        if case.get("inputs") is not None:
            details.insert(0, "inputs: " + json.dumps(case["inputs"], ensure_ascii=False, sort_keys=True))
        if case.get("flaky"):
            details.insert(0, f"flaky ({case.get('attempts', '?')} attempts)")
        lines.append(
            "| {} | {} | {} | {} | {} | {} |".format(
                _md(case.get("name", "")),
                _md(case.get("group", "")),
                _md(case.get("status", "")),
                _md(case.get("error_category") or ""),
                _seconds(case.get("duration_s")),
                _md("; ".join(details)),
            )
        )
    non_passing = [
        case for case in cases
        if case.get("status") not in ("passed",)
    ]
    if non_passing:
        lines.extend(["", "## Non-passing cases"])
        for case in non_passing:
            lines.extend([
                "",
                f"### {_md(case.get('name', ''))} ({_md(case.get('group', ''))}) — {case.get('status')}",
                "",
            ])
            details = _details_lines(case)
            if case.get("inputs") is not None:
                details.append("inputs: " + json.dumps(case["inputs"], ensure_ascii=False, sort_keys=True))
            if not details:
                details.append("no details")
            lines.extend(f"- {_md(detail)}" for detail in details)
    return "\n".join(lines) + "\n"


def _html_status_class(status: str) -> str:
    if status in ("passed",):
        return "passed"
    if status in ("failed", "xpassed"):
        return "failed"
    if status == "error":
        return "error"
    return "skipped"


def render_html(document: Mapping[str, Any]) -> str:
    cases = list(document.get("cases", []))
    totals = _totals(cases)
    title = f"Flowwright {document.get('kind', 'run')} report: {document.get('name', '')}"
    counts = (
        f"{totals['cases']} cases · {totals['passed']} passed · {totals['failed']} failed · "
        f"{totals['error']} error · {totals['skipped']} skipped"
    )
    rows: list[str] = []
    details: list[str] = []
    for index, case in enumerate(cases):
        status = str(case.get("status", ""))
        css = _html_status_class(status)
        inputs = ""
        if case.get("inputs") is not None:
            inputs = json.dumps(case["inputs"], ensure_ascii=False, sort_keys=True)
        rows.append(
            "<tr>"
            f"<td>{html.escape(str(case.get('name', '')))}</td>"
            f"<td>{html.escape(str(case.get('group', '')))}</td>"
            f"<td><span class=\"status {css}\">{html.escape(status)}</span></td>"
            f"<td>{html.escape(str(case.get('error_category') or ''))}</td>"
            f"<td class=\"time\">{_seconds(case.get('duration_s'))}s</td>"
            f"<td>{html.escape(inputs)}</td>"
            "</tr>"
        )
        detail_lines = _details_lines(case)
        if detail_lines or inputs:
            if inputs and not any(line.startswith("inputs:") for line in detail_lines):
                detail_lines.insert(0, "inputs: " + inputs)
            details.append(
                f"<details id=\"case-{index}\">"
                f"<summary>{html.escape(str(case.get('name', '')))} — {html.escape(status)}</summary>"
                "<pre>" + html.escape("\n".join(detail_lines) or "no details") + "</pre>"
                "</details>"
            )
    status_class = _html_status_class(str(document.get("status", "")))
    return (
        "<!doctype html>\n"
        "<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{html.escape(title)}</title>\n"
        "<style>\n"
        "body{font-family:system-ui,-apple-system,sans-serif;margin:2rem;color:#1f2328;background:#fff;}\n"
        "h1{font-size:1.4rem;} .summary{display:flex;gap:.75rem;flex-wrap:wrap;margin:1rem 0;}\n"
        ".summary span{padding:.35rem .7rem;border-radius:.4rem;background:#f1f3f5;}\n"
        "table{border-collapse:collapse;width:100%;margin-top:1rem;font-size:.9rem;}\n"
        "th,td{border-bottom:1px solid #e1e4e8;padding:.45rem .5rem;text-align:left;vertical-align:top;}\n"
        "th{font-weight:600;background:#f6f8fa;} .time{white-space:nowrap;}\n"
        ".status{padding:.1rem .45rem;border-radius:1rem;font-size:.8rem;font-weight:600;}\n"
        ".status.passed{background:#e6f4ea;color:#137333;} .status.failed{background:#fce8e6;color:#c5221f;}\n"
        ".status.error{background:#fef3e0;color:#a85b00;} .status.skipped{background:#eef0f2;color:#57606a;}\n"
        "details{margin:.6rem 0;} pre{overflow:auto;background:#f6f8fa;padding:.7rem;border-radius:.4rem;}\n"
        "</style>\n</head>\n<body>\n"
        f"<h1>{html.escape(title)}</h1>\n"
        f"<p>status <span class=\"status {status_class}\">{html.escape(str(document.get('status', '')))}</span>"
        f" · exit {int(document.get('exit_code', 0))}</p>\n"
        f"<div class=\"summary\"><span>{html.escape(counts)}</span></div>\n"
        "<table>\n<thead><tr><th>Case</th><th>Group</th><th>Status</th><th>Category</th>"
        "<th>Time</th><th>Inputs</th></tr></thead>\n<tbody>\n"
        + "\n".join(rows)
        + "\n</tbody>\n</table>\n"
        + "\n".join(details)
        + "\n</body>\n</html>\n"
    )


def _annotation_escape(value: str, *, property_value: bool = False) -> str:
    escaped = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if property_value:
        escaped = escaped.replace(":", "%3A").replace(",", "%2C")
    return escaped


def render_annotations(document: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    for case in document.get("cases", []):
        name = str(case.get("name", "case"))
        status = str(case.get("status", "error"))
        title = _annotation_escape(
            f"Flowwright {document.get('kind', 'run')} {name}", property_value=True
        )
        if status in ("failed", "error", "xpassed"):
            message_parts: list[str] = []
            if case.get("error_category"):
                message_parts.append(f"[{case['error_category']}]")
            if case.get("error"):
                message_parts.append(str(case["error"]))
            elif case.get("status"):
                message_parts.append(f"status {status}")
            if case.get("cleanup_error"):
                message_parts.append(f"cleanup: {case['cleanup_error']}")
            for failure in case.get("soft_failures") or []:
                message_parts.append(f"soft: {failure}")
            axis_values = case.get("axis_values")
            if isinstance(axis_values, Mapping) and axis_values:
                message_parts.append(
                    "axis: "
                    + json.dumps(axis_values, ensure_ascii=False, sort_keys=True)
                )
            if case.get("artifacts"):
                message_parts.append(f"artifacts: {case['artifacts']}")
            command = "error"
            message = " ".join(message_parts)
        elif case.get("flaky"):
            command = "warning"
            message = f"flaky: passed after {case.get('attempts', '?')} attempts"
        else:
            continue
        lines.append(f"::{command} title={title}::{_annotation_escape(message)}")
    return lines


def write_report_files(
    document: Mapping[str, Any],
    *,
    junit: Path | None = None,
    markdown: Path | None = None,
    html_path: Path | None = None,
    annotations: Path | None = None,
) -> None:
    if junit is not None:
        Path(junit).parent.mkdir(parents=True, exist_ok=True)
        Path(junit).write_text(render_junit(document), encoding="utf-8")
    if markdown is not None:
        Path(markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(markdown).write_text(render_markdown(document), encoding="utf-8")
    if html_path is not None:
        Path(html_path).parent.mkdir(parents=True, exist_ok=True)
        Path(html_path).write_text(render_html(document), encoding="utf-8")
    if annotations is not None:
        Path(annotations).parent.mkdir(parents=True, exist_ok=True)
        lines = render_annotations(document)
        Path(annotations).write_text(
            "".join(line + "\n" for line in lines), encoding="utf-8"
        )


def write_report_bundle(directory: Path, document: Mapping[str, Any]) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    write_report_files(
        document,
        junit=directory / "junit.xml",
        markdown=directory / "summary.md",
        html_path=directory / "summary.html",
        annotations=directory / "annotations.txt",
    )
    return directory
