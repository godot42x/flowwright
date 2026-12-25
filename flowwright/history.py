"""Artifact history scanning and pruning.

The console and ``flowwright prune`` operate on the top-level result directories
under a workspace ``artifact_root``: run evidence directories (``outcome.json`` or
``manifest.json``), suite summaries (``flowwright.suite-summary/v1``) and legacy
matrix summaries (``flowwright.matrix-summary/v1``). Everything else is left alone,
and deletion only ever removes a direct, non-symlink child of the resolved root.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Iterable, Mapping

HISTORY_SCHEMA = "flowwright.history/v1"
PRUNE_SCHEMA = "flowwright.prune/v1"
KINDS = ("run", "suite", "matrix")
_SUMMARY_KINDS = {
    "flowwright.suite-summary/v1": "suite",
    "flowwright.matrix-summary/v1": "matrix",
}


def _read_json_object(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def classify_directory(directory: Path) -> tuple[str, dict[str, Any]] | None:
    """Return ``(kind, metadata)`` for a recognized result directory, else None."""
    if not directory.is_dir() or directory.is_symlink():
        return None
    outcome_path = directory / "outcome.json"
    manifest_path = directory / "manifest.json"
    if outcome_path.is_file() or manifest_path.is_file():
        outcome = _read_json_object(outcome_path) or {}
        manifest = _read_json_object(manifest_path) or {}
        return "run", {
            "flow_id": outcome.get("flow_id") or manifest.get("flow_id"),
            "status": outcome.get("status") or manifest.get("status"),
        }
    summary_path = directory / "summary.json"
    if summary_path.is_file():
        summary = _read_json_object(summary_path)
        if summary is not None:
            kind = _SUMMARY_KINDS.get(str(summary.get("schema") or ""))
            if kind is not None:
                return kind, {
                    "flow_id": summary.get("id") or summary.get("suite_id")
                    or summary.get("matrix_id"),
                    "status": summary.get("status"),
                }
    return None


def directory_usage(directory: Path) -> tuple[int, int, float]:
    """Return ``(bytes, files, latest_mtime)`` without following symlinks."""
    total = 0
    files = 0
    latest = 0.0
    try:
        latest = directory.stat().st_mtime
    except OSError:
        pass
    stack = [directory]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                            continue
                        if entry.is_file(follow_symlinks=False):
                            stat = entry.stat(follow_symlinks=False)
                            files += 1
                            total += stat.st_size
                            if stat.st_mtime > latest:
                                latest = stat.st_mtime
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files, latest


def _entry_row(directory: Path, kind: str, metadata: Mapping[str, Any], now: float) -> dict[str, Any]:
    size, files, modified = directory_usage(directory)
    return {
        "name": directory.name,
        "kind": kind,
        "path": str(directory),
        "modified": modified,
        "age_days": round(max(0.0, now - modified) / 86400.0, 3),
        "bytes": size,
        "files": files,
        "flow_id": metadata.get("flow_id"),
        "status": metadata.get("status"),
    }


def _resolved_root(root: str | Path) -> Path:
    path = Path(root).expanduser()
    if not path.is_dir():
        raise ValueError(f"artifacts directory does not exist: {path}")
    return path.resolve()


def scan_history(root: str | Path, *, now: float | None = None) -> list[dict[str, Any]]:
    """List recognized result directories directly under *root*, newest first."""
    resolved = _resolved_root(root)
    current = time.time() if now is None else float(now)
    rows: list[dict[str, Any]] = []
    for child in resolved.iterdir():
        if child.is_symlink() or not child.is_dir():
            continue
        try:
            if child.resolve().parent != resolved:
                continue
        except OSError:
            continue
        classified = classify_directory(child)
        if classified is None:
            continue
        kind, metadata = classified
        rows.append(_entry_row(child, kind, metadata, current))
    rows.sort(key=lambda row: (-row["modified"], row["name"]))
    return rows


def history_report(root: str | Path, *, now: float | None = None) -> dict[str, Any]:
    resolved = _resolved_root(root)
    current = time.time() if now is None else float(now)
    rows = scan_history(resolved, now=current)
    by_kind: dict[str, dict[str, Any]] = {}
    for row in rows:
        bucket = by_kind.setdefault(row["kind"], {"count": 0, "bytes": 0})
        bucket["count"] += 1
        bucket["bytes"] += row["bytes"]
    return {
        "schema": HISTORY_SCHEMA,
        "root": str(resolved),
        "total": len(rows),
        "total_bytes": sum(row["bytes"] for row in rows),
        "by_kind": by_kind,
        "entries": rows,
    }


def _positive_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{label} must be a positive number")
    return float(value)


def _normalize_kinds(kinds: Iterable[str] | None) -> list[str]:
    if kinds is None:
        return list(KINDS)
    normalized: list[str] = []
    for kind in kinds:
        if kind not in KINDS:
            raise ValueError(f"unknown history kind {kind!r}; expected one of {KINDS}")
        if kind not in normalized:
            normalized.append(kind)
    if not normalized:
        raise ValueError("at least one history kind is required")
    return normalized


def prune_history(
    root: str | Path,
    *,
    older_than_days: float | None = None,
    keep: int | None = None,
    kinds: Iterable[str] | None = None,
    dry_run: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Delete or preview deletion of old/surplus result directories under *root*.

    ``older_than_days`` selects entries whose latest mtime is at least that many days
    old. ``keep`` keeps the newest N entries *per kind*. When both are given an entry
    is selected only when it is outside the newest ``keep`` and older than the age
    threshold. At least one of the two selectors is required.
    """
    if older_than_days is None and keep is None:
        raise ValueError("prune needs older_than_days or keep")
    age_days = None if older_than_days is None else _positive_number(older_than_days, "older_than_days")
    if keep is not None:
        if isinstance(keep, bool) or not isinstance(keep, int) or keep < 0:
            raise ValueError("keep must be a non-negative integer")
    selected_kinds = _normalize_kinds(kinds)
    resolved = _resolved_root(root)
    current = time.time() if now is None else float(now)
    entries = scan_history(resolved, now=current)
    cutoff = None if age_days is None else current - age_days * 86400.0

    ranks: dict[str, int] = {}
    candidates: list[dict[str, Any]] = []
    for entry in entries:
        if entry["kind"] not in selected_kinds:
            continue
        rank = ranks.get(entry["kind"], 0)
        ranks[entry["kind"]] = rank + 1
        within_keep = keep is not None and rank < keep
        old_enough = cutoff is None or entry["modified"] <= cutoff
        if within_keep or not old_enough:
            continue
        candidates.append(entry)

    deleted: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for entry in candidates:
        path = Path(entry["path"])
        if dry_run:
            continue
        safe = (
            path.parent == resolved
            and path.is_dir()
            and not path.is_symlink()
            and path.resolve().parent == resolved
        )
        if not safe:
            failures.append({"name": entry["name"], "error": "directory is outside the artifact root"})
            continue
        try:
            shutil.rmtree(path)
        except OSError as error:
            failures.append({"name": entry["name"], "error": str(error)})
            continue
        deleted.append(entry)

    freed = sum(entry["bytes"] for entry in deleted)
    return {
        "schema": PRUNE_SCHEMA,
        "root": str(resolved),
        "dry_run": bool(dry_run),
        "older_than_days": age_days,
        "keep": keep,
        "kinds": selected_kinds,
        "scanned": len(entries),
        "candidate_count": len(candidates),
        "candidate_bytes": sum(entry["bytes"] for entry in candidates),
        "candidates": candidates,
        "deleted": deleted,
        "deleted_count": len(deleted),
        "bytes_freed": freed,
        "kept": len(entries) - len(deleted),
        "failures": failures,
    }
