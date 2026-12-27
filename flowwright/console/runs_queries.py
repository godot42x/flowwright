"""Run evidence, recordings, OTel, test-plan, matrix and suite-result queries."""

from __future__ import annotations

import json
import mimetypes
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from ..catalog import build_graph, build_inventory, flow_documents, iter_steps, load_flow
from ..matrix import SUMMARY_SCHEMA as MATRIX_SUMMARY_SCHEMA, load_matrix
from ..otel import build_document, validate as validate_otel
from ..suite import SUMMARY_SCHEMA as SUITE_SUMMARY_SCHEMA, load_suite, resolve_suite
from ..trace import TraceEvent
from .common import (
    _CONTENT_TYPES,
    ConsoleError,
    Response,
    _display_relative,
    _read_json,
    _read_trace,
    _tail,
    _text_value,
)


class RunsQueriesMixin:
    def _root(self) -> Path | None:
        root = self.workspace.artifact_root
        if root is None or not root.is_dir():
            return None
        return root.resolve()
    def _run_rows(self) -> list[dict[str, Any]]:
        root = self._root()
        if root is None:
            return []
        rows: list[dict[str, Any]] = []
        for directory in root.iterdir():
            if not directory.is_dir() or not directory.resolve().is_relative_to(root):
                continue
            if not (directory / "outcome.json").is_file() and not (directory / "manifest.json").is_file():
                continue
            outcome = _read_json(directory / "outcome.json")
            manifest = _read_json(directory / "manifest.json")
            outcome = outcome if isinstance(outcome, dict) else {}
            manifest = manifest if isinstance(manifest, dict) else {}
            try:
                modified = directory.stat().st_mtime
            except OSError:
                modified = 0.0
            rows.append({
                "name": directory.name,
                "modified": modified,
                "flow_id": outcome.get("flow_id") or manifest.get("flow_id"),
                "status": outcome.get("status"),
                "exit_code": outcome.get("exit_code"),
                "error_category": outcome.get("error_category"),
                "error": outcome.get("error"),
                "flow_hash": outcome.get("flow_hash") or manifest.get("flow_hash"),
            })
        rows.sort(key=lambda row: (row["modified"], row["name"]), reverse=True)
        return rows
    def run_detail(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        manifest = _read_json(directory / "manifest.json")
        outcome = _read_json(directory / "outcome.json")
        trace = _read_trace(directory / "trace.jsonl")
        files = []
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or not path.resolve().is_relative_to(directory):
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            files.append({"path": path.relative_to(directory).as_posix(), "size": size})
        recording = self._recording_for(directory, manifest)
        otel = self._otel_for(directory, manifest, trace, outcome)
        return {
            "schema": "flowwright.console.run/v1",
            "name": directory.name,
            "manifest": manifest,
            "outcome": outcome,
            "trace": trace,
            "files": files,
            "screenshots": self._screenshots(directory, manifest, trace),
            "recording": recording,
            "otel": None if otel is None else {k: v for k, v in otel.items() if k != "document"},
        }
    def _screenshots(
        self,
        directory: Path,
        manifest: Mapping[str, Any],
        trace: list[Any],
    ) -> list[dict[str, Any]]:
        raw_entries = manifest.get("artifact_index")
        entries: list[dict[str, Any]] = []
        if isinstance(raw_entries, list):
            entries = [entry for entry in raw_entries if isinstance(entry, dict)]
        if not entries:
            entries = [
                event["detail"]
                for event in trace
                if isinstance(event, dict)
                and event.get("kind") == "artifact"
                and isinstance(event.get("detail"), dict)
            ]
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in entries:
            relative = entry.get("path")
            if not isinstance(relative, str) or not relative or relative in seen:
                continue
            media_type = str(entry.get("media_type") or "")
            role = str(entry.get("role") or "")
            is_image = media_type.startswith("image/") or relative.lower().endswith(
                (".png", ".jpg", ".jpeg", ".webp", ".bmp")
            )
            if not is_image and "screenshot" not in role:
                continue
            candidate = (directory / relative).resolve()
            if not candidate.is_relative_to(directory) or not candidate.is_file():
                continue
            seen.add(relative)
            row: dict[str, Any] = {
                "name": entry.get("name") or candidate.name,
                "path": relative,
                "media_type": media_type or "image/png",
                "role": role or "screenshot",
                "label": entry.get("label") or "",
                "context": entry.get("context") or "default",
                "pointer": entry.get("pointer") or "",
            }
            if entry.get("step_id"):
                row["step_id"] = entry["step_id"]
            rows.append(row)
        image_suffixes = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            try:
                resolved_path = path.resolve()
                if not resolved_path.is_relative_to(directory):
                    continue
                relative = resolved_path.relative_to(directory).as_posix()
            except OSError:
                continue
            if relative in seen or path.suffix.lower() not in image_suffixes:
                continue
            rows.append({
                "name": path.stem,
                "path": relative,
                "media_type": _CONTENT_TYPES.get(path.suffix.lower(), "image/png"),
                "role": "screenshot",
                "label": "",
                "context": "default",
                "pointer": "",
            })
        return rows
    def run_otel(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        manifest = _read_json(directory / "manifest.json")
        outcome = _read_json(directory / "outcome.json")
        trace = _read_trace(directory / "trace.jsonl")
        otel = self._otel_for(directory, manifest, trace, outcome)
        if otel is None:
            raise ConsoleError(404, f"no OTel document for run: {name}")
        return {
            "schema": "flowwright.console.otel/v1",
            "name": directory.name,
            "source": otel["source"],
            "path": otel["path"],
            "problems": otel["problems"],
            "document": otel["document"],
        }
    def _allowed_artifact_path(self, value: Any) -> Path | None:
        if not isinstance(value, str) or not value:
            return None
        path = Path(value)
        if not path.is_absolute():
            path = self.workspace.root / path
        try:
            resolved = path.resolve()
        except OSError:
            return None
        roots = [self.workspace.root.resolve()]
        artifact_root = self._root()
        if artifact_root is not None:
            roots.append(artifact_root)
        if not any(resolved.is_relative_to(root) for root in roots):
            return None
        return resolved if resolved.is_file() else None
    def _recording_for(
        self, directory: Path, manifest: Any
    ) -> dict[str, Any] | None:
        candidates: list[tuple[str, Path]] = []
        if isinstance(manifest, dict) and manifest.get("recording"):
            resolved = self._allowed_artifact_path(manifest.get("recording"))
            if resolved is not None:
                candidates.append((str(manifest["recording"]), resolved))
        for path in sorted(directory.glob("*.json")):
            if path.name in ("manifest.json", "outcome.json", "failure-bundle.json"):
                continue
            candidates.append((path.name, path))
        seen: set[Path] = set()
        for source, path in candidates:
            if path in seen or not path.is_file():
                continue
            seen.add(path)
            document = _read_json(path)
            if isinstance(document, dict) and document.get("schema") == "flowwright.recording/v1":
                return {"source": source, "document": document}
        return None
    def _otel_for(
        self,
        directory: Path,
        manifest: Any,
        trace: list[Any],
        outcome: Any,
    ) -> dict[str, Any] | None:
        document: Any = None
        source = ""
        path_label: str | None = None
        if isinstance(manifest, dict) and manifest.get("otel"):
            resolved = self._allowed_artifact_path(manifest.get("otel"))
            if resolved is not None:
                candidate = _read_json(resolved)
                if isinstance(candidate, dict) and isinstance(candidate.get("resourceSpans"), list):
                    document = candidate
                    source = "file"
                    try:
                        path_label = resolved.relative_to(directory).as_posix()
                    except ValueError:
                        try:
                            path_label = resolved.relative_to(self.workspace.root.resolve()).as_posix()
                        except ValueError:
                            path_label = resolved.name
        if document is None:
            for path in sorted(directory.glob("*.json")):
                if path.name in ("manifest.json", "outcome.json", "failure-bundle.json"):
                    continue
                candidate = _read_json(path)
                if isinstance(candidate, dict) and isinstance(candidate.get("resourceSpans"), list):
                    document = candidate
                    source = "file"
                    path_label = path.name
                    break
        if document is None and trace:
            flow_id = ""
            if isinstance(outcome, dict):
                flow_id = str(outcome.get("flow_id") or "")
            if not flow_id and isinstance(manifest, dict):
                flow_id = str(manifest.get("flow_id") or "")
            try:
                events = [
                    TraceEvent(
                        kind=str(event.get("kind", "?")),
                        flow_id=str(event.get("flow_id") or flow_id),
                        pointer=str(event.get("pointer") or ""),
                        status=str(event.get("status") or "ok"),
                        action=event.get("action") if isinstance(event.get("action"), str) else None,
                        detail=event.get("detail") if isinstance(event.get("detail"), dict) else None,
                        time_unix_nano=int(event.get("time_unix_nano") or 0),
                    )
                    for event in trace
                    if isinstance(event, dict)
                ]
                if events:
                    document = build_document(events, flow_id=flow_id)
                    source = "derived"
                    path_label = None
            except (TypeError, ValueError):
                document = None
        if not isinstance(document, dict):
            return None
        spans = []
        for resource in document.get("resourceSpans", []):
            if not isinstance(resource, dict):
                continue
            for scope in resource.get("scopeSpans", []):
                if not isinstance(scope, dict):
                    continue
                for span in scope.get("spans", []):
                    if not isinstance(span, dict):
                        continue
                    code = (span.get("status") or {}).get("code", 0)
                    try:
                        duration_ns = int(span.get("endTimeUnixNano", 0)) - int(
                            span.get("startTimeUnixNano", 0)
                        )
                    except (TypeError, ValueError):
                        duration_ns = 0
                    spans.append({
                        "name": span.get("name"),
                        "status": {1: "ok", 2: "error"}.get(code, "unset"),
                        "events": [event.get("name") for event in span.get("events", []) if isinstance(event, dict)],
                        "duration_ms": round(max(0, duration_ns) / 1_000_000, 3),
                    })
        return {
            "source": source,
            "path": path_label,
            "problems": validate_otel(document),
            "span_count": len(spans),
            "event_count": sum(len(span["events"]) for span in spans),
            "spans": spans,
            "document": document,
        }
    def _summary_rows(self, schema: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        root = self._root()
        if root is None:
            return []
        rows: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for directory in root.iterdir():
            if not directory.is_dir() or not directory.resolve().is_relative_to(root):
                continue
            summary_path = directory / "summary.json"
            document = _read_json(summary_path)
            if not isinstance(document, dict) or document.get("schema") != schema:
                continue
            try:
                modified = summary_path.stat().st_mtime
            except OSError:
                modified = 0.0
            rows.append(({"directory": directory.name, "modified": modified}, document))
        rows.sort(key=lambda item: (item[0]["modified"], item[0]["directory"]), reverse=True)
        return rows
    def _matrix_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for meta, summary in self._summary_rows(MATRIX_SUMMARY_SCHEMA):
            rows.append({
                "name": meta["directory"],
                "modified": meta["modified"],
                "matrix_id": summary.get("matrix_id"),
                "exit_code": summary.get("exit_code"),
                "totals": summary.get("totals"),
                "shard": summary.get("shard"),
                "suite": summary.get("suite"),
                "flows": (summary.get("matrix") or {}).get("flows", []),
                "cell_count": len(summary.get("cells", [])),
            })
        return rows
    def _suite_result_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for meta, summary in self._summary_rows(SUITE_SUMMARY_SCHEMA):
            suite = summary.get("suite") if isinstance(summary.get("suite"), dict) else {}
            rows.append({
                "name": meta["directory"],
                "modified": meta["modified"],
                "id": suite.get("id"),
                "title": suite.get("title"),
                "tags": suite.get("tags", []),
                "exit_code": summary.get("exit_code"),
                "totals": summary.get("totals"),
                "flows": summary.get("flows", []),
                "entry_count": len(summary.get("entries", [])),
            })
        return rows
    def test_plans(self) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        for row in self._suite_result_rows():
            rows.append({
                **row,
                "kind": "suite",
                "plan_id": row.get("id"),
                "legacy_matrix": False,
                "entry_count": row.get("entry_count", 0),
                "flows": row.get("flows", []),
                "tags": row.get("tags", []),
            })
        for row in self._matrix_rows():
            rows.append({
                "name": row["name"],
                "modified": row["modified"],
                "kind": "legacy-matrix",
                "plan_id": row.get("matrix_id"),
                "title": "Legacy matrix",
                "legacy_matrix": True,
                "suite": row.get("suite"),
                "exit_code": row.get("exit_code"),
                "totals": row.get("totals"),
                "shard": row.get("shard"),
                "flows": row.get("flows", []),
                "tags": [],
                "entry_count": row.get("cell_count", 0),
            })
        rows.sort(key=lambda row: (row.get("modified", 0.0), row.get("name", "")), reverse=True)
        return {"schema": "flowwright.console.test-plans/v1", "plans": rows}
    def test_plan_detail(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        summary = _read_json(directory / "summary.json")
        if not isinstance(summary, dict) or summary.get("schema") not in (
            MATRIX_SUMMARY_SCHEMA,
            SUITE_SUMMARY_SCHEMA,
        ):
            raise ConsoleError(404, f"unknown test plan: {name}")
        legacy = summary.get("schema") == MATRIX_SUMMARY_SCHEMA
        return {
            "schema": "flowwright.console.test-plan/v1",
            "name": directory.name,
            "kind": "legacy-matrix" if legacy else "suite",
            "legacy_matrix": legacy,
            "summary": summary,
        }
    def matrices(self) -> dict[str, Any]:
        return {"schema": "flowwright.console.matrices/v1", "matrices": self._matrix_rows()}
    def suite_results(self) -> dict[str, Any]:
        return {
            "schema": "flowwright.console.suite-results/v1",
            "suites": self._suite_result_rows(),
        }
    def matrix_detail(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        summary = _read_json(directory / "summary.json")
        if not isinstance(summary, dict) or summary.get("schema") != MATRIX_SUMMARY_SCHEMA:
            raise ConsoleError(404, f"unknown matrix: {name}")
        return {
            "schema": "flowwright.console.matrix/v1",
            "name": directory.name,
            "summary": summary,
        }
    def suite_result_detail(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        summary = _read_json(directory / "summary.json")
        if not isinstance(summary, dict) or summary.get("schema") != SUITE_SUMMARY_SCHEMA:
            raise ConsoleError(404, f"unknown suite result: {name}")
        return {
            "schema": "flowwright.console.suite-result/v1",
            "name": directory.name,
            "summary": summary,
        }
    def _snapshot(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        outcome = _read_json(directory / "outcome.json")
        manifest = _read_json(directory / "manifest.json")
        outcome = outcome if isinstance(outcome, dict) else {}
        manifest = manifest if isinstance(manifest, dict) else {}
        files: dict[str, int] = {}
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or not path.resolve().is_relative_to(directory):
                continue
            try:
                files[path.relative_to(directory).as_posix()] = path.stat().st_size
            except OSError:
                continue
        try:
            modified = directory.stat().st_mtime
        except OSError:
            modified = 0.0
        return {
            "name": directory.name,
            "outcome": outcome,
            "manifest": manifest,
            "trace": _read_trace(directory / "trace.jsonl"),
            "files": files,
            "modified": modified,
        }
    def compare_runs(self, left_name: str, right_name: str) -> dict[str, Any]:
        left = self._snapshot(left_name)
        right = self._snapshot(right_name)

        def side(snapshot: dict[str, Any]) -> dict[str, Any]:
            outcome = snapshot["outcome"]
            manifest = snapshot["manifest"]
            return {
                "name": snapshot["name"],
                "flow_id": outcome.get("flow_id") or manifest.get("flow_id"),
                "provider": manifest.get("provider"),
                "modified": snapshot["modified"],
                "status": outcome.get("status"),
                "exit_code": outcome.get("exit_code"),
                "error_category": outcome.get("error_category"),
                "error": outcome.get("error"),
                "flow_hash": outcome.get("flow_hash") or manifest.get("flow_hash"),
                "registry_hash": outcome.get("registry_hash") or manifest.get("registry_hash"),
                "event_count": len(snapshot["trace"]),
                "file_count": len(snapshot["files"]),
            }

        def verdict(snapshot: dict[str, Any]) -> dict[str, Any]:
            outcome = snapshot["outcome"]
            return {
                key: outcome.get(key)
                for key in (
                    "status", "exit_code", "error_category", "error", "cleanup_error",
                    "cleanup_category", "failure_capture", "soft_failures", "close",
                )
            }

        def normalized(event: Any) -> Any:
            if not isinstance(event, dict):
                return event
            return {key: value for key, value in event.items() if key != "time_unix_nano"}

        def first_difference() -> dict[str, Any] | None:
            left_trace = left["trace"]
            right_trace = right["trace"]
            for index in range(max(len(left_trace), len(right_trace))):
                left_event = left_trace[index] if index < len(left_trace) else None
                right_event = right_trace[index] if index < len(right_trace) else None
                if normalized(left_event) != normalized(right_event):
                    return {"index": index, "left": left_event, "right": right_event}
            return None

        left_verdict = verdict(left)
        right_verdict = verdict(right)
        left_side = side(left)
        right_side = side(right)
        difference = first_difference()
        counts: dict[str, list[int]] = {}
        for snapshot, position in ((left, 0), (right, 1)):
            for event in snapshot["trace"]:
                kind = str(event.get("kind") if isinstance(event, dict) else "unparsed")
                counts.setdefault(kind, [0, 0])[position] += 1
        by_kind = [
            {"kind": kind, "left": pair[0], "right": pair[1], "delta": pair[1] - pair[0]}
            for kind, pair in sorted(counts.items())
        ]
        left_files = left["files"]
        right_files = right["files"]
        file_diff = {
            "changed": False,
            "only_left": sorted(set(left_files) - set(right_files)),
            "only_right": sorted(set(right_files) - set(left_files)),
            "changed_paths": sorted(
                path for path in set(left_files) & set(right_files)
                if left_files[path] != right_files[path]
            ),
        }
        file_diff["changed"] = bool(
            file_diff["only_left"] or file_diff["only_right"] or file_diff["changed_paths"]
        )
        return {
            "schema": "flowwright.console.compare/v1",
            "left": left_side,
            "right": right_side,
            "same_flow": left_side["flow_id"] == right_side["flow_id"],
            "same_flow_hash": left_side["flow_hash"] == right_side["flow_hash"],
            "same_registry_hash": left_side["registry_hash"] == right_side["registry_hash"],
            "verdict": {
                "left": left_verdict,
                "right": right_verdict,
                "changed": left_verdict != right_verdict,
            },
            "trace": {
                "changed": difference is not None,
                "left_events": len(left["trace"]),
                "right_events": len(right["trace"]),
                "by_kind": by_kind,
                "first_difference": difference,
            },
            "files": file_diff,
        }
    def run_file(self, name: str, relative: str) -> Response:
        directory = self._run_directory(name)
        try:
            target = (directory / unquote(relative)).resolve()
        except (OSError, ValueError) as error:
            raise ConsoleError(404, f"no such evidence file: {relative}") from error
        if not target.is_relative_to(directory) or not target.is_file():
            raise ConsoleError(404, f"no such evidence file: {relative}")
        suffix = target.suffix.lower()
        content_type = _CONTENT_TYPES.get(suffix) or mimetypes.guess_type(target.name)[0] or (
            "application/octet-stream"
        )
        body = target.read_bytes()
        if suffix == ".json":
            try:
                parsed = json.loads(body.decode("utf-8"))
                body = (
                    json.dumps(self.redactor.redact(parsed), indent=2, ensure_ascii=False) + "\n"
                ).encode("utf-8")
            except (UnicodeDecodeError, json.JSONDecodeError):
                body = self.redactor.redact_text(
                    body.decode("utf-8", errors="replace")
                ).encode("utf-8")
        elif suffix == ".jsonl":
            lines: list[str] = []
            for line in body.decode("utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                try:
                    value = self.redactor.redact(json.loads(line))
                    lines.append(json.dumps(value, ensure_ascii=False))
                except json.JSONDecodeError:
                    lines.append(self.redactor.redact_text(line))
            body = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
        elif content_type.startswith("text/"):
            body = self.redactor.redact_text(body.decode("utf-8", errors="replace")).encode("utf-8")
        return Response(200, content_type, body)
    def _run_directory(self, name: str) -> Path:
        root = self._root()
        if root is None or not name or "/" in name or name in (".", ".."):
            raise ConsoleError(404, f"unknown run: {name}")
        candidate = root / name
        if candidate.resolve().is_relative_to(root) and candidate.is_dir():
            return candidate.resolve()
        matches: list[Path] = []
        for path in root.rglob("*"):
            if path.name != name or not path.is_dir():
                continue
            resolved = path.resolve()
            if resolved.is_relative_to(root):
                matches.append(resolved)
        if matches:
            matches.sort(key=lambda path: path.stat().st_mtime, reverse=True)
            return matches[0]
        raise ConsoleError(404, f"unknown run: {name}")
