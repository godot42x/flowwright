"""HTTP route dispatch for the console GET/POST API."""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote

from .common import ASSETS, WEB_DIST, ConsoleError, Response
from .state import ConsoleState


def _serve_web(relative: str) -> Response:
    if not (WEB_DIST / "index.html").is_file():
        raise ConsoleError(503, "frontend build missing: run npm run build in web/")
    candidate = (WEB_DIST / relative.lstrip("/")).resolve()
    try:
        candidate.relative_to(WEB_DIST.resolve())
    except ValueError as error:
        raise ConsoleError(404, f"not found: /{relative.lstrip('/')}") from error
    if not candidate.is_file():
        raise ConsoleError(404, f"not found: /{relative.lstrip('/')}")
    content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
    if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
        content_type += "; charset=utf-8"
    return Response(200, content_type, candidate.read_bytes())


def respond_get(state: ConsoleState, path: str, query: str = "") -> Response:
    if path in ("/", "/index.html"):
        return _serve_web("/index.html")
    if path.startswith("/assets/"):
        return _serve_web(path)
    if path == "/favicon.ico":
        return Response(204, "image/x-icon", b"")
    if path in ("/editor", "/editor.html"):
        return Response(200, "text/html; charset=utf-8", (ASSETS / "editor.html").read_bytes())
    if path == "/editor.js":
        return Response(200, "text/javascript; charset=utf-8", (ASSETS / "editor.js").read_bytes())
    if path == "/editor.css":
        return Response(200, "text/css; charset=utf-8", (ASSETS / "editor.css").read_bytes())
    if path == "/api/editor/schema":
        return state._respond_json(state.editor_schema())
    if path == "/api/overview":
        return state._respond_json(state.overview())
    if path == "/api/flows":
        return state._respond_json({"schema": "flowwright.console.flows/v1",
                                   "flows": state.inventory["flows"]})
    if path == "/api/suites":
        return state._respond_json({"schema": "flowwright.console.suites/v1",
                                   "suites": state.inventory["suites"]})
    if path == "/api/collections":
        return state._respond_json(state.collections())
    if path.startswith("/api/flows/") and path.endswith("/document"):
        flow_id = unquote(path[len("/api/flows/"):-len("/document")])
        if not flow_id or "/" in flow_id:
            raise ConsoleError(404, f"unknown Flow: {flow_id}")
        return state._respond_json(state.flow_document(flow_id))
    if path.startswith("/api/flows/"):
        return state._respond_json(state.flow_detail(unquote(path[len("/api/flows/"):])))
    if path == "/api/instances":
        return state._respond_json(state.instances())
    if path == "/api/actions":
        return state._respond_json(state.workspace.catalog.snapshot())
    if path == "/api/executions":
        return state._respond_json(state.executions())
    if path.startswith("/api/executions/"):
        return state._respond_json(
            state.execution_detail(unquote(path[len("/api/executions/"):]))
        )
    if path == "/api/history":
        return state._respond_json(state.history())
    if path == "/api/runs":
        return state._respond_json(state.runs())
    if path == "/api/runs/compare":
        params = parse_qs(query)
        left = params.get("left", [""])[0]
        right = params.get("right", [""])[0]
        if not left or not right:
            raise ConsoleError(400, "compare needs ?left=NAME&right=NAME")
        return state._respond_json(state.compare_runs(left, right))
    if path == "/api/test-plans":
        return state._respond_json(state.test_plans())
    if path.startswith("/api/test-plans/"):
        return state._respond_json(
            state.test_plan_detail(unquote(path[len("/api/test-plans/"):]))
        )
    if path == "/api/matrices":
        return state._respond_json(state.matrices())
    if path.startswith("/api/matrices/"):
        return state._respond_json(state.matrix_detail(unquote(path[len("/api/matrices/"):])))
    if path == "/api/suite-results":
        return state._respond_json(state.suite_results())
    if path.startswith("/api/suite-results/"):
        return state._respond_json(
            state.suite_result_detail(unquote(path[len("/api/suite-results/"):]))
        )
    if path.startswith("/api/runs/"):
        rest = path[len("/api/runs/"):]
        if "/file/" in rest:
            name, relative = rest.split("/file/", 1)
            return state.run_file(unquote(name), relative)
        if rest.endswith("/otel"):
            return state._respond_json(state.run_otel(unquote(rest[:-5])))
        return state._respond_json(state.run_detail(unquote(rest)))
    raise ConsoleError(404, f"not found: {path}")


def respond_post(state: ConsoleState, path: str, body: bytes, content_type: str) -> Response:
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise ConsoleError(415, "console writes require Content-Type: application/json")
    if path.startswith("/api/flows/") and path.endswith("/document"):
        flow_id = unquote(path[len("/api/flows/"):-len("/document")])
        if not flow_id or "/" in flow_id:
            raise ConsoleError(404, f"unknown Flow: {flow_id}")
        try:
            document = json.loads(body.decode("utf-8")) if body else None
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ConsoleError(400, f"invalid JSON body: {error}") from error
        if not isinstance(document, dict):
            raise ConsoleError(400, "save body must be a JSON object")
        status, payload = state.save_flow_document(flow_id, document)
        return state._respond_json(payload, status)
    if path == "/api/history/prune":
        try:
            document = json.loads(body.decode("utf-8")) if body else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ConsoleError(400, f"invalid JSON body: {error}") from error
        if not isinstance(document, dict):
            raise ConsoleError(400, "prune body must be a JSON object")
        return state._respond_json(state.prune_history(document))
    if path == "/api/executions":
        try:
            document = json.loads(body.decode("utf-8")) if body else None
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ConsoleError(400, f"invalid JSON body: {error}") from error
        if not isinstance(document, dict):
            raise ConsoleError(400, "execution body must be a JSON object")
        return state._respond_json(
            {
                "schema": "flowwright.console.execution/v1",
                "execution": state.start_execution(document),
            },
            202,
        )
    if path in ("/api/instances/start", "/api/instances/stop", "/api/instances/sweep"):
        try:
            document = json.loads(body.decode("utf-8")) if body else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ConsoleError(400, f"invalid JSON body: {error}") from error
        if not isinstance(document, dict):
            raise ConsoleError(400, "instance action body must be a JSON object")
        if path.endswith("/start"):
            payload = state.start_instance(document)
        elif path.endswith("/stop"):
            payload = state.stop_instance(document)
        else:
            payload = state.sweep_instances(document)
        return state._respond_json(payload)
    if path.startswith("/api/executions/") and path.endswith("/cancel"):
        job_id = unquote(path[len("/api/executions/"):-len("/cancel")])
        if not job_id or "/" in job_id:
            raise ConsoleError(404, f"unknown execution: {job_id}")
        if state._executor is None:
            raise ConsoleError(409, "execution is unavailable")
        return state._respond_json({
            "schema": "flowwright.console.execution/v1",
            "execution": state._executor.cancel(job_id),
        })
    raise ConsoleError(404, f"not found: {path}")
