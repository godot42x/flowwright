"""Canonical hashes and the Step 4 evidence writer.

The hash is over the normalized Flow AST, the referenced Flows and the Action registry
version. Formatting/key-order changes must not move it; changing a referenced Flow must.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import mimetypes
import re
import shutil
import time
from pathlib import Path
from typing import Any, Mapping

from .artifacts import EvidencePolicy
from .catalog import flow_calls
from .contexts import close_payload, context_outcomes_payload
from .fmt import canonical_object
from .redaction import Redactor
from .runner import RunResult
from .workspace import ActionCatalog


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def registry_hash(catalog: ActionCatalog) -> str:
    return _sha256(catalog.snapshot())


def flow_hash(
    document: Mapping[str, Any],
    flows: Mapping[str, Mapping[str, Any]] | None = None,
    registry_version: str = "",
) -> str:
    flows = flows or {}
    seen: set[str] = set()
    referenced: list[dict[str, Any]] = []

    def walk(current: Mapping[str, Any]) -> None:
        for target in sorted(flow_calls(current)):
            if target in seen:
                continue
            seen.add(target)
            referenced.append({
                "id": target,
                "flow": canonical_object(flows[target]) if target in flows else None,
            })
            if target in flows:
                walk(flows[target])

    walk(document)
    return _sha256({
        "flow": canonical_object(document),
        "referenced": referenced,
        "registry_version": registry_version,
    })


@dataclasses.dataclass(frozen=True)
class EvidencePaths:
    directory: Path
    manifest: Path
    trace: Path
    outcome: Path
    failure_bundle: Path | None = None


def _run_directory_pattern(safe: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(safe)}-(\d{{8}}T\d{{6}}Z)(?:-(\d+))?$")


def _prune_run_directories(root: Path, safe: str, keep: int, current: Path) -> None:
    if not root.is_dir():
        return
    pattern = _run_directory_pattern(safe)
    others: list[tuple[str, int, Path]] = []
    for path in root.iterdir():
        if not path.is_dir() or path == current:
            continue
        match = pattern.match(path.name)
        if match is None:
            continue
        suffix = int(match.group(2) or 0)
        others.append((match.group(1), suffix, path))
    others.sort(key=lambda item: (item[0], item[1]))
    excess = len(others) + 1 - keep
    for _stamp, _suffix, path in others[: max(0, excess)]:
        shutil.rmtree(path, ignore_errors=True)


def run_directory(root: Path, flow_id: str, *, keep: int | None = None) -> Path:
    if keep is not None and keep < 1:
        raise ValueError("keep must be a positive integer")
    root = Path(root)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", flow_id) or "flow"
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    directory = root / f"{safe}-{stamp}"
    suffix = 1
    while directory.exists():
        directory = root / f"{safe}-{stamp}-{suffix}"
        suffix += 1
    if keep is not None:
        _prune_run_directories(root, safe, keep, directory)
    return directory


def _files_listing(directory: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or not path.resolve().is_relative_to(directory.resolve()):
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        rows.append({"path": path.relative_to(directory).as_posix(), "size": size})
    return rows


def _artifact_index(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    positions: dict[tuple[Any, Any], int] = {}
    for event in events:
        if event.get("kind") != "artifact":
            continue
        detail = event.get("detail")
        if not isinstance(detail, Mapping):
            continue
        if not isinstance(detail.get("name"), str) or not isinstance(detail.get("path"), str):
            continue
        entry = dict(detail)
        identity = (entry.get("context"), entry.get("path"))
        if identity in positions:
            entries[positions[identity]] = entry
        else:
            positions[identity] = len(entries)
            entries.append(entry)
    return entries


def _declared_failure_artifacts(
    result: RunResult, directory: Path
) -> list[dict[str, Any]]:
    root = directory.resolve()
    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def collect(
        capture: Any, context_name: str, relative_root: str | None
    ) -> None:
        if not isinstance(capture, Mapping):
            return
        declared = capture.get("artifacts")
        if not isinstance(declared, list):
            return
        for raw in declared:
            if not isinstance(raw, Mapping):
                continue
            raw_path = raw.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            cleaned = raw_path.strip().replace("\\", "/")
            relative = (
                f"{relative_root.rstrip('/')}/{cleaned.lstrip('/')}"
                if relative_root
                else cleaned.lstrip("/")
            )
            candidate = (directory / relative).resolve()
            try:
                relative_resolved = candidate.relative_to(root).as_posix()
            except ValueError:
                continue
            if not candidate.is_file():
                continue
            entry_context = str(raw.get("context") or context_name or "default")
            identity = (entry_context, relative_resolved)
            if identity in seen:
                continue
            seen.add(identity)
            digest = hashlib.sha256()
            with candidate.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            media_type = raw.get("media_type")
            if not isinstance(media_type, str) or not media_type:
                media_type = (
                    mimetypes.guess_type(candidate.name)[0]
                    or "application/octet-stream"
                )
            entry: dict[str, Any] = {
                "name": str(raw.get("name") or candidate.name),
                "path": relative_resolved,
                "media_type": media_type,
                "role": str(raw.get("role") or "failure"),
                "label": str(raw.get("label") or ""),
                "context": entry_context,
                "pointer": str(raw.get("pointer") or ""),
                "size": candidate.stat().st_size,
                "sha256": digest.hexdigest(),
            }
            entries.append(entry)

    if result.contexts:
        for outcome in result.contexts:
            collect(
                getattr(outcome, "failure_capture", None),
                str(getattr(outcome, "name", "default") or "default"),
                getattr(outcome, "artifacts", None),
            )
    elif result.failure_capture is not None:
        collect(result.failure_capture, "default", None)
    return entries


def _spill_trace_values(
    events: list[dict[str, Any]], directory: Path, max_bytes: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    spill_dir = directory / "trace-values"
    index: dict[str, dict[str, Any]] = {}

    def reference(value: Any) -> Any:
        text = (
            json.dumps(
                value,
                ensure_ascii=False,
                separators=(",", ":"),
                default=str,
            )
            + "\n"
        )
        raw = text.encode("utf-8")
        if len(raw) <= max_bytes:
            return value
        digest = hashlib.sha256(raw).hexdigest()
        relative = f"trace-values/{digest}.json"
        target = directory / relative
        if not target.exists():
            spill_dir.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        entry = index.setdefault(
            digest,
            {
                "path": relative,
                "size": len(raw),
                "sha256": digest,
                "references": 0,
            },
        )
        entry["references"] += 1
        return {"$artifact": relative, "size": len(raw), "sha256": digest}

    output: list[dict[str, Any]] = []
    for event in events:
        detail = event.get("detail")
        if isinstance(detail, Mapping) and detail:
            updated = dict(event)
            updated["detail"] = {
                key: reference(value) for key, value in detail.items()
            }
            output.append(updated)
        else:
            output.append(event)
    return output, [index[key] for key in sorted(index)]


def _write_trace_events(
    events: list[dict[str, Any]], *, flow_id: str, max_events: int | None
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    if max_events is None or len(events) <= max_events:
        return events, None
    total = len(events)
    if max_events == 1:
        kept: list[dict[str, Any]] = []
        marker = {
            "kind": "trace.truncated",
            "flow_id": flow_id,
            "pointer": "",
            "status": "ok",
            "action": None,
            "detail": {"omitted": total, "total": total, "max_events": max_events},
            "time_unix_nano": 0,
        }
        return [marker], {"omitted": total, "total": total, "written": 1}
    if max_events == 2:
        kept = [events[0], events[-1]]
    else:
        head = (max_events - 1) // 2
        tail = max_events - 1 - head
        omitted = total - head - tail
        marker = {
            "kind": "trace.truncated",
            "flow_id": flow_id,
            "pointer": "",
            "status": "ok",
            "action": None,
            "detail": {"omitted": omitted, "total": total, "max_events": max_events},
            "time_unix_nano": 0,
        }
        kept = events[:head] + [marker] + (events[-tail:] if tail else [])
    return kept, {
        "omitted": total - len(kept),
        "total": total,
        "written": len(kept),
    }


def write_evidence(
    result: RunResult,
    flow: Mapping[str, Any],
    flows: Mapping[str, Mapping[str, Any]],
    catalog: ActionCatalog,
    directory: Path,
    provider: str,
    extra: Mapping[str, Any] | None = None,
    *,
    redactor: Redactor | None = None,
    policy: EvidencePolicy | None = None,
) -> EvidencePaths:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    redactor = redactor or Redactor()
    policy = policy or EvidencePolicy()
    fhash = flow_hash(flow, flows, catalog.registry_version)
    rhash = registry_hash(catalog)
    events = [redactor.redact(event.as_dict()) for event in result.trace]
    artifact_index = _artifact_index(events)
    for entry in _declared_failure_artifacts(result, directory):
        identity = (entry.get("context"), entry.get("path"))
        if all((row.get("context"), row.get("path")) != identity for row in artifact_index):
            artifact_index.append(entry)
    trace_values: list[dict[str, Any]] = []
    if policy.max_value_bytes is not None:
        events, trace_values = _spill_trace_values(
            events, directory, policy.max_value_bytes
        )
    events, trace_truncated = _write_trace_events(
        events, flow_id=result.flow_id, max_events=policy.max_trace_events
    )
    failed = result.status != "passed"
    artifacts = {"trace": "trace.jsonl", "outcome": "outcome.json"}
    if failed:
        artifacts["failure_bundle"] = "failure-bundle.json"
    contexts = context_outcomes_payload(result.contexts)
    manifest = {
        "schema": "flowwright.manifest/v1",
        "flow_id": result.flow_id,
        "provider": provider,
        "contexts": contexts,
        "flow_hash": fhash,
        "registry_hash": rhash,
        "status": result.status,
        "exit_code": result.exit_code,
        "artifacts": artifacts,
        "artifact_index": artifact_index,
        "trace_values": trace_values,
    }
    if trace_truncated is not None:
        manifest["trace_truncated"] = trace_truncated
    if extra:
        manifest.update(extra)
    outcome = {
        "schema": "flowwright.outcome/v1",
        "flow_id": result.flow_id,
        "status": result.status,
        "exit_code": result.exit_code,
        "error": result.error,
        "error_category": result.error_category,
        "cleanup_error": result.cleanup_error,
        "cleanup_category": result.cleanup_category,
        "failure_capture": result.failure_capture,
        "contexts": contexts,
        "soft_failures": list(result.soft_failures),
        "flow_hash": fhash,
        "registry_hash": rhash,
        "close": close_payload(result.close),
    }
    if result.continued_failures:
        outcome["continued_failures"] = [
            dict(item) for item in result.continued_failures
        ]
    manifest_path = directory / "manifest.json"
    trace_path = directory / "trace.jsonl"
    outcome_path = directory / "outcome.json"
    bundle_path = directory / "failure-bundle.json" if failed else None
    manifest_path.write_text(
        json.dumps(redactor.redact(manifest), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    outcome_path.write_text(
        json.dumps(redactor.redact(outcome), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    with trace_path.open("w", encoding="utf-8") as stream:
        for event in events:
            stream.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
    if bundle_path is not None:
        bundle = {
            "schema": "flowwright.failure-bundle/v1",
            "flow_id": result.flow_id,
            "status": result.status,
            "exit_code": result.exit_code,
            "error": result.error,
            "error_category": result.error_category,
            "cleanup_error": result.cleanup_error,
            "cleanup_category": result.cleanup_category,
            "failure_capture": result.failure_capture,
            "contexts": contexts,
            "soft_failures": list(result.soft_failures),
            "trace_truncated": trace_truncated,
            "artifact_index": artifact_index,
            "trace_values": trace_values,
            "files": _files_listing(directory),
        }
        if result.continued_failures:
            bundle["continued_failures"] = [
                dict(item) for item in result.continued_failures
            ]
        bundle_path.write_text(
            json.dumps(redactor.redact(bundle), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return EvidencePaths(
        directory, manifest_path, trace_path, outcome_path, bundle_path
    )
