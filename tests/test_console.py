from __future__ import annotations

import json
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from flowwright.console import _ProgressTracker, _present_progress, create_server
from flowwright.otel import build_document
from flowwright.trace import TraceEvent
from flowwright.workspace import load_workspace

PNG = b"\x89PNG\r\n\x1a\nnot-a-real-png"


def write_json(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


@contextmanager
def running(workspace_path: Path):
    server = create_server(workspace_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def get_json(url: str):
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def post_json(url: str, body, content_type: str = "application/json"):
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": content_type} if content_type is not None else {}
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))



def react_assets(base: str) -> tuple[str, str, str]:
    with urllib.request.urlopen(base + "/", timeout=5) as response:
        index = response.read().decode("utf-8")
    script = re.search(r'src="(/assets/[^"]+\.js)"', index)
    style = re.search(r'href="(/assets/[^"]+\.css)"', index)
    if not script or not style:
        raise AssertionError(f"built React index has no asset links: {index!r}")
    return index, script.group(1), style.group(1)

def wait_for_execution(base: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        document = get_json(base + "/api/executions")
        if document["active"] is None:
            if not document["recent"]:
                raise AssertionError("execution finished without a recent record")
            return document["recent"][0]
        time.sleep(0.1)
    raise AssertionError("execution did not finish in time")


class ConsoleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        write_json(self.root / "actions.json", {
            "schema": "flowwright.actions/v1",
            "registry_version": "console-1",
            "actions": [{
                "name": "test.read",
                "description": "Read a fixture value by path.",
                "args": {"type": "object", "properties": {"path": {"type": "string"}},
                         "required": ["path"]},
                "result": {"type": "object"},
                "effects": ["read"],
                "danger": "none",
                "providers": ["fake"],
            }],
        })
        write_json(self.root / "flows" / "root.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "console.root",
            "title": "Console root",
            "description": "Exercises the local console.",
            "suite": "engine",
            "tags": ["smoke", "ui"],
            "run": {
                "provider": "fake",
                "covers": ["test.read"],
                "requirements": ["fake"],
            },
            "steps": [
                {
                    "description": "Read a marker through the console fixture",
                    "call": "test.read",
                    "args": {"path": "a"},
                },
                {"call_flow": "console.child"},
            ],
        })
        write_json(self.root / "flows" / "child.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "console.child",
            "steps": [{"call": "test.read", "args": {"path": "b"}}],
        })
        evidence = self.root / "evidence"
        write_json(evidence / "run-1" / "manifest.json", {
            "schema": "flowwright.manifest/v1",
            "flow_id": "console.root",
            "provider": "fake",
            "flow_hash": "a" * 64,
            "registry_hash": "b" * 64,
            "status": "passed",
            "exit_code": 0,
            "artifact_index": [{
                "name": "viewport",
                "path": "shots/viewport.png",
                "media_type": "image/png",
                "role": "screenshot",
                "label": "Viewport after step",
                "context": "default",
                "pointer": "/steps/0/screenshot",
                "step_id": "read",
                "size": len(PNG),
            }],
        })
        write_json(evidence / "run-1" / "outcome.json", {
            "schema": "flowwright.outcome/v1",
            "flow_id": "console.root",
            "status": "passed",
            "exit_code": 0,
            "error": None,
            "error_category": None,
            "flow_hash": "a" * 64,
            "registry_hash": "b" * 64,
            "close": {"clean": True, "reason": "the engine exited 0 on its own", "notes": ""},
        })
        (evidence / "run-1" / "trace.jsonl").write_text(
            json.dumps({"kind": "flow.start", "flow_id": "console.root", "status": "ok"}) + "\n",
            encoding="utf-8",
        )
        (evidence / "run-1" / "shots").mkdir(parents=True)
        (evidence / "run-1" / "shots" / "viewport.png").write_bytes(PNG)
        write_json(evidence / "matrix-1" / "summary.json", {
            "schema": "flowwright.matrix-summary/v1",
            "matrix_id": "c" * 64,
            "cells": [],
        })
        write_json(self.root / "workspace.json", {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "actions": [{"manifest": "actions.json"}],
            "suites": ["suites/*.suite.json"],
            "artifact_root": "evidence",
        })
        write_json(self.root / "suites" / "console.suite.json", {
            "schema": "flowwright.suite/v1",
            "id": "console.smoke",
            "tags": ["smoke"],
            "flows": ["console.root"],
        })
        write_json(self.root / "suites" / "matrix-one.matrix.json", {
            "schema": "flowwright.matrix/v1",
            "flows": ["console.root"],
            "axes": [{"name": "mode", "values": ["a", "b"]}],
        })
        self.workspace = load_workspace(self.root / "workspace.json")

    def test_index_and_assets_are_served(self):
        with running(self.root / "workspace.json") as base:
            index, script_path, style_path = react_assets(base)
            self.assertIn("Flowwright", index)
            self.assertIn('id="root"', index)
            with urllib.request.urlopen(base + style_path, timeout=5) as response:
                self.assertIn("text/css", response.headers["Content-Type"])
            with urllib.request.urlopen(base + script_path, timeout=5) as response:
                self.assertIn("javascript", response.headers["Content-Type"])
            for removed in ("/next/", "/app.js", "/app.css"):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(base + removed, timeout=5)
                self.assertEqual(caught.exception.code, 404, removed)

    def test_theme_and_language_controls_are_wired(self):
        with running(self.root / "workspace.json") as base:
            def read(path: str) -> str:
                with urllib.request.urlopen(base + path, timeout=5) as response:
                    return response.read().decode("utf-8")

            index, script_path, style_path = react_assets(base)
            self.assertIn("dataset.theme", index)
            style = read(style_path)
            self.assertIn(':root[data-theme=light]', style)
            script = read(script_path)
            self.assertIn("flowwright.console.theme", script)
            self.assertIn("flowwright.console.lang", script)
            self.assertIn("theme-toggle", script)
            self.assertIn("lang-toggle", script)

    def test_overview_flows_and_actions(self):
        with running(self.root / "workspace.json") as base:
            overview = get_json(base + "/api/overview")
            self.assertEqual(overview["schema"], "flowwright.console.overview/v1")
            self.assertEqual(overview["flows"]["total"], 2)
            self.assertEqual(overview["flows"]["runnable"], 1)
            self.assertEqual(overview["actions"]["total"], 1)
            self.assertEqual(overview["suites"]["total"], 1)
            self.assertEqual(overview["suites"]["ids"], ["console.smoke"])
            self.assertEqual(overview["suites"]["items"][0]["flows"], ["console.root"])
            self.assertEqual(overview["runs"]["total"], 1)

            flows = get_json(base + "/api/flows")["flows"]
            by_id = {flow["id"]: flow for flow in flows}
            self.assertEqual(by_id["console.root"]["title"], "Console root")
            self.assertEqual(by_id["console.root"]["calls"], ["console.child"])
            self.assertEqual(by_id["console.root"]["suite"], "engine")
            self.assertEqual(by_id["console.root"]["tags"], ["smoke", "ui"])
            self.assertEqual(by_id["console.root"]["requirements"], ["fake"])

            suites = get_json(base + "/api/suites")
            self.assertEqual(suites["schema"], "flowwright.console.suites/v1")
            self.assertEqual(suites["suites"][0]["id"], "console.smoke")

            collections = get_json(base + "/api/collections")
            self.assertEqual(collections["schema"], "flowwright.console.collections/v1")
            by_id = {row["id"]: row for row in collections["collections"]}
            self.assertEqual(set(by_id), {"console.smoke", "matrix-one"})
            self.assertTrue(all(row["kind"] == "suite" for row in by_id.values()))
            self.assertFalse(by_id["console.smoke"]["legacy_matrix"])
            self.assertEqual(by_id["console.smoke"]["flows"], ["console.root"])
            self.assertTrue(by_id["matrix-one"]["legacy_matrix"])
            self.assertEqual(by_id["matrix-one"]["flows"], ["console.root"])
            self.assertEqual(by_id["matrix-one"]["flow_count"], 1)
            self.assertEqual(by_id["matrix-one"]["axes"], ["mode"])
            self.assertEqual(suites["suites"][0]["flows"], ["console.root"])

            actions = get_json(base + "/api/actions")
            self.assertEqual(actions["registry_version"], "console-1")
            self.assertEqual(actions["actions"][0]["name"], "test.read")
            self.assertEqual(
                actions["actions"][0]["description"], "Read a fixture value by path."
            )

    def test_instances_endpoint_reads_registry_and_owner_metadata(self):
        now = time.time()
        write_json(self.root / ".flowwright" / "hosts" / "hosts.json", {
            "schema": "flowwright.hosts/v1",
            "records": {
                "ue-editor:proj": {
                    "id": "h1",
                    "key": "ue-editor:proj",
                    "provider": "ghosttown",
                    "fingerprint": "fp-1",
                    "state": "ready",
                    "pid": 4242,
                    "data": {"endpoint": "http://127.0.0.1:8731", "port": 8731},
                    "ownership": "owned",
                    "created_at": now - 20,
                    "last_used_at": now - 1,
                    "idle_ttl_s": 600,
                    "lease_owner": "console:pid=4321:job=batch-1:flow=2/5:console.live",
                    "lease_token": "secret-token",
                    "lease_expires_at": now + 120,
                    "keep_reason": "",
                    "keep_permanent": False,
                },
                "ue-editor:external": {
                    "id": "h2",
                    "key": "ue-editor:external",
                    "provider": "ghosttown",
                    "fingerprint": "fp-2",
                    "state": "ready",
                    "pid": 5151,
                    "data": {},
                    "ownership": "external",
                    "created_at": now - 30,
                    "last_used_at": now - 2,
                    "idle_ttl_s": 600,
                    "lease_owner": "cli:pid=777:flow=console.root",
                    "lease_token": "old-token",
                    "lease_expires_at": now - 5,
                    "keep_reason": "user editor",
                    "keep_permanent": True,
                },
            },
        })
        write_json(self.root / ".flowwright" / "hosts" / "extra.json", {"ignored": True})
        with running(self.root / "workspace.json") as base:
            report = get_json(base + "/api/instances")
            status = self._read_status(base + "/api/hosts")
        self.assertEqual(report["schema"], "flowwright.console.instances/v1")
        self.assertFalse(report["management"]["available"])
        instances = {row["key"]: row for row in report["instances"]}
        self.assertEqual(set(instances), {"ue-editor:proj", "ue-editor:external"})
        owned = instances["ue-editor:proj"]
        self.assertEqual(owned["ownership"], "owned")
        self.assertEqual(owned["pid"], 4242)
        self.assertTrue(owned["lease_active"])
        self.assertEqual(
            owned["lease_owner"],
            "console:pid=4321:job=batch-1:flow=2/5:console.live",
        )
        self.assertEqual(owned["lease_owner_meta"]["origin"], "console")
        self.assertEqual(owned["lease_owner_meta"]["pid"], 4321)
        self.assertEqual(owned["lease_owner_meta"]["job_id"], "batch-1")
        self.assertEqual(owned["lease_owner_meta"]["flow_index"], 2)
        self.assertEqual(owned["lease_owner_meta"]["flow_total"], 5)
        self.assertEqual(owned["lease_owner_meta"]["flow_id"], "console.live")
        self.assertEqual(owned["endpoint"], "http://127.0.0.1:8731")
        self.assertEqual(owned["protocol"], "")
        self.assertNotIn("lease_token", owned)
        self.assertNotIn("secret-token", str(report))
        external = instances["ue-editor:external"]
        self.assertEqual(external["ownership"], "external")
        self.assertFalse(external["lease_active"])
        self.assertTrue(external["keep_permanent"])
        self.assertEqual(external["keep_reason"], "user editor")
        self.assertEqual(len(report["directories"]), 1)
        self.assertTrue(report["directories"][0]["exists"])
        self.assertEqual(status, 404)

    def test_instances_provider_actions(self):
        provider_source = """import json
from pathlib import Path

from flowwright.hosting import format_lease_owner


class InstanceProvider:
    def __init__(self, options=None):
        self.options = dict(options or {})
        self.path = Path(self.options["state_file"])

    def _read(self):
        if self.path.is_file():
            return json.loads(self.path.read_text(encoding="utf-8"))
        return {"kinds": [self._kind()], "instances": [], "directories": []}

    def _write(self, data):
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    @staticmethod
    def _kind():
        return {
            "kind": "fake-editor",
            "title": "Fake Editor",
            "driver": "fake-editor-driver",
            "protocol": "agent_bridge_http",
            "modes": ["editor", "headless"],
            "can_launch": True,
            "can_stop": True,
            "can_sweep": True,
            "registry_dir": "fake-registry",
        }

    def instances_snapshot(self):
        return self._read()

    def instances_start(self, *, key=None, spec=None):
        data = self._read()
        key = key or "fake:editor:0"
        spec = dict(spec or {})
        instance = {
            "id": "started-1",
            "key": key,
            "driver": "fake-editor-driver",
            "kind": "fake-editor",
            "mode": str(spec.get("mode") or "editor"),
            "ownership": "owned",
            "state": "ready",
            "pid": 9001,
            "alive": True,
            "registered": True,
            "endpoint": "http://127.0.0.1:9999",
            "port": 9999,
            "protocol": "agent_bridge_http",
            "lease_active": False,
            "lease_owner": None,
            "data": {"spec": spec},
        }
        data["instances"] = [item for item in data["instances"] if item.get("key") != key]
        data["instances"].append(instance)
        self._write(data)
        return {
            "key": key,
            "launched": True,
            "reused": False,
            "pid": 9001,
            "endpoint": instance["endpoint"],
        }

    def instances_stop(self, key, *, force=False):
        data = self._read()
        before = len(data["instances"])
        data["instances"] = [item for item in data["instances"] if item.get("key") != key]
        self._write(data)
        return {"key": key, "stopped": before != len(data["instances"]), "detached": False,
                "ownership": "owned", "keep_reason": ""}

    def instances_sweep(self):
        data = self._read()
        count = len(data["instances"])
        data["instances"] = []
        self._write(data)
        return {"stopped_count": count, "stopped": []}


def create_provider(options=None):
    return InstanceProvider(options)
"""
        (self.root / "instance_provider.py").write_text(provider_source, encoding="utf-8")
        write_json(self.root / "instance.provider.json", {
            "schema": "flowwright.provider/v1",
            "id": "instance-demo",
            "capabilities": ["instance-demo"],
            "target": {"type": "object"},
            "options": {
                "type": "object",
                "properties": {"state_file": {"type": "string"}},
            },
        })
        state_file = self.root / "instances-state.json"
        write_json(state_file, {
            "kinds": [{
                "kind": "fake-editor",
                "title": "Fake Editor",
                "driver": "fake-editor-driver",
                "protocol": "agent_bridge_http",
                "modes": ["editor", "headless"],
                "can_launch": True,
                "can_stop": True,
                "can_sweep": True,
                "registry_dir": "fake-registry",
            }],
            "instances": [{
                "id": "lease-1",
                "key": "fake:leased",
                "driver": "fake-editor-driver",
                "kind": "fake-editor",
                "ownership": "owned",
                "state": "ready",
                "pid": 1111,
                "alive": True,
                "registered": True,
                "endpoint": "http://127.0.0.1:9000",
                "port": 9000,
                "protocol": "agent_bridge_http",
                "lease_active": True,
                "lease_owner": "console:pid=4321:job=batch-1:flow=2/5:fake.flow",
            }],
            "directories": [{"path": "fake-registry", "exists": True, "count": 1}],
        })
        write_json(self.root / "workspace-instances.json", {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "providers": [{
                "id": "instance-demo",
                "descriptor": "instance.provider.json",
                "module": "instance_provider",
                "path": ".",
                "options": {"state_file": str(state_file)},
            }],
            "actions": [{"manifest": "actions.json"}],
            "artifact_root": "evidence",
        })
        with running(self.root / "workspace-instances.json") as base:
            snapshot = get_json(base + "/api/instances")
            self.assertTrue(snapshot["management"]["available"])
            self.assertEqual(snapshot["kinds"][0]["provider"], "instance-demo")
            leased = next(row for row in snapshot["instances"] if row["key"] == "fake:leased")
            self.assertEqual(leased["lease_owner_meta"]["job_id"], "batch-1")
            self.assertEqual(leased["lease_owner_meta"]["flow_index"], 2)
            self.assertEqual(leased["lease_owner_meta"]["flow_total"], 5)

            status, started = post_json(base + "/api/instances/start", {
                "provider": "instance-demo",
                "spec": {"mode": "headless", "map": "DemoMap"},
            })
            self.assertEqual(status, 200, started)
            self.assertEqual(started["action"], "start")
            self.assertEqual(started["result"]["key"], "fake:editor:0")
            self.assertTrue(started["result"]["launched"])
            keys = {row["key"] for row in started["snapshot"]["instances"]}
            self.assertIn("fake:editor:0", keys)

            status, stopped = post_json(base + "/api/instances/stop", {
                "provider": "instance-demo",
                "key": "fake:editor:0",
            })
            self.assertEqual(status, 200, stopped)
            self.assertTrue(stopped["result"]["stopped"])
            self.assertNotIn(
                "fake:editor:0",
                {row["key"] for row in stopped["snapshot"]["instances"]},
            )

            status, swept = post_json(base + "/api/instances/sweep", {})
            self.assertEqual(status, 200, swept)
            self.assertEqual(swept["result"]["providers"]["instance-demo"]["stopped_count"], 1)

    @staticmethod
    def _read_status(url: str) -> int:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                return response.status
        except urllib.error.HTTPError as error:
            return error.code

    def test_flow_detail_contains_graph(self):
        with running(self.root / "workspace.json") as base:
            detail = get_json(base + "/api/flows/console.root")
            self.assertEqual(detail["schema"], "flowwright.console.flow/v1")
            self.assertEqual(detail["flow"]["title"], "Console root")
            self.assertEqual(detail["inventory"]["tags"], ["smoke", "ui"])
            self.assertEqual(detail["inventory"]["requirements"], ["fake"])
            nodes = {node["id"]: node for node in detail["graph"]["nodes"]}
            self.assertEqual(nodes["/steps/0"]["action"], "test.read")
            self.assertEqual(
                nodes["/steps/0"]["description"],
                "Read a marker through the console fixture",
            )
            self.assertEqual(nodes["flow:console.child"]["kind"], "flow_ref")
            self.assertEqual(detail["graph"]["called_flows"], ["console.child"])

    def test_runs_trace_and_evidence_file(self):
        with running(self.root / "workspace.json") as base:
            runs = get_json(base + "/api/runs")["runs"]
            self.assertEqual([run["name"] for run in runs], ["run-1"], "matrix summaries are not runs")
            self.assertEqual(runs[0]["status"], "passed")

            detail = get_json(base + "/api/runs/run-1")
            self.assertEqual(detail["outcome"]["status"], "passed")
            self.assertEqual(len(detail["trace"]), 1)
            self.assertIn("shots/viewport.png", [file["path"] for file in detail["files"]])
            self.assertEqual(len(detail["screenshots"]), 1)
            shot = detail["screenshots"][0]
            self.assertEqual(shot["path"], "shots/viewport.png")
            self.assertEqual(shot["label"], "Viewport after step")
            self.assertEqual(shot["pointer"], "/steps/0/screenshot")
            self.assertEqual(shot["step_id"], "read")
            self.assertEqual(shot["role"], "screenshot")

            with urllib.request.urlopen(base + "/api/runs/run-1/file/shots/viewport.png", timeout=5) as response:
                self.assertEqual(response.headers["Content-Type"], "image/png")
                self.assertEqual(response.read(), PNG)

    def test_runs_and_text_files_are_redacted_on_read(self):
        evidence = self.root / "evidence" / "run-secret"
        write_json(evidence / "manifest.json", {
            "schema": "flowwright.manifest/v1",
            "flow_id": "console.root",
            "flow_hash": "d" * 64,
            "registry_hash": "e" * 64,
            "status": "failed",
            "exit_code": 1,
        })
        write_json(evidence / "outcome.json", {
            "schema": "flowwright.outcome/v1",
            "flow_id": "console.root",
            "status": "failed",
            "exit_code": 1,
            "error": "password=hunter2",
            "failure_capture": {"api_token": "abc999"},
        })
        (evidence / "trace.jsonl").write_text(
            json.dumps({
                "kind": "action",
                "flow_id": "console.root",
                "detail": {"args": {"token": "abc999"}},
            }) + "\n",
            encoding="utf-8",
        )
        (evidence / "server.log").write_text(
            "Authorization: Bearer abc999\n", encoding="utf-8"
        )
        with running(self.root / "workspace.json") as base:
            detail = get_json(base + "/api/runs/run-secret")
            with urllib.request.urlopen(
                base + "/api/runs/run-secret/file/server.log", timeout=5
            ) as response:
                log_text = response.read().decode("utf-8")
            with urllib.request.urlopen(
                base + "/api/runs/run-secret/file/trace.jsonl", timeout=5
            ) as response:
                trace_text = response.read().decode("utf-8")
        serialized = json.dumps(detail)
        self.assertNotIn("hunter2", serialized)
        self.assertNotIn("abc999", serialized)
        self.assertIn("[REDACTED]", serialized)
        self.assertNotIn("abc999", log_text)
        self.assertIn("Authorization: Bearer [REDACTED]", log_text)
        self.assertNotIn("abc999", trace_text)
        self.assertIn("[REDACTED]", trace_text)

    def test_history_scan_and_prune_api(self):
        import os

        old_run = self.root / "evidence" / "old-run"
        write_json(old_run / "outcome.json", {
            "schema": "flowwright.outcome/v1",
            "flow_id": "console.root",
            "status": "failed",
            "exit_code": 1,
        })
        (old_run / "old.png").write_bytes(b"z" * 64)
        old_time = time.time() - 30 * 86400
        for target in [old_run, *old_run.rglob("*")]:
            os.utime(target, (old_time, old_time))
        with running(self.root / "workspace.json") as base:
            history = get_json(base + "/api/history")
            self.assertEqual(history["schema"], "flowwright.history/v1")
            names = {row["name"] for row in history["entries"]}
            self.assertIn("old-run", names)
            self.assertIn("run-1", names)
            self.assertIn("matrix-1", names)
            old_row = next(row for row in history["entries"] if row["name"] == "old-run")
            self.assertEqual(old_row["kind"], "run")
            self.assertEqual(old_row["flow_id"], "console.root")

            status, preview = post_json(base + "/api/history/prune", {
                "keep": 1, "kinds": ["run"], "dry_run": True,
            })
            self.assertEqual(status, 200)
            self.assertTrue(preview["dry_run"])
            self.assertEqual([row["name"] for row in preview["candidates"]], ["old-run"])
            self.assertTrue(old_run.is_dir())

            status, report = post_json(base + "/api/history/prune", {
                "keep": 1, "kinds": ["run"],
            })
            self.assertEqual(status, 200)
            self.assertEqual([row["name"] for row in report["deleted"]], ["old-run"])
            self.assertFalse(old_run.exists())
            self.assertTrue((self.root / "evidence" / "run-1").is_dir())
            remaining = {row["name"] for row in get_json(base + "/api/history")["entries"]}
            self.assertNotIn("old-run", remaining)

    def test_history_prune_api_validation(self):
        with running(self.root / "workspace.json") as base:
            status, error = post_json(base + "/api/history/prune", {})
            self.assertEqual(status, 400)
            self.assertIn("older_than_days or keep", error["error"])
            status, _error = post_json(base + "/api/history/prune", {"keep": -1})
            self.assertEqual(status, 400)
            status, _error = post_json(base + "/api/history/prune", {"keep": 1, "bogus": 1})
            self.assertEqual(status, 400)
            status, _error = post_json(base + "/api/history/prune", {"kinds": "run"})
            self.assertEqual(status, 400)
            status, _error = post_json(base + "/api/history/prune", {"keep": 1, "kinds": ["bogus"]})
            self.assertEqual(status, 400)
            status, _error = post_json(base + "/api/history/prune", {"keep": 1, "dry_run": "yes"})
            self.assertEqual(status, 400)
            status, _error = post_json(
                base + "/api/history/prune", {"keep": 1}, content_type="text/plain"
            )
            self.assertEqual(status, 415)
            status, _error = post_json(base + "/api/history/prune", b"[]")
            self.assertEqual(status, 400)
            status, _error = post_json(base + "/api/history/prune", b"not json")
            self.assertEqual(status, 400)

    def test_matrix_and_suite_result_views(self):
        write_json(self.root / "evidence" / "matrix-1" / "summary.json", {
            "schema": "flowwright.matrix-summary/v1",
            "matrix_id": "c" * 64,
            "matrix": {"flows": ["console.root"], "axes": [{"name": "mode", "values": ["a", "b"]}]},
            "cells": [{
                "id": "console.root#0",
                "flow_id": "console.root",
                "inputs": {"mode": "a"},
                "status": "failed",
                "exit_code": 1,
                "error": "assert broke",
                "error_category": "assertion",
                "attempts": [],
                "artifacts": None,
            }],
            "totals": {"cells": 1, "passed": 0, "failed": 1, "error": 0, "flaky": 0},
            "exit_code": 1,
        })
        write_json(self.root / "evidence" / "suite-smoke" / "summary.json", {
            "schema": "flowwright.suite-summary/v1",
            "suite": {"id": "smoke", "title": "Smoke", "tags": ["quick"]},
            "flows": ["console.root"],
            "entries": [{
                "id": "console.root", "role": "flow", "status": "quarantined",
                "exit_code": 0, "flow_status": "failed", "modifier": "quarantine",
                "reason": "quarantined failure", "error": "assert broke",
                "error_category": "assertion", "soft_failures": ["soft one"],
            }],
            "totals": {"entries": 1, "passed": 0, "failed": 0, "error": 0,
                       "skipped": 0, "xfailed": 0, "xpassed": 0, "quarantined": 1},
            "exit_code": 0,
        })
        with running(self.root / "workspace.json") as base:
            overview = get_json(base + "/api/overview")
            self.assertEqual(overview["matrices"]["total"], 1)
            self.assertEqual(overview["suite_results"]["total"], 1)
            self.assertEqual(overview["test_plans"]["total"], 2)
            plans = get_json(base + "/api/test-plans")
            self.assertEqual(plans["schema"], "flowwright.console.test-plans/v1")
            by_name = {plan["name"]: plan for plan in plans["plans"]}
            self.assertEqual(by_name["suite-smoke"]["kind"], "suite")
            self.assertFalse(by_name["suite-smoke"]["legacy_matrix"])
            self.assertEqual(by_name["matrix-1"]["kind"], "legacy-matrix")
            self.assertTrue(by_name["matrix-1"]["legacy_matrix"])
            self.assertEqual(by_name["matrix-1"]["entry_count"], 1)
            plan = get_json(base + "/api/test-plans/matrix-1")
            self.assertEqual(plan["schema"], "flowwright.console.test-plan/v1")
            self.assertTrue(plan["legacy_matrix"])
            matrices = get_json(base + "/api/matrices")["matrices"]
            self.assertEqual(matrices[0]["name"], "matrix-1")
            self.assertEqual(matrices[0]["cell_count"], 1)
            matrix = get_json(base + "/api/matrices/matrix-1")
            self.assertEqual(matrix["schema"], "flowwright.console.matrix/v1")
            self.assertEqual(matrix["summary"]["cells"][0]["error"], "assert broke")
            suites = get_json(base + "/api/suite-results")["suites"]
            self.assertEqual(suites[0]["id"], "smoke")
            self.assertEqual(suites[0]["entry_count"], 1)
            suite = get_json(base + "/api/suite-results/suite-smoke")
            self.assertEqual(suite["schema"], "flowwright.console.suite-result/v1")
            self.assertEqual(suite["summary"]["entries"][0]["reason"], "quarantined failure")

    def test_run_detail_shows_recording_otel_and_nested_cell_runs(self):
        run_dir = self.root / "evidence" / "run-1"
        write_json(run_dir / "recording.json", {
            "schema": "flowwright.recording/v1",
            "flow_id": "console.root",
            "provider": "fake",
            "actions": [{
                "pointer": "/steps/0", "action": "fake.echo", "args": {"value": 1},
                "status": "ok", "result": 1,
            }],
            "outcome": {"status": "passed", "exit_code": 0},
        })
        events = (
            TraceEvent("flow.start", "console.root", "", time_unix_nano=1_000_000_000),
            TraceEvent("step.start", "console.root", "/steps/0", time_unix_nano=1_100_000_000),
            TraceEvent("step.end", "console.root", "/steps/0", time_unix_nano=1_200_000_000),
            TraceEvent("flow.end", "console.root", "", time_unix_nano=1_300_000_000),
        )
        write_json(run_dir / "trace.otel.json", build_document(events, flow_id="console.root"))

        derived_dir = self.root / "evidence" / "run-derived"
        write_json(derived_dir / "manifest.json", {
            "schema": "flowwright.manifest/v1", "flow_id": "console.root", "provider": "fake",
        })
        write_json(derived_dir / "outcome.json", {
            "schema": "flowwright.outcome/v1", "flow_id": "console.root",
            "status": "passed", "exit_code": 0,
        })
        (derived_dir / "trace.jsonl").write_text(
            "\n".join(json.dumps(event.as_dict()) for event in events[:2]) + "\n",
            encoding="utf-8",
        )
        nested = self.root / "evidence" / "matrix-1" / "flow-0-20260101T000000Z"
        write_json(nested / "manifest.json", {
            "schema": "flowwright.manifest/v1", "flow_id": "console.nested", "provider": "fake",
        })
        write_json(nested / "outcome.json", {
            "schema": "flowwright.outcome/v1", "flow_id": "console.nested",
            "status": "passed", "exit_code": 0,
        })
        with running(self.root / "workspace.json") as base:
            detail = get_json(base + "/api/runs/run-1")
            self.assertEqual(detail["recording"]["document"]["actions"][0]["action"], "fake.echo")
            self.assertEqual(detail["otel"]["source"], "file")
            self.assertEqual(detail["otel"]["span_count"], 2)
            self.assertEqual(detail["otel"]["problems"], [])
            otel = get_json(base + "/api/runs/run-1/otel")
            self.assertEqual(otel["schema"], "flowwright.console.otel/v1")
            self.assertEqual(otel["document"]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["name"],
                             "flow console.root")
            derived = get_json(base + "/api/runs/run-derived")
            self.assertEqual(derived["otel"]["source"], "derived")
            self.assertEqual(derived["otel"]["span_count"], 2)
            nested_detail = get_json(base + "/api/runs/flow-0-20260101T000000Z")
            self.assertEqual(nested_detail["outcome"]["flow_id"], "console.nested")

    def test_compare_runs_endpoint_reports_verdict_trace_and_file_diffs(self):
        run_two = self.root / "evidence" / "run-2"
        same_events = [
            {"kind": "flow.start", "flow_id": "console.root", "status": "ok",
             "time_unix_nano": 100},
            {"kind": "flow.end", "flow_id": "console.root", "pointer": "", "status": "ok",
             "time_unix_nano": 200},
        ]
        write_json(run_two / "manifest.json", {
            "schema": "flowwright.manifest/v1", "flow_id": "console.root", "provider": "fake",
            "flow_hash": "a" * 64, "registry_hash": "b" * 64,
        })
        write_json(run_two / "outcome.json", {
            "schema": "flowwright.outcome/v1", "flow_id": "console.root",
            "status": "passed", "exit_code": 0, "error": None,
            "flow_hash": "a" * 64, "registry_hash": "b" * 64,
            "close": {"clean": True, "reason": "the engine exited 0 on its own", "notes": ""},
        })
        (run_two / "trace.jsonl").write_text(
            "\n".join(json.dumps(event) for event in same_events) + "\n", encoding="utf-8"
        )
        run_three = self.root / "evidence" / "run-3"
        write_json(run_three / "manifest.json", {
            "schema": "flowwright.manifest/v1", "flow_id": "console.root", "provider": "fake",
            "flow_hash": "d" * 64, "registry_hash": "b" * 64,
        })
        write_json(run_three / "outcome.json", {
            "schema": "flowwright.outcome/v1", "flow_id": "console.root",
            "status": "failed", "exit_code": 1, "error": "password=hunter2",
            "error_category": "assertion", "soft_failures": ["soft"],
            "flow_hash": "d" * 64, "registry_hash": "b" * 64,
        })
        (run_three / "trace.jsonl").write_text(
            json.dumps({**same_events[0], "time_unix_nano": 999}) + "\n"
            + json.dumps({"kind": "action", "flow_id": "console.root", "pointer": "/steps/0"}) + "\n",
            encoding="utf-8",
        )
        (run_three / "extra.txt").write_text("x", encoding="utf-8")
        with running(self.root / "workspace.json") as base:
            same = get_json(base + "/api/runs/compare?left=run-1&right=run-2")
            self.assertEqual(same["schema"], "flowwright.console.compare/v1")
            self.assertTrue(same["same_flow"])
            self.assertTrue(same["same_flow_hash"])
            self.assertFalse(same["verdict"]["changed"])
            self.assertTrue(same["trace"]["changed"])
            self.assertEqual(same["trace"]["first_difference"]["index"], 1)

            changed = get_json(base + "/api/runs/compare?left=run-1&right=run-3")
            self.assertFalse(changed["same_flow_hash"])
            self.assertTrue(changed["verdict"]["changed"])
            self.assertEqual(changed["verdict"]["right"]["error"], "password=[REDACTED]")
            self.assertIn("extra.txt", changed["files"]["only_right"])
            self.assertIn("trace.jsonl", changed["files"]["changed_paths"])
            kinds = {row["kind"]: row for row in changed["trace"]["by_kind"]}
            self.assertEqual(kinds["action"]["right"], 1)

            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(base + "/api/runs/compare?left=run-1", timeout=5)
            self.assertEqual(caught.exception.code, 400)

    def test_unknown_and_traversal_are_404(self):
        with running(self.root / "workspace.json") as base:
            for path in (
                "/api/flows/missing",
                "/api/runs/missing",
                "/api/runs/run-1/file/../../secret.txt",
                "/api/runs/run-1/file/%2e%2e/%2e%2e/secret.txt",
            ):
                with self.assertRaises(urllib.error.HTTPError, msg=path) as caught:
                    urllib.request.urlopen(base + path, timeout=5)
                self.assertEqual(caught.exception.code, 404, path)


class ConsoleExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def write_workspace(
        self,
        flows: dict[str, dict],
        *,
        artifact_root: str | None = "evidence",
        destructive_actions: list[str] | None = None,
        redaction: dict | None = None,
    ) -> None:
        for name, flow in flows.items():
            write_json(self.root / "flows" / f"{name}.flow.json", flow)
        workspace = {"schema": "flowwright.workspace/v1", "roots": ["flows"]}
        if artifact_root is not None:
            workspace["artifact_root"] = artifact_root
        if redaction is not None:
            workspace["redaction"] = redaction
        if destructive_actions:
            actions = []
            registrations = []
            for name in destructive_actions:
                actions.append({
                    "name": name,
                    "args": {"type": "object"},
                    "result": {"type": "object"},
                    "effects": ["mutate"],
                    "danger": "destructive",
                    "providers": ["fake"],
                })
                registrations.append(
                    f"    registry.register({name!r}, "
                    "lambda context, args: {'destroyed': True}, "
                    "args_schema={'type': 'object'}, result_schema={'type': 'object'}, "
                    "effects=('mutate',), danger='destructive')\n"
                )
            write_json(self.root / "actions.json", {
                "schema": "flowwright.actions/v1",
                "registry_version": "console-exec-1",
                "actions": actions,
            })
            workspace["actions"] = [{
                "manifest": "actions.json",
                "path": ".",
                "module": "test_console_actions",
                "factory": "create_registry",
            }]
            (self.root / "test_console_actions.py").write_text(
                "from flowwright.actions import ActionRegistry\n"
                "def create_registry(options=None):\n"
                "    registry = ActionRegistry('console-exec-1')\n"
                + "".join(registrations)
                + "    return registry\n",
                encoding="utf-8",
            )
        write_json(self.root / "workspace.json", workspace)

    def test_execution_runs_selected_flows_serially_and_preserves_failures(self):
        self.write_workspace({
            "run.one": {
                "schema": "flowwright.flow/v1",
                "id": "run.one",
                "run": {"provider": "fake"},
                "steps": [{
                    "description": "Sleep briefly before the next Flow starts",
                    "call": "fake.sleep",
                    "args": {"seconds": 0.15},
                }],
            },
            "run.two": {
                "schema": "flowwright.flow/v1",
                "id": "run.two",
                "run": {"provider": "fake"},
                "steps": [{
                    "description": "Fail with an assertion without stopping the batch",
                    "call": "fake.fail",
                    "args": {"category": "assertion", "message": "expected console failure password=hunter2"},
                }],
            },
            "run.three": {
                "schema": "flowwright.flow/v1",
                "id": "run.three",
                "run": {"provider": "fake"},
                "steps": [{
                    "description": "Echo after the failed Flow",
                    "call": "fake.echo",
                    "args": {"value": 3},
                }],
            },
        }, redaction={"replacement": "***"})
        with running(self.root / "workspace.json") as base:
            initial = get_json(base + "/api/executions")
            self.assertEqual(initial["schema"], "flowwright.console.executions/v1")
            self.assertTrue(initial["available"])
            self.assertIsNone(initial["active"])
            self.assertEqual(initial["recent"], [])

            status, payload = post_json(base + "/api/executions", {
                "flows": ["run.one", "run.two", "run.three"],
            })
            self.assertEqual(status, 202)
            job_id = payload["execution"]["id"]
            self.assertEqual(payload["execution"]["status"], "running")
            self.assertEqual(len(payload["execution"]["items"]), 3)

            final = wait_for_execution(base)
            self.assertEqual(final["id"], job_id)
            self.assertEqual(final["status"], "completed")
            self.assertEqual(final["flows"], ["run.one", "run.two", "run.three"])
            statuses = [item["status"] for item in final["items"]]
            self.assertEqual(statuses, ["passed", "failed", "passed"])
            self.assertEqual(final["items"][1]["error_category"], "assertion")
            self.assertIn("expected console failure password=***", final["items"][1]["error"])
            self.assertNotIn("hunter2", json.dumps(final))
            self.assertEqual(final["totals"]["passed"], 2)
            self.assertEqual(final["totals"]["failed"], 1)
            for item in final["items"]:
                self.assertTrue(item["run_name"], item)
            self.assertGreaterEqual(final["duration_s"], 0.1)
            self.assertGreaterEqual(
                final["items"][1]["started"], final["items"][0]["finished"]
            )
            self.assertGreaterEqual(
                final["items"][2]["started"], final["items"][1]["finished"]
            )

            detail = get_json(base + f"/api/executions/{job_id}")
            self.assertEqual(detail["schema"], "flowwright.console.execution/v1")
            self.assertEqual(detail["execution"]["id"], job_id)
            runs = {run["name"] for run in get_json(base + "/api/runs")["runs"]}
            for item in final["items"]:
                self.assertIn(item["run_name"], runs)
            run_detail = get_json(base + f"/api/runs/{final['items'][0]['run_name']}")
            self.assertEqual(run_detail["outcome"]["status"], "passed")

    def test_execution_reports_live_step_progress(self):
        self.write_workspace({
            "run.live": {
                "schema": "flowwright.flow/v1",
                "id": "run.live",
                "run": {"provider": "fake"},
                "steps": [{
                    "description": "Sleep long enough to observe the active step",
                    "call": "fake.sleep",
                    "args": {"seconds": 1.0},
                }],
            },
        })
        with running(self.root / "workspace.json") as base:
            status, payload = post_json(base + "/api/executions", {"flows": ["run.live"]})
            self.assertEqual(status, 202)
            job_id = payload["execution"]["id"]
            observed = None
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                detail = get_json(base + f"/api/executions/{job_id}")
                item = detail["execution"]["items"][0]
                progress = item.get("progress")
                if item["status"] == "running" and progress and progress.get("current"):
                    observed = progress
                    break
                if item["status"] != "running" and item["status"] != "pending":
                    break
                time.sleep(0.1)
            self.assertIsNotNone(observed, "live progress did not expose the active step")
            self.assertEqual(observed["phase"], "running steps")
            self.assertEqual(observed["current"]["pointer"], "/steps/0")
            self.assertEqual(observed["current"]["action"], "fake.sleep")
            self.assertIsInstance(observed["current"]["elapsed_s"], (int, float))
            final = wait_for_execution(base)
            self.assertEqual(final["items"][0]["status"], "passed")

    def test_execution_reports_nested_flow_path_timeline_and_events(self):
        child_description = {"zh-CN": "子流程里等待一秒", "en": "Sleep inside the child Flow"}
        via_description = {"zh-CN": "复用子流程完成收尾", "en": "Reuse the child Flow"}
        self.write_workspace({
            "run.nested.root": {
                "schema": "flowwright.flow/v1",
                "id": "run.nested.root",
                "title": {"zh-CN": "嵌套根流程", "en": "Nested root"},
                "run": {"provider": "fake"},
                "steps": [
                    {
                        "description": {"zh-CN": "先读一个标记", "en": "Read a marker first"},
                        "call": "fake.echo",
                        "args": {"value": 1},
                    },
                    {
                        "description": via_description,
                        "call_flow": "run.nested.child",
                    },
                ],
            },
            "run.nested.child": {
                "schema": "flowwright.flow/v1",
                "id": "run.nested.child",
                "title": {"zh-CN": "嵌套子流程", "en": "Nested child"},
                "steps": [
                    {
                        "description": child_description,
                        "call": "fake.sleep",
                        "args": {"seconds": 1.0},
                    },
                    {
                        "description": "Child finish",
                        "call": "fake.echo",
                        "args": {"value": 2},
                    },
                ],
            },
        })
        with running(self.root / "workspace.json") as base:
            status, payload = post_json(base + "/api/executions", {"flows": ["run.nested.root"]})
            self.assertEqual(status, 202)
            job_id = payload["execution"]["id"]
            observed = None
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                detail = get_json(base + f"/api/executions/{job_id}")
                item = detail["execution"]["items"][0]
                progress = item.get("progress")
                current = progress.get("current") if progress else None
                if (
                    item["status"] == "running"
                    and current
                    and current.get("pointer") == "/flows/run.nested.child/steps/0"
                ):
                    observed = progress
                    break
                if item["status"] not in ("running", "pending"):
                    break
                time.sleep(0.1)
            self.assertIsNotNone(observed, "nested Flow progress did not expose the child step")
            self.assertEqual(observed["phase"], "running steps")
            self.assertEqual(observed["root_flow_id"], "run.nested.root")
            self.assertEqual(observed["current"]["flow_id"], "run.nested.child")
            self.assertEqual(observed["current"]["action"], "fake.sleep")
            self.assertEqual(observed["current"]["description"], child_description)

            flow_path = observed["flow_path"]
            self.assertEqual(flow_path["flow_id"], "run.nested.child")
            self.assertEqual(
                [frame["flow_id"] for frame in flow_path["frames"]],
                ["run.nested.root", "run.nested.child"],
            )
            self.assertEqual(flow_path["frames"][1]["via"]["pointer"], "/steps/1")
            self.assertEqual(flow_path["frames"][1]["via"]["description"], via_description)
            child_progress = next(
                row for row in observed["flow_progress"]
                if row["flow_id"] == "run.nested.child"
            )
            self.assertTrue(child_progress["active"])
            self.assertEqual(child_progress["steps_started"], 1)
            self.assertEqual(child_progress["current"]["description"], child_description)

            timeline = {record["pointer"]: record for record in observed["steps"]}
            self.assertEqual(timeline["/steps/0"]["status"], "ok")
            self.assertEqual(timeline["/steps/1"]["status"], "running")
            self.assertEqual(timeline["/steps/1"]["description"], via_description)
            self.assertEqual(
                timeline["/flows/run.nested.child/steps/0"]["description"],
                child_description,
            )
            event_kinds = [event["kind"] for event in observed["recent_events"]]
            self.assertIn("call_flow.start", event_kinds)
            self.assertIn("step.start", event_kinds)
            self.assertIsInstance(observed["elapsed_s"], (int, float))
            self.assertIsInstance(observed["phase_elapsed_s"], (int, float))
            self.assertIsInstance(observed["last_activity_s"], (int, float))
            final = wait_for_execution(base)
            self.assertEqual(final["items"][0]["status"], "passed")

    def test_progress_tracker_keeps_phase_timing_when_no_new_events_arrive(self):
        metadata = {
            "flow.root": {
                "title": "Root Flow",
                "description": None,
                "steps": {
                    "/steps/0": {
                        "kind": "call",
                        "description": {"zh-CN": "打开 Provider 会话", "en": "Open the provider session"},
                        "action": "fake.open",
                        "call_flow": None,
                        "step_id": None,
                        "context": None,
                        "event": None,
                    },
                },
            },
        }
        base = 1_700_000_000.0
        tracker = _ProgressTracker(base, metadata)
        tracker.consume({
            "kind": "flow.start",
            "flow_id": "flow.root",
            "pointer": "",
            "time_unix_nano": int(base * 1_000_000_000),
        })
        tracker.consume({
            "kind": "provider.open",
            "flow_id": "flow.root",
            "pointer": "",
            "detail": {"context": "default"},
            "time_unix_nano": int((base + 1) * 1_000_000_000),
        })
        stalled = tracker.snapshot(now=base + 46)
        self.assertEqual(stalled["phase"], "opening provider")
        self.assertEqual(stalled["phase_elapsed_s"], 45.0)
        self.assertEqual(stalled["last_activity_s"], 45.0)
        self.assertIsNone(stalled["current"])
        self.assertEqual(stalled["steps_started"], 0)
        self.assertEqual(stalled["flow_path"]["frames"][0]["flow_id"], "flow.root")

        # The executor stores the presented snapshot and re-presents it on every API poll.
        polled = _present_progress(stalled, base + 50)
        self.assertEqual(polled["phase_elapsed_s"], 49.0)
        self.assertEqual(polled["last_activity_s"], 49.0)

        tracker.consume({
            "kind": "step.start",
            "flow_id": "flow.root",
            "pointer": "/steps/0",
            "time_unix_nano": int((base + 46) * 1_000_000_000),
        })
        tracker.consume({
            "kind": "action",
            "flow_id": "flow.root",
            "pointer": "/steps/0",
            "action": "fake.open",
            "time_unix_nano": int((base + 46.1) * 1_000_000_000),
        })
        active = tracker.snapshot(now=base + 47)
        self.assertEqual(active["phase"], "running steps")
        self.assertEqual(active["phase_elapsed_s"], 1.0)
        self.assertEqual(active["current"]["description"]["zh-CN"], "打开 Provider 会话")
        self.assertEqual(active["current"]["action"], "fake.open")

    def test_execution_rejects_bad_requests_and_serializes_one_active_batch(self):
        self.write_workspace({
            "run.ok": {
                "schema": "flowwright.flow/v1",
                "id": "run.ok",
                "run": {"provider": "fake"},
                "steps": [{
                    "description": "Echo one value",
                    "call": "fake.echo",
                    "args": {"value": 1},
                }],
            },
            "run.reusable": {
                "schema": "flowwright.flow/v1",
                "id": "run.reusable",
                "steps": [{
                    "description": "Reusable Flow without a run block",
                    "call": "fake.echo",
                    "args": {"value": 2},
                }],
            },
            "run.slow": {
                "schema": "flowwright.flow/v1",
                "id": "run.slow",
                "run": {"provider": "fake"},
                "steps": [{
                    "description": "Sleep until the batch is cancelled",
                    "call": "fake.sleep",
                    "args": {"seconds": 5},
                }],
            },
        })
        with running(self.root / "workspace.json") as base:
            self.assertEqual(post_json(base + "/api/executions", {"flows": []})[0], 400)
            self.assertEqual(post_json(base + "/api/executions", {"flows": ["missing"]})[0], 404)
            self.assertEqual(post_json(base + "/api/executions", {"flows": ["run.reusable"]})[0], 400)
            self.assertEqual(post_json(base + "/api/executions", {"flows": ["run.ok", "run.ok"]})[0], 400)
            self.assertEqual(
                post_json(base + "/api/executions", b"{", "application/json")[0], 400
            )
            self.assertEqual(
                post_json(base + "/api/executions", {"flows": ["run.ok"]}, "text/plain")[0], 415
            )
            self.assertEqual(
                post_json(base + "/api/executions", {
                    "flows": ["run.ok"], "approvals": ["fake.echo"],
                })[0],
                400,
            )
            self.assertEqual(post_json(base + "/api/executions/nope/cancel", {})[0], 404)

            status, payload = post_json(base + "/api/executions", {"flows": ["run.slow"]})
            self.assertEqual(status, 202)
            job_id = payload["execution"]["id"]
            self.assertEqual(post_json(base + "/api/executions", {"flows": ["run.ok"]})[0], 409)
            self.assertEqual(
                post_json(base + f"/api/executions/{job_id}/cancel", {}, "text/plain")[0], 415
            )
            status, cancelled = post_json(
                base + f"/api/executions/{job_id}/cancel", {}
            )
            self.assertEqual(status, 200)
            self.assertEqual(cancelled["execution"]["id"], job_id)
            final = wait_for_execution(base, timeout=10.0)
            self.assertEqual(final["status"], "cancelled")
            self.assertEqual(final["items"][0]["status"], "cancelled")
            self.assertLess(final["duration_s"], 4.0)
            self.assertEqual(
                post_json(base + f"/api/executions/{job_id}/cancel", {})[0], 409
            )

            status, payload = post_json(base + "/api/executions", {"flows": ["run.ok"]})
            self.assertEqual(status, 202)
            final = wait_for_execution(base)
            self.assertEqual(final["status"], "completed")
            self.assertEqual(final["items"][0]["status"], "passed")

    def test_execution_requires_explicit_destructive_approval(self):
        self.write_workspace({
            "run.destroy": {
                "schema": "flowwright.flow/v1",
                "id": "run.destroy",
                "run": {"provider": "fake"},
                "steps": [{
                    "description": "Call the destructive fixture Action",
                    "call": "test.destroy",
                    "args": {},
                }],
            },
        }, destructive_actions=["test.destroy"])
        with running(self.root / "workspace.json") as base:
            flows = get_json(base + "/api/flows")["flows"]
            self.assertEqual(flows[0]["danger"], ["test.destroy"])
            self.assertEqual(
                post_json(base + "/api/executions", {
                    "flows": ["run.destroy"], "approvals": ["fake.echo"],
                })[0],
                400,
            )
            status, _ = post_json(base + "/api/executions", {"flows": ["run.destroy"]})
            self.assertEqual(status, 202)
            final = wait_for_execution(base)
            self.assertEqual(final["items"][0]["status"], "error")
            self.assertEqual(final["items"][0]["exit_code"], 2)
            self.assertEqual(final["items"][0]["error_category"], "infrastructure")
            self.assertIn("not approved", final["items"][0]["error"])

            status, _ = post_json(base + "/api/executions", {
                "flows": ["run.destroy"], "approvals": ["test.destroy"],
            })
            self.assertEqual(status, 202)
            final = wait_for_execution(base)
            self.assertEqual(final["items"][0]["status"], "passed")
            self.assertEqual(final["approvals"], ["test.destroy"])

    def test_multi_context_preview_execution_and_live_progress(self):
        self.write_workspace({
            "ctx.run": {
                "schema": "flowwright.flow/v1",
                "id": "ctx.run",
                "title": "Contexts live",
                "run": {
                    "contexts": {
                        "ue": {"provider": "fake", "target": {"mode": "editor"}},
                        "web": {"provider": "fake", "target": {"url": "http://local"}},
                    }
                },
                "steps": [{
                    "description": "Sleep in the browser context",
                    "call": "fake.sleep",
                    "context": "web",
                    "args": {"seconds": 0.5},
                }],
            },
            "ctx.preview": {
                "schema": "flowwright.flow/v1",
                "id": "ctx.preview",
                "run": {
                    "contexts": {
                        "ue": {"provider": "fake", "target": {}},
                        "web": {"provider": "fake", "target": {}},
                    }
                },
                "steps": [{
                    "description": "Echo in the editor context",
                    "call": "fake.echo",
                    "context": "ue",
                    "args": {"value": 7},
                }],
            },
        })
        fail_dir = self.root / "evidence" / "ctx-fail"
        write_json(fail_dir / "manifest.json", {
            "schema": "flowwright.manifest/v1",
            "flow_id": "ctx.run",
            "provider": "fake",
            "contexts": [
                {"name": "ue", "provider": "fake"},
                {"name": "web", "provider": "fake"},
            ],
        })
        write_json(fail_dir / "outcome.json", {
            "schema": "flowwright.outcome/v1",
            "flow_id": "ctx.run",
            "status": "failed",
            "exit_code": 1,
            "error": "boom",
            "error_category": "assertion",
            "contexts": [
                {
                    "name": "ue",
                    "provider": "fake",
                    "close": {"clean": True, "reason": "", "notes": ""},
                    "artifacts": "contexts/ue",
                },
                {
                    "name": "web",
                    "provider": "fake",
                    "close": {"clean": True, "reason": "", "notes": ""},
                    "failure_capture": {"screenshot": "failure.png"},
                    "artifacts": "contexts/web",
                },
            ],
        })
        (fail_dir / "contexts" / "web").mkdir(parents=True)
        (fail_dir / "contexts" / "web" / "failure.png").write_bytes(PNG)
        with running(self.root / "workspace.json") as base:
            flows = {row["id"]: row for row in get_json(base + "/api/flows")["flows"]}
            row = flows["ctx.preview"]
            self.assertTrue(row["runnable"])
            self.assertIsNone(row["provider"])
            self.assertEqual([item["name"] for item in row["contexts"]], ["ue", "web"])
            self.assertEqual(row["contexts"][1]["provider"], "fake")

            detail = get_json(base + "/api/flows/ctx.preview")
            nodes = {node["id"]: node for node in detail["graph"]["nodes"]}
            self.assertEqual(nodes["/steps/0"]["context"], "ue")

            _index, script_path, _style_path = react_assets(base)
            with urllib.request.urlopen(base + script_path, timeout=5) as response:
                script = response.read().decode("utf-8")
            self.assertIn("context {name}", script)
            self.assertIn("context {name} · {provider}", script)

            status, payload = post_json(base + "/api/executions", {
                "flows": ["ctx.run", "ctx.preview"],
            })
            self.assertEqual(status, 202)
            job_id = payload["execution"]["id"]
            observed = None
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                execution = get_json(base + f"/api/executions/{job_id}")["execution"]
                item = execution["items"][0]
                progress = item.get("progress")
                if (
                    item["status"] == "running"
                    and progress
                    and progress.get("current")
                    and progress["current"].get("context") == "web"
                ):
                    observed = progress
                    break
                if item["status"] not in ("running", "pending"):
                    break
                time.sleep(0.05)
            self.assertIsNotNone(observed, "live progress did not expose the active context")
            self.assertEqual(observed["current"]["pointer"], "/steps/0")
            self.assertEqual(observed["current"]["action"], "fake.sleep")
            final = wait_for_execution(base)
            self.assertEqual(final["status"], "completed")
            self.assertEqual([item["status"] for item in final["items"]], ["passed", "passed"])

            run_detail = get_json(base + f"/api/runs/{final['items'][0]['run_name']}")
            outcome_contexts = run_detail["outcome"]["contexts"]
            self.assertEqual([item["name"] for item in outcome_contexts], ["ue", "web"])
            self.assertEqual(outcome_contexts[0]["artifacts"], "contexts/ue")
            self.assertTrue(outcome_contexts[0]["close"]["clean"])
            self.assertEqual(
                [item["name"] for item in run_detail["manifest"]["contexts"]],
                ["ue", "web"],
            )
            failed = get_json(base + "/api/runs/ctx-fail")
            failed_contexts = failed["outcome"]["contexts"]
            self.assertEqual(failed_contexts[1]["failure_capture"], {"screenshot": "failure.png"})
            self.assertEqual(failed_contexts[1]["artifacts"], "contexts/web")
            self.assertIn(
                "contexts/web/failure.png",
                {row["path"] for row in failed["files"]},
            )

    def test_execution_is_unavailable_without_artifact_root(self):
        self.write_workspace({
            "run.ok": {
                "schema": "flowwright.flow/v1",
                "id": "run.ok",
                "run": {"provider": "fake"},
                "steps": [{
                    "description": "Echo one value",
                    "call": "fake.echo",
                    "args": {"value": 1},
                }],
            },
        }, artifact_root=None)
        with running(self.root / "workspace.json") as base:
            document = get_json(base + "/api/executions")
            self.assertFalse(document["available"])
            self.assertIn("artifact_root", document["reason"])
            status, payload = post_json(base + "/api/executions", {"flows": ["run.ok"]})
            self.assertEqual(status, 400)
            self.assertIn("artifact_root", payload["error"])


if __name__ == "__main__":
    unittest.main()
