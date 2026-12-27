"""Instance registry and HostManager control API wrapper for the Console."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..hosting import HOSTS_SCHEMA, parse_lease_owner
from ..process_control import new_process_group_kwargs, terminate_process_tree
from ..workspace import Workspace
from .common import ConsoleError, _execution_environment, _tail


def _registry_directories(workspace: Workspace) -> list[Path]:
    directories: list[Path] = []
    explicit = os.environ.get("FLOWWRIGHT_CONSOLE_HOST_REGISTRY")
    if explicit:
        for value in explicit.split(os.pathsep):
            if value.strip():
                directories.append(Path(value).expanduser())
    root = workspace.root
    candidates = [root, *list(root.parents)[:3], Path.home()]
    for base in candidates:
        candidate = base / ".flowwright" / "hosts"
        if candidate in directories:
            continue
        if base == root or candidate.is_dir():
            directories.append(candidate)
    return directories


def _normalize_record(key: str, value: Any, directory: Path, now: float) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    lease_expires_at = value.get("lease_expires_at")
    try:
        lease_expires_at = float(lease_expires_at) if lease_expires_at is not None else None
    except (TypeError, ValueError):
        lease_expires_at = None
    lease_token = value.get("lease_token")
    lease_active = bool(lease_token) and (
        lease_expires_at is None or lease_expires_at > now
    )
    return {
        "id": value.get("id"),
        "directory": str(directory),
        "key": str(value.get("key", key)),
        "provider": value.get("provider", ""),
        "fingerprint": value.get("fingerprint"),
        "state": value.get("state"),
        "pid": value.get("pid", 0),
        "data": dict(value.get("data", {})) if isinstance(value.get("data"), dict) else {},
        "ownership": value.get("ownership", "owned"),
        "created_at": value.get("created_at"),
        "last_used_at": value.get("last_used_at"),
        "idle_ttl_s": value.get("idle_ttl_s"),
        "lease_owner": value.get("lease_owner"),
        "lease_expires_at": lease_expires_at,
        "lease_active": lease_active,
        "keep_reason": value.get("keep_reason", ""),
        "keep_permanent": bool(value.get("keep_permanent", False)),
    }


def _raw_registry(workspace: Workspace) -> dict[str, Any]:
    now = time.time()
    hosts: list[dict[str, Any]] = []
    directories: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for directory in _registry_directories(workspace):
        state_path = directory / "hosts.json"
        entry: dict[str, Any] = {"path": str(directory), "exists": state_path.is_file()}
        directories.append(entry)
        if not state_path.is_file():
            continue
        try:
            document = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            entry["error"] = str(error)
            continue
        if not isinstance(document, dict):
            entry["error"] = "host registry document must be an object"
            continue
        if document.get("schema") not in (None, HOSTS_SCHEMA):
            entry["error"] = f"unexpected host registry schema: {document.get('schema')!r}"
            continue
        records = document.get("records")
        if not isinstance(records, dict):
            entry["error"] = "host registry records must be an object"
            continue
        entry["count"] = len(records)
        for key, value in records.items():
            normalized = _normalize_record(str(key), value, directory, now)
            if normalized is None:
                continue
            marker = (normalized["directory"], normalized["key"])
            if marker in seen_keys:
                continue
            seen_keys.add(marker)
            hosts.append(normalized)
    hosts.sort(key=lambda row: (str(row.get("directory", "")), str(row.get("key", ""))))
    return {"directories": directories, "hosts": hosts, "now": now}


def _instance_from_registry(row: Mapping[str, Any], now: float) -> dict[str, Any]:
    data = dict(row.get("data") or {})
    port = data.get("port")
    endpoint = str(data.get("endpoint") or "")
    if not endpoint and isinstance(port, int) and 0 < port < 65536:
        endpoint = f"http://127.0.0.1:{port}"
    lease_owner = row.get("lease_owner")
    lease_active = bool(row.get("lease_active"))
    idle_deadline = None
    if (
        not lease_active
        and row.get("state") == "ready"
        and isinstance(row.get("last_used_at"), (int, float))
        and isinstance(row.get("idle_ttl_s"), (int, float))
    ):
        idle_deadline = round(float(row["last_used_at"]) + float(row["idle_ttl_s"]), 3)
    return {
        "id": row.get("id") or f"registry:{row['directory']}:{row['key']}",
        "key": row["key"],
        "directory": row.get("directory"),
        "provider": "",
        "driver": row.get("provider") or "",
        "kind": str(data.get("kind") or "unknown"),
        "mode": str(data.get("mode") or data.get("host") or ""),
        "slot": str(data.get("slot") or ""),
        "ownership": row.get("ownership", "owned"),
        "state": row.get("state"),
        "pid": int(row.get("pid") or 0),
        "alive": None,
        "registered": True,
        "endpoint": endpoint,
        "port": port,
        "protocol": "agent_bridge_http"
        if data.get("health_path") or data.get("invoke_path")
        else "",
        "health_path": str(data.get("health_path") or ""),
        "invoke_path": str(data.get("invoke_path") or ""),
        "created_at": row.get("created_at"),
        "last_used_at": row.get("last_used_at"),
        "idle_ttl_s": row.get("idle_ttl_s"),
        "idle_deadline": idle_deadline,
        "lease_active": lease_active,
        "lease_owner": lease_owner,
        "lease_owner_meta": parse_lease_owner(lease_owner),
        "lease_expires_at": row.get("lease_expires_at"),
        "keep_reason": row.get("keep_reason") or "",
        "keep_permanent": bool(row.get("keep_permanent")),
        "fingerprint": row.get("fingerprint"),
        "data": data,
        "source": "registry",
        "can_stop": False,
        "can_launch": False,
    }


class InstanceService:
    """Show HostManager records/discovered instances and invoke provider actions."""

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    def _run_worker(self, request: Mapping[str, Any], *, timeout: float) -> dict[str, Any] | None:
        if not self.workspace.providers:
            return None
        if self.workspace.path is None:
            return None
        argv = [sys.executable, "-m", "flowwright.console.instance_worker"]
        payload = dict(request)
        payload["workspace_path"] = str(self.workspace.path)
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=_execution_environment(),
                **new_process_group_kwargs(),
            )
        except OSError as error:
            return {"ok": False, "error": f"cannot start instance worker: {error}"}
        try:
            raw_out, raw_err = process.communicate(
                json.dumps(payload).encode("utf-8"), timeout=timeout
            )
        except subprocess.TimeoutExpired:
            terminate_process_tree(process, 2.0)
            return {"ok": False, "error": f"instance worker timed out after {timeout:.0f}s"}
        stdout = raw_out.decode("utf-8", "replace").strip()
        stderr = raw_err.decode("utf-8", "replace").strip()
        if not stdout:
            return {
                "ok": False,
                "error": _tail(stderr) or f"instance worker exited with code {process.returncode}",
            }
        try:
            document = json.loads(stdout)
        except json.JSONDecodeError:
            return {
                "ok": False,
                "error": "instance worker returned invalid JSON: "
                + _tail(stdout + (("\n" + stderr) if stderr else "")),
            }
        if not isinstance(document, dict):
            return {"ok": False, "error": "instance worker returned a non-object JSON document"}
        return document

    def _merge(
        self,
        provider_snapshot: Mapping[str, Any] | None,
        raw: Mapping[str, Any],
        *,
        provider_errors: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        snapshot = dict(provider_snapshot or {})
        kinds = [dict(item) for item in snapshot.get("kinds", []) if isinstance(item, Mapping)]
        instances: list[dict[str, Any]] = []
        seen: set[tuple[Any, Any]] = set()
        for raw_item in snapshot.get("instances", []) or []:
            if not isinstance(raw_item, Mapping):
                continue
            item = dict(raw_item)
            item.setdefault("provider", "")
            item["lease_owner_meta"] = parse_lease_owner(item.get("lease_owner"))
            item.setdefault("source", "provider")
            if not isinstance(item.get("alive"), bool):
                item["alive"] = None
            instances.append(item)
            seen.add((item.get("key"), item.get("pid")))
        for row in raw.get("hosts", []):
            fallback = _instance_from_registry(row, float(raw.get("now", time.time())))
            marker = (fallback.get("key"), fallback.get("pid"))
            if marker in seen:
                continue
            instances.append(fallback)
            seen.add(marker)
        directories: list[dict[str, Any]] = []
        merged_paths: set[str] = set()
        for item in list(snapshot.get("directories", []) or []) + list(raw.get("directories", []) or []):
            if not isinstance(item, Mapping):
                continue
            entry = dict(item)
            path_key = str(entry.get("path", ""))
            if not path_key or path_key in merged_paths:
                continue
            merged_paths.add(path_key)
            directories.append(entry)
        errors = list(provider_errors or [])
        errors.extend(
            item for item in snapshot.get("errors", []) if isinstance(item, Mapping)
        )
        management_available = bool(self.workspace.providers)
        return {
            "directories": directories,
            "kinds": kinds,
            "instances": instances,
            "management": {
                "available": management_available,
                "providers": [
                    str(entry.get("id"))
                    for entry in self.workspace.providers
                    if isinstance(entry, Mapping) and entry.get("id")
                ],
                "errors": errors,
            },
        }

    def snapshot(self) -> dict[str, Any]:
        raw = _raw_registry(self.workspace)
        provider_payload = self._run_worker({"action": "snapshot"}, timeout=45.0)
        provider_snapshot = None
        provider_errors: list[dict[str, Any]] = []
        if provider_payload is not None:
            if provider_payload.get("ok"):
                provider_snapshot = provider_payload.get("snapshot")
                provider_errors.extend(provider_payload.get("errors", []) or [])
            else:
                provider_errors.append({
                    "provider": "worker",
                    "error": str(provider_payload.get("error") or "instance worker failed"),
                })
        merged = self._merge(provider_snapshot, raw, provider_errors=provider_errors)
        return {
            "schema": "flowwright.console.instances/v1",
            "workspace": str(self.workspace.root),
            **merged,
        }

    def _action(
        self,
        action: str,
        request: Mapping[str, Any],
        *,
        timeout: float,
    ) -> dict[str, Any]:
        if not self.workspace.providers:
            raise ConsoleError(400, "workspace has no providers for instance management")
        raw = _raw_registry(self.workspace)
        worker = self._run_worker({"action": action, **dict(request)}, timeout=timeout)
        if worker is None:
            raise ConsoleError(400, "instance management unavailable for this workspace")
        if not worker.get("ok"):
            error_type = str(worker.get("error_type") or "")
            status = 409 if error_type in ("HostBusyError", "HostConflictError") else 400
            raise ConsoleError(status, str(worker.get("error") or "instance operation failed"))
        merged = self._merge(
            worker.get("snapshot"),
            raw,
            provider_errors=list(worker.get("errors") or []),
        )
        return {
            "schema": "flowwright.console.instance-action/v1",
            "action": action,
            "result": worker.get("result"),
            "snapshot": {
                "schema": "flowwright.console.instances/v1",
                "workspace": str(self.workspace.root),
                **merged,
            },
        }

    def start(self, document: Mapping[str, Any]) -> dict[str, Any]:
        unknown = set(document) - {"provider", "key", "spec"}
        if unknown:
            raise ConsoleError(400, f"unknown instance start field(s): {sorted(unknown)!r}")
        provider = document.get("provider")
        if not isinstance(provider, str) or not provider:
            raise ConsoleError(400, "instance start needs a non-empty 'provider'")
        key = document.get("key")
        if key is not None and (not isinstance(key, str) or not key):
            raise ConsoleError(400, "'key' must be a non-empty string")
        spec = document.get("spec", {})
        if spec is None:
            spec = {}
        if not isinstance(spec, Mapping):
            raise ConsoleError(400, "'spec' must be an object")
        return self._action(
            "start",
            {"provider": provider, "key": key, "spec": dict(spec)},
            timeout=240.0,
        )

    def stop(self, document: Mapping[str, Any]) -> dict[str, Any]:
        unknown = set(document) - {"provider", "key", "force"}
        if unknown:
            raise ConsoleError(400, f"unknown instance stop field(s): {sorted(unknown)!r}")
        provider = document.get("provider")
        if not isinstance(provider, str) or not provider:
            raise ConsoleError(400, "instance stop needs a non-empty 'provider'")
        key = document.get("key")
        if not isinstance(key, str) or not key:
            raise ConsoleError(400, "instance stop needs a non-empty 'key'")
        force = document.get("force", False)
        if not isinstance(force, bool):
            raise ConsoleError(400, "'force' must be a boolean")
        return self._action(
            "stop",
            {"provider": provider, "key": key, "force": force},
            timeout=90.0,
        )

    def sweep(self, document: Mapping[str, Any]) -> dict[str, Any]:
        unknown = set(document) - {"provider"}
        if unknown:
            raise ConsoleError(400, f"unknown instance sweep field(s): {sorted(unknown)!r}")
        provider = document.get("provider")
        if provider is not None and (not isinstance(provider, str) or not provider):
            raise ConsoleError(400, "'provider' must be a non-empty string")
        request: dict[str, Any] = {}
        if provider:
            request["provider"] = provider
        return self._action("sweep", request, timeout=90.0)
