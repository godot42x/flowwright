"""Subprocess worker for HostManager instance discovery and management.

The Console HTTP process does not import project provider modules. This short-lived
worker loads the workspace providers (the same ones used by Flow runs), calls the
optional ``instances_*`` hooks, and returns one JSON document over stdout.
"""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..errors import FlowwrightError
from ..hosting import HostBusyError, HostConflictError, HostError
from ..workspace import load_workspace, load_provider


def _load_providers(workspace: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    providers: dict[str, Any] = {}
    errors: list[dict[str, Any]] = []
    for entry in workspace.providers:
        if not isinstance(entry, Mapping):
            continue
        provider_id = str(entry.get("id") or "")
        if not provider_id:
            continue
        module = entry.get("module")
        if not isinstance(module, str) or not module:
            continue
        try:
            providers[provider_id] = load_provider(dict(entry), workspace.root)
        except Exception as error:
            errors.append({
                "provider": provider_id,
                "error": f"{type(error).__name__}: {error}",
            })
    return providers, errors


def _snapshot(providers: Mapping[str, Any], errors: list[dict[str, Any]]) -> dict[str, Any]:
    kinds: list[dict[str, Any]] = []
    instances: list[dict[str, Any]] = []
    directories: list[dict[str, Any]] = []
    for provider_id, provider in providers.items():
        snapshot = getattr(provider, "instances_snapshot", None)
        if not callable(snapshot):
            continue
        try:
            data = snapshot()
        except Exception as error:
            errors.append({
                "provider": provider_id,
                "error": f"{type(error).__name__}: {error}",
            })
            continue
        if not isinstance(data, Mapping):
            continue
        for raw in data.get("kinds", []) or []:
            if isinstance(raw, Mapping):
                item = dict(raw)
                item.setdefault("provider", provider_id)
                kinds.append(item)
        for raw in data.get("instances", []) or []:
            if isinstance(raw, Mapping):
                item = dict(raw)
                item.setdefault("provider", provider_id)
                instances.append(item)
        for raw in data.get("directories", []) or []:
            if isinstance(raw, Mapping):
                directories.append(dict(raw))
    return {
        "kinds": kinds,
        "instances": instances,
        "directories": directories,
    }


def _run_action(
    providers: Mapping[str, Any],
    request: Mapping[str, Any],
) -> dict[str, Any]:
    action = str(request.get("action") or "snapshot")
    if action == "snapshot":
        return {"result": None}
    provider_id = str(request.get("provider") or "")
    if action == "sweep" and not provider_id:
        results: dict[str, Any] = {}
        for key, provider in providers.items():
            method = getattr(provider, "instances_sweep", None)
            if callable(method):
                results[key] = method()
        return {"result": {"providers": results}}
    provider = providers.get(provider_id)
    if provider is None:
        raise HostError(f"unknown workspace provider: {provider_id!r}")
    if action == "start":
        method = getattr(provider, "instances_start", None)
        if not callable(method):
            raise HostError(f"provider {provider_id!r} does not expose instance launch")
        spec = request.get("spec")
        if spec is not None and not isinstance(spec, Mapping):
            raise ValueError("'spec' must be an object")
        return {
            "result": method(
                key=request.get("key") if isinstance(request.get("key"), str) else None,
                spec=dict(spec or {}),
            )
        }
    if action == "stop":
        method = getattr(provider, "instances_stop", None)
        if not callable(method):
            raise HostError(f"provider {provider_id!r} does not expose instance stop")
        key = request.get("key")
        if not isinstance(key, str) or not key:
            raise ValueError("stop needs a non-empty 'key'")
        return {"result": method(key, force=bool(request.get("force", False)))}
    if action == "sweep":
        method = getattr(provider, "instances_sweep", None)
        if not callable(method):
            raise HostError(f"provider {provider_id!r} does not expose instance sweep")
        return {"result": method()}
    raise ValueError(f"unknown instance action: {action!r}")


def run_worker(request: Mapping[str, Any]) -> dict[str, Any]:
    workspace = load_workspace(Path(str(request["workspace_path"])))
    providers, errors = _load_providers(workspace)
    try:
        outcome = _run_action(providers, request)
    except HostBusyError as error:
        return {"ok": False, "error": str(error), "error_type": "HostBusyError"}
    except HostConflictError as error:
        return {"ok": False, "error": str(error), "error_type": "HostConflictError"}
    except (HostError, FlowwrightError, ValueError) as error:
        return {
            "ok": False,
            "error": str(error),
            "error_type": type(error).__name__,
        }
    except Exception as error:
        return {
            "ok": False,
            "error": f"{type(error).__name__}: {error}",
            "error_type": type(error).__name__,
        }
    snapshot = _snapshot(providers, errors)
    payload: dict[str, Any] = {"ok": True, "snapshot": snapshot}
    if outcome.get("result") is not None:
        payload["result"] = outcome["result"]
    if errors:
        payload["errors"] = errors
    return payload


def main() -> int:
    real_stdout = sys.stdout
    try:
        request = json.loads(sys.stdin.read())
        if not isinstance(request, dict):
            raise ValueError("instance worker request must be an object")
        with contextlib.redirect_stdout(sys.stderr):
            payload = run_worker(request)
    except Exception as error:
        payload = {
            "ok": False,
            "error": f"{type(error).__name__}: {error}",
            "error_type": type(error).__name__,
        }
    real_stdout.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
    real_stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
