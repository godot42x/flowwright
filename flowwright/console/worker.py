"""Managed execution worker for one console Flow run.

The console server starts this module as a child process. The worker imports the
Flowwright runtime directly, runs one Flow with provider sessions and host leases
inside this process, and streams structured trace/result messages over stdout.
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from typing import Any

from .._execution import load_flow_runtime
from ..catalog import flow_documents, load_flow
from ..evidence import run_directory, write_evidence
from ..runner import FlowRunner
from ..workspace import load_workspace


def _emit(message: dict[str, Any], lock: threading.Lock) -> None:
    line = json.dumps(message, ensure_ascii=False, default=str) + "\n"
    with lock:
        sys.stdout.write(line)
        sys.stdout.flush()


def run_worker(request: dict[str, Any]) -> int:
    lock = threading.Lock()
    try:
        workspace_path = Path(str(request["workspace_path"]))
        workspace = load_workspace(workspace_path)
        flow_id = str(request["flow_id"])
        document, workspace = load_flow(flow_id, workspace)
        flows = flow_documents(workspace)
        (
            provider_name,
            providers,
            actions,
            catalog,
            declared_capabilities,
        ) = load_flow_runtime(workspace, document)
        redactor = workspace.redactor
        policy = workspace.evidence_policy
        artifact_root = workspace.artifact_root
        if artifact_root is None:
            raise ValueError("workspace has no artifact_root")
        directory = run_directory(
            Path(str(request.get("artifact_root") or artifact_root)),
            flow_id,
            keep=policy.keep_runs,
        )
        directory.mkdir(parents=True, exist_ok=True)
        approvals = [str(item) for item in request.get("approvals", [])]
        execution_context: dict[str, Any] = {"origin": "console"}
        if request.get("execution_id"):
            execution_context["job_id"] = str(request["execution_id"])
        if request.get("flow_index") is not None and request.get("flow_total") is not None:
            execution_context["flow_index"] = int(request["flow_index"])
            execution_context["flow_total"] = int(request["flow_total"])
        runner = FlowRunner(
            actions,
            providers,
            flows,
            artifacts=directory,
            approvals=approvals,
            redactor=redactor,
            max_log_bytes=policy.max_log_bytes,
            max_value_bytes=policy.max_value_bytes,
            declared_capabilities=declared_capabilities,
            execution_context=execution_context,
        )

        def on_trace(event: Any) -> None:
            _emit(
                {"type": "trace", "event": redactor.redact(event.as_dict())},
                lock,
            )

        runner.on_trace = on_trace
        result = runner.run(document, inputs={})
        paths = write_evidence(
            result,
            document,
            flows,
            catalog,
            directory,
            provider_name,
            redactor=redactor,
            policy=policy,
        )
        payload: dict[str, Any] = {
            "schema": "flowwright.run/v1",
            "flow_id": result.flow_id,
            "status": result.status,
            "exit_code": result.exit_code,
            "error": result.error,
            "artifacts": str(paths.directory),
        }
        _emit({"type": "result", "payload": payload}, lock)
        return int(result.exit_code)
    except Exception as error:  # worker reports failures to the console server
        _emit(
            {
                "type": "result",
                "payload": {
                    "status": "error",
                    "exit_code": 1,
                    "error": f"{type(error).__name__}: {error}",
                    "error_category": "infrastructure",
                },
            },
            lock,
        )
        return 1


def main() -> int:
    try:
        request = json.loads(sys.stdin.read())
    except (OSError, json.JSONDecodeError) as error:
        print(f"flowwright console worker: invalid request: {error}", file=sys.stderr)
        return 2
    if not isinstance(request, dict):
        print("flowwright console worker: request must be an object", file=sys.stderr)
        return 2
    return run_worker(request)


if __name__ == "__main__":
    raise SystemExit(main())
