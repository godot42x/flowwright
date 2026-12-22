from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from flowwright.console import create_server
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
            "description": "Exercises the read-only console.",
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
        self.workspace = load_workspace(self.root / "workspace.json")

    def test_index_and_assets_are_served(self):
        with running(self.root / "workspace.json") as base:
            with urllib.request.urlopen(base + "/", timeout=5) as response:
                self.assertIn("text/html", response.headers["Content-Type"])
                self.assertIn("Flowwright", response.read().decode("utf-8"))
            with urllib.request.urlopen(base + "/app.css", timeout=5) as response:
                self.assertIn("text/css", response.headers["Content-Type"])
            with urllib.request.urlopen(base + "/app.js", timeout=5) as response:
                self.assertIn("javascript", response.headers["Content-Type"])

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
            self.assertEqual(suites["suites"][0]["flows"], ["console.root"])

            actions = get_json(base + "/api/actions")
            self.assertEqual(actions["registry_version"], "console-1")
            self.assertEqual(actions["actions"][0]["name"], "test.read")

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


if __name__ == "__main__":
    unittest.main()
