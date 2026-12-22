from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import flowwright
from flowwright import schema
from flowwright.actions import ActionContext
from flowwright.contrib.process_provider import ProcessProvider, create_provider
from flowwright.contrib.registry import create_registry
from flowwright.errors import ActionError, AssertionFailure
from flowwright.image import _png_gray
from flowwright.redaction import Redactor
from flowwright.sdk import ProviderConformanceMixin
from flowwright.trace import TraceWriter

from .test_cli import invoke

CONTRIB = Path(flowwright.__file__).resolve().parent / "contrib"


def context(artifacts: Path | None = None, *, session=None, cancel=None, deadline=None):
    values = {
        "session": session,
        "flow_id": "contrib.test",
        "pointer": "/steps/0",
        "trace": TraceWriter(),
        "artifacts": artifacts,
        "deadline": deadline,
    }
    if cancel is not None:
        values["cancel"] = cancel
    return ActionContext(**values)


class ProcessProviderConformance(ProviderConformanceMixin, unittest.TestCase):
    provider_factory = staticmethod(create_provider)
    provider_descriptor_path = CONTRIB / "process.provider.json"
    sample_target = {"command": "echo", "args": ["hello"]}


class ContribRegistryTests(unittest.TestCase):
    def test_snapshot_covers_generic_contrib_actions(self):
        snapshot = create_registry().snapshot()
        self.assertEqual(schema.validate(snapshot, "actions"), [])
        names = {action["name"] for action in snapshot["actions"]}
        self.assertTrue({
            "file.exists", "file.read_text", "file.write_text", "file.glob",
            "process.wait", "process.log_contains", "process.signal",
            "http.request", "http.assert_status", "time.sleep", "time.now",
            "log.count", "log.tail", "log.assert_contains", "image.assert_baseline",
        } <= names)
        self.assertEqual(create_registry().registry_version, "flowwright-contrib-5")
        self.assertFalse(
            any(name.startswith(("browser.", "cua.")) for name in names),
            "driver bridges belong in the external extensions package",
        )
        for action in snapshot["actions"]:
            for key in ("args", "result"):
                if key in action:
                    self.assertIsNone(schema.validate_subschema(action[key]), action["name"])


class FileActionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.registry = create_registry()

    def invoke(self, name, args):
        return self.registry.invoke(context(self.artifacts), name, args)

    def test_write_read_exists_glob_and_contains(self):
        path = self.root / "note.txt"
        written = self.invoke("file.write_text", {"path": str(path), "text": "hello\nworld\n"})
        self.assertEqual(written["path"], str(path))
        info = self.invoke("file.exists", {"path": str(path)})
        self.assertTrue(info["exists"])
        self.assertEqual(info["size"], len("hello\nworld\n"))
        self.assertEqual(path.read_bytes(), b"hello\nworld\n")
        self.assertFalse(self.invoke("file.exists", {"path": str(self.root / "missing")})["exists"])
        read = self.invoke("file.read_text", {"path": str(path)})
        self.assertEqual(read["text"], "hello\nworld\n")
        self.assertTrue(self.invoke("file.assert_contains", {"path": str(path), "text": "world"})["contains"])
        with self.assertRaises(AssertionFailure):
            self.invoke("file.assert_contains", {"path": str(path), "text": "absent"})
        globbed = self.invoke("file.glob", {"pattern": "*.txt", "root": str(self.root)})
        self.assertEqual(globbed["paths"], [str(path)])

        document = self.root / "data.json"
        document.write_text(json.dumps({"answer": 42}), encoding="utf-8")
        loaded = self.invoke("file.read_json", {"path": str(document)})
        self.assertEqual(loaded["json"], {"answer": 42})

    def test_append_and_bad_json_are_reported(self):
        path = self.root / "append.txt"
        self.registry.invoke(context(self.artifacts), "file.write_text", {"path": str(path), "text": "a"})
        self.registry.invoke(context(self.artifacts), "file.write_text", {
            "path": str(path), "text": "b", "append": True,
        })
        self.assertEqual(path.read_text(encoding="utf-8"), "ab")
        bad = self.root / "bad.json"
        bad.write_text("{", encoding="utf-8")
        with self.assertRaises(ActionError) as caught:
            self.invoke("file.read_json", {"path": str(bad)})
        self.assertEqual(caught.exception.category, "environment")


class ProcessProviderTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.registry = create_registry()

    def test_process_provider_runs_captures_log_and_closes(self):
        provider = ProcessProvider()
        run = {
            "provider": "process",
            "target": {
                "command": sys.executable,
                "args": ["-c", "print('started'); print('token=hidden'); raise SystemExit(0)"],
            },
        }
        provider.setup(run)
        session = provider.open(run)
        ctx = context(self.root, session=session)
        matched = self.registry.invoke(ctx, "process.log_contains", {
            "pattern": r"started", "regex": True, "timeout_s": 5,
        })
        self.assertTrue(matched["matched"])
        waited = self.registry.invoke(ctx, "process.wait", {"timeout_s": 5})
        self.assertEqual(waited["exit_code"], 0)
        code = self.registry.invoke(ctx, "process.exit_code", {})
        self.assertEqual(code["exit_code"], 0)
        log = self.registry.invoke(ctx, "process.log_text", {"lines": 1})
        self.assertIn("token=hidden", log["text"])
        outcome = provider.close(session)
        self.assertTrue(outcome.clean)
        self.assertEqual(outcome.reason, "process exited 0")
        self.assertFalse(session.temp_dir.exists())

    def test_process_abort_wait_timeout_and_signal(self):
        provider = ProcessProvider({"test": True})
        run = {
            "provider": "process",
            "target": {
                "command": sys.executable,
                "args": ["-c", "import time; time.sleep(30)"],
                "stop_grace_s": 0.2,
            },
        }
        session = provider.open(run)
        ctx = context(self.root, session=session)
        with self.assertRaises(ActionError) as caught:
            self.registry.invoke(ctx, "process.wait", {"timeout_s": 0.05})
        self.assertEqual(caught.exception.category, "timeout")
        self.registry.invoke(ctx, "process.signal", {"signal": "TERM"})
        code = self.registry.invoke(ctx, "process.wait", {"timeout_s": 5})
        self.assertIsNotNone(code["exit_code"])
        self.assertTrue(provider.close(session).clean)

        session = provider.open(run)
        provider.abort(session, "timeout exceeded")
        closed = provider.close(session)
        self.assertTrue(closed.clean)
        self.assertIn("exit", closed.reason)

    def test_capture_failure_redacts_and_truncates_log(self):
        provider = ProcessProvider()
        run = {
            "provider": "process",
            "target": {
                "command": sys.executable,
                "args": ["-c", "print('x' * 200); print('password=SEKRET42'); raise SystemExit(2)"],
            },
        }
        session = provider.open(run)
        self.registry.invoke(context(self.root, session=session), "process.wait", {"timeout_s": 5})
        artifacts = self.root / "artifacts"
        captured = provider.capture_failure(
            session,
            SimpleNamespace(artifacts=artifacts, redactor=Redactor(), max_log_bytes=96),
        )
        raw = (artifacts / "failure.log").read_bytes()
        text = raw.decode("utf-8")
        provider.close(session)
        self.assertEqual(captured["log"], "failure.log")
        self.assertEqual(captured["returncode"], 2)
        self.assertLessEqual(len(raw), 96)
        self.assertNotIn("SEKRET42", text)
        self.assertIn("[REDACTED]", text)

    def test_invalid_targets_are_rejected(self):
        provider = ProcessProvider()
        for target in ({}, {"command": "x", "typo": 1}, {"command": []}, {"command": "x", "args": [1]}):
            with self.assertRaises(ActionError) as caught:
                provider.setup({"target": target})
            self.assertEqual(caught.exception.category, "infrastructure", target)

    def test_process_actions_need_the_process_session(self):
        with self.assertRaises(ActionError) as caught:
            self.registry.invoke(context(self.root, session=object()), "process.wait", {})
        self.assertEqual(caught.exception.category, "environment")


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/ok":
            body = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/status/404":
            body = b"missing"
            self.send_response(404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"plain")

    def log_message(self, _format, *args):
        pass


class HttpActionTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.cleanup)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.registry = create_registry()

    def cleanup(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_request_and_status_assertions(self):
        ctx = context()
        result = self.registry.invoke(ctx, "http.request", {"url": self.base + "/ok"})
        self.assertEqual(result["status"], 200)
        self.assertEqual(result["json"], {"ok": True})
        self.assertIn("content-type", result["headers"])
        asserted = self.registry.invoke(ctx, "http.assert_status", {
            "url": self.base + "/ok", "status": [200, 201],
        })
        self.assertEqual(asserted["expected"], [200, 201])
        missing = self.registry.invoke(ctx, "http.request", {"url": self.base + "/status/404"})
        self.assertEqual(missing["status"], 404)
        self.assertEqual(missing["body"], "missing")
        with self.assertRaises(AssertionFailure):
            self.registry.invoke(ctx, "http.assert_status", {"url": self.base + "/status/404", "status": 200})
        plain = self.registry.invoke(ctx, "http.request", {"url": self.base + "/text"})
        self.assertEqual(plain["body"], "plain")
        self.assertIsNone(plain["json"])

    def test_network_error_is_environment(self):
        with self.assertRaises(ActionError) as caught:
            self.registry.invoke(context(), "http.request", {"url": "http://127.0.0.1:1/"})
        self.assertEqual(caught.exception.category, "environment")


class OtherContribActionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.registry = create_registry()

    def test_time_and_log_actions(self):
        ctx = context()
        slept = self.registry.invoke(ctx, "time.sleep", {"seconds": 0.01})
        self.assertEqual(slept["seconds"], 0.01)
        now = self.registry.invoke(ctx, "time.now", {})
        self.assertIsInstance(now["unix"], float)
        self.assertTrue(now["iso"].endswith("+00:00"))

        log = self.root / "app.log"
        log.write_text("ready\nWARN one\nERROR boom\nwarn two\n", encoding="utf-8")
        count = self.registry.invoke(ctx, "log.count", {"path": str(log), "pattern": "warn", "ignore_case": True})
        self.assertEqual(count["count"], 2)
        regex = self.registry.invoke(ctx, "log.count", {"path": str(log), "pattern": r"ERROR\s+\w+", "regex": True})
        self.assertEqual(regex["count"], 1)
        self.registry.invoke(ctx, "log.assert_contains", {"path": str(log), "pattern": "boom"})
        with self.assertRaises(AssertionFailure):
            self.registry.invoke(ctx, "log.assert_contains", {"path": str(log), "pattern": "absent"})
        tail = self.registry.invoke(ctx, "log.tail", {"path": str(log), "lines": 2})
        self.assertEqual(tail["lines"], ["ERROR boom", "warn two"])

    def test_image_assert_baseline_png(self):
        ctx = context(self.root / "artifacts")
        black = self.root / "black.png"
        black.write_bytes(_png_gray(4, 3, bytes(12)))
        patched = self.root / "patched.png"
        pixels = bytearray(12)
        pixels[0] = 255
        patched.write_bytes(_png_gray(4, 3, bytes(pixels)))
        same = self.registry.invoke(ctx, "image.assert_baseline", {
            "actual": str(black), "baseline": str(black),
        })
        self.assertEqual(same["changed"], 0)
        with self.assertRaises(AssertionFailure):
            self.registry.invoke(ctx, "image.assert_baseline", {
                "actual": str(patched), "baseline": str(black),
            })
        tolerated = self.registry.invoke(ctx, "image.assert_baseline", {
            "actual": str(patched), "baseline": str(black),
            "max_ratio": 0.5, "max_delta": 300, "heatmap": "heat.png",
        })
        self.assertGreater(tolerated["ratio"], 0)
        self.assertTrue((self.root / "artifacts" / "heat.png").is_file())
        with self.assertRaises(ActionError) as caught:
            self.registry.invoke(ctx, "image.assert_baseline", {
                "actual": str(self.root / "missing.png"), "baseline": str(black),
            })
        self.assertEqual(caught.exception.category, "environment")


class ContribCliTests(unittest.TestCase):
    def test_process_provider_and_actions_run_end_to_end(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "flows").mkdir()
            (root / "process.provider.json").write_text(
                (CONTRIB / "process.provider.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (root / "actions.json").write_text(
                json.dumps(create_registry().snapshot(), indent=2), encoding="utf-8"
            )
            workspace = root / "workspace.json"
            workspace.write_text(json.dumps({
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "actions": [{
                    "manifest": "actions.json",
                    "module": "flowwright.contrib.registry",
                    "factory": "create_registry",
                }],
                "providers": [{
                    "id": "process",
                    "descriptor": "process.provider.json",
                    "module": "flowwright.contrib.process_provider",
                    "factory": "create_provider",
                }],
                "artifact_root": "artifacts",
            }), encoding="utf-8")
            flow = root / "flows" / "process.flow.json"
            flow.write_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "process.smoke",
                "run": {
                    "provider": "process",
                    "target": {
                        "command": sys.executable,
                        "args": ["-c", "print('started'); raise SystemExit(0)"],
                    },
                },
                "steps": [
                    {"call": "process.log_contains", "args": {"pattern": "started", "timeout_s": 5}},
                    {
                        "call": "process.wait",
                        "args": {"timeout_s": 5},
                        "bind": "done",
                        "assert": {"value": "${done.exit_code}", "eq": 0},
                    },
                ],
            }), encoding="utf-8")
            code, out, err = invoke(["run", "process.smoke", "--workspace", str(workspace)])
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload["status"], "passed")
            outcome = json.loads(
                (Path(payload["artifacts"]) / "outcome.json").read_text(encoding="utf-8")
            )
            self.assertEqual(outcome["close"]["clean"], True)


if __name__ == "__main__":
    unittest.main()
