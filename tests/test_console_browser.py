"""Real-browser smoke tests for the Flowwright console UI.

These tests start the real console server, open deep links in a locally installed
Chromium/Chrome/Edge in headless mode, and assert on the rendered DOM. They skip when
no browser binary is available so the pure-Python suite still runs everywhere.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from flowwright.workspace import load_workspace
from tests.test_console import PNG, get_json, post_json, running, write_json


def _candidates() -> list[str]:
    configured = os.environ.get("FLOWWRIGHT_BROWSER")
    if configured:
        return [configured]
    if os.name == "nt":
        roots = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        relative = [
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
            r"Chromium\Application\chrome.exe",
        ]
        return [os.path.join(root, item) for root in roots if root for item in relative]
    if os.uname().sysname == "Darwin":  # pragma: no cover - platform specific
        return [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ]
    names = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")
    found = [shutil.which(name) for name in names]
    return [item for item in found if item]


def find_browser() -> str | None:
    for candidate in _candidates():
        if candidate and Path(candidate).is_file():
            return candidate
    return None


BROWSER = find_browser()
NPM = shutil.which("npm")
WEB_ROOT = Path(__file__).resolve().parents[1] / "web"


def build_web() -> None:
    if not NPM:
        return
    completed = subprocess.run(
        [NPM, "run", "build"],
        cwd=str(WEB_ROOT),
        capture_output=True,
        timeout=180,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(f"web build failed:\n{completed.stdout}\n{completed.stderr}")


@unittest.skipUnless(BROWSER, "no Chromium/Chrome/Edge binary found for console UI smoke tests")
class ConsoleBrowserSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._profile = tempfile.mkdtemp(prefix="flowwright-console-profile-")
        build_web()

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls._profile, ignore_errors=True)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        write_json(self.root / "actions.json", {
            "schema": "flowwright.actions/v1",
            "registry_version": "browser-smoke-1",
            "actions": [{
                "name": "test.read",
                "description": {
                    "zh-CN": "按路径读取测试夹具值。",
                    "en": "Read a fixture value by path.",
                },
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
            "title": {"zh-CN": "控制台根流程", "en": "Console root"},
            "description": {
                "zh-CN": "没有命名 context 的浏览器冒烟 Flow。",
                "en": "Browser smoke Flow without named contexts.",
            },
            "run": {"provider": "fake", "requirements": ["fake"]},
            "steps": [{
                "id": "read",
                "description": {
                    "zh-CN": "通过控制台夹具读取一个标记",
                    "en": "Read a marker through the console fixture",
                },
                "call": "test.read",
                "args": {"path": "a"},
                "assert": {
                    "value": "${true}",
                    "eq": True,
                    "message": "English assert fallback",
                },
            }],
        })
        write_json(self.root / "flows" / "live.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "console.live",
            "title": {"zh-CN": "实时进度演示", "en": "Live progress demo"},
            "run": {"provider": "fake"},
            "steps": [{
                "description": {
                    "zh-CN": "复用子 Flow 执行等待步骤",
                    "en": "Run the reused child Flow",
                },
                "call_flow": "console.live.child",
            }],
        })
        write_json(self.root / "flows" / "live-child.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "console.live.child",
            "title": {"zh-CN": "实时子 Flow", "en": "Live child Flow"},
            "steps": [{
                "description": {
                    "zh-CN": "子 Flow 内等待以观察实时进度",
                    "en": "Sleep inside the reused child Flow",
                },
                "call": "fake.sleep",
                "args": {"seconds": 20.0},
            }],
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
            "close": {"clean": True, "reason": "", "notes": ""},
        })
        trace_lines = [
            {"kind": "flow.start", "flow_id": "console.root", "status": "ok", "pointer": "", "time_unix_nano": 1_000_000_000},
            {"kind": "step.start", "flow_id": "console.root", "status": "ok", "pointer": "/steps/0", "time_unix_nano": 1_100_000_000},
            {"kind": "action", "flow_id": "console.root", "status": "ok", "pointer": "/steps/0", "action": "test.read", "detail": {"args": {"path": "a"}}, "time_unix_nano": 1_150_000_000},
            {"kind": "action.result", "flow_id": "console.root", "status": "ok", "pointer": "/steps/0", "action": "test.read", "detail": {"result": {"ok": True}}, "time_unix_nano": 1_200_000_000},
            {"kind": "step.end", "flow_id": "console.root", "status": "ok", "pointer": "/steps/0", "time_unix_nano": 1_300_000_000},
            {"kind": "flow.end", "flow_id": "console.root", "status": "passed", "pointer": "", "time_unix_nano": 2_000_000_000},
        ]
        (evidence / "run-1" / "trace.jsonl").write_text(
            "".join(json.dumps(item) + "\n" for item in trace_lines),
            encoding="utf-8",
        )
        (evidence / "run-1" / "shots").mkdir(parents=True)
        (evidence / "run-1" / "shots" / "viewport.png").write_bytes(PNG)
        write_json(evidence / "run-2" / "manifest.json", {
            "schema": "flowwright.manifest/v1",
            "flow_id": "console.root",
            "provider": "fake",
            "flow_hash": "d" * 64,
            "registry_hash": "e" * 64,
            "status": "failed",
            "exit_code": 1,
        })
        write_json(evidence / "run-2" / "outcome.json", {
            "schema": "flowwright.outcome/v1",
            "flow_id": "console.root",
            "status": "failed",
            "exit_code": 1,
            "error": "assert failed",
            "error_category": "assertion",
            "flow_hash": "d" * 64,
            "registry_hash": "e" * 64,
            "close": {"clean": False, "reason": "failed", "notes": ""},
        })
        (evidence / "run-2" / "trace.jsonl").write_text(
            "".join(json.dumps(item) + "\n" for item in [
                {"kind": "flow.start", "flow_id": "console.root", "status": "ok", "pointer": "", "time_unix_nano": 1_000_000_000},
                {"kind": "flow.end", "flow_id": "console.root", "status": "failed", "pointer": "", "time_unix_nano": 2_000_000_000},
            ]),
            encoding="utf-8",
        )
        write_json(evidence / "matrix-1" / "summary.json", {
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
                "duration_s": 0.5,
                "artifacts": None,
            }],
            "totals": {"cells": 1, "passed": 0, "failed": 1, "error": 0, "flaky": 0},
            "exit_code": 1,
        })
        write_json(evidence / "suite-smoke" / "summary.json", {
            "schema": "flowwright.suite-summary/v1",
            "suite": {"id": "smoke", "title": "Smoke", "tags": ["quick"]},
            "flows": ["console.root"],
            "entries": [{
                "id": "console.root",
                "role": "flow",
                "status": "quarantined",
                "exit_code": 0,
                "flow_status": "failed",
                "modifier": "quarantine",
                "reason": "quarantined failure",
                "error": "assert broke",
                "error_category": "assertion",
                "duration_s": 1.25,
                "soft_failures": ["soft one"],
            }],
            "totals": {"entries": 1, "passed": 0, "failed": 0, "quarantined": 1},
            "exit_code": 0,
        })
        write_json(self.root / "workspace.json", {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "actions": [{"manifest": "actions.json"}],
            "artifact_root": "evidence",
        })
        write_json(self.root / "suites" / "smoke.suite.json", {
            "schema": "flowwright.suite/v1",
            "id": "console.smoke",
            "flows": ["console.root"],
        })
        self.workspace = load_workspace(self.root / "workspace.json")

    def dump(self, base: str, query: str = "", entry: str = "/") -> str:
        url = f"{base}{entry}{query}"
        profile = os.path.join(self._profile, f"run-{int(time.time() * 1000)}")
        arguments = [
            BROWSER,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            f"--user-data-dir={profile}",
            "--virtual-time-budget=6000",
            "--dump-dom",
            url,
        ]
        completed = subprocess.run(
            arguments, capture_output=True, timeout=90, check=False
        )
        if completed.returncode != 0:
            arguments[1] = "--headless"
            completed = subprocess.run(
                arguments, capture_output=True, timeout=90, check=False
            )
        self.assertEqual(
            completed.returncode,
            0,
            completed.stderr.decode("utf-8", "replace")[-2000:],
        )
        shutil.rmtree(profile, ignore_errors=True)
        document = completed.stdout.decode("utf-8", "replace")
        self.assertNotIn("Console UI error", document)
        self.assertNotIn("for is not iterable", document)
        self.assertNotIn("data-console-error", document)
        return document


    def test_explore_default_view_renders(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?lang=en")
        self.assertIn("Explore flows", document)
        self.assertIn("Flow tree", document)






    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_shell_renders_and_reads_overview(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?lang=en", entry="/")
            zh_document = self.dump(base, "?view=actions&lang=zh", entry="/")
        self.assertIn("Flowwright Console", document)
        self.assertIn('id="nav"', document)
        self.assertIn('id="theme-toggle"', document)
        self.assertIn('id="lang-toggle"', document)
        self.assertIn("Explore", document)
        self.assertIn("Run", document)
        self.assertIn("Instances", document)
        self.assertIn("History", document)
        self.assertIn("Actions", document)
        self.assertIn(str(self.root), document)
        self.assertIn("探索", zh_document)
        self.assertIn("动作", zh_document)
        self.assertIn("Action 注册表", zh_document)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_run_detail_shows_trace_tree_and_files(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?run=run-1&lang=en", entry="/")
        self.assertIn("Duration", document)
        self.assertIn("1.0 s", document)
        self.assertIn("OTel / Trace", document)
        self.assertIn("trace-tree", document)
        self.assertIn("trace-node", document)
        self.assertIn("/steps/0", document)
        self.assertIn("test.read", document)
        self.assertIn("trace-event", document)
        self.assertIn("Expand all", document)
        self.assertIn("Collapse all", document)
        self.assertIn("trace-shot", document)
        self.assertIn("Viewport after step", document)
        self.assertIn("/api/runs/run-1/file/shots/viewport.png", document)
        self.assertIn("/steps/0/screenshot", document)
        self.assertIn("Open screenshot Viewport after step", document)
        self.assertIn("file-grid", document)
        self.assertIn('data-files-view="grid"', document)
        self.assertIn('data-files-view="list"', document)
        self.assertIn("file-view-toggle", document)
        self.assertNotIn("screenshot-grid", document)
        self.assertNotIn("screenshot-card", document)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_run_selection_only_lists_runnable_flows(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?view=run&lang=en", entry="/")
        self.assertIn("Run a batch", document)
        self.assertIn("Select Flows", document)
        self.assertIn("Batch queue", document)
        self.assertIn("Start batch", document)
        self.assertIn("console.root", document)
        self.assertIn("console.live", document)
        self.assertNotIn("console.live.child", document)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_live_execution_shows_progress(self):
        with running(self.root / "workspace.json") as base:
            status, payload = post_json(base + "/api/executions", {"flows": ["console.live"]})
            self.assertEqual(status, 202)
            job_id = payload["execution"]["id"]
            observed = None
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                detail = get_json(base + f"/api/executions/{job_id}")
                item = detail["execution"]["items"][0]
                progress = item.get("progress")
                current = progress.get("current") if progress else None
                if current and current.get("pointer") == "/flows/console.live.child/steps/0":
                    observed = progress
                    break
                time.sleep(0.1)
            self.assertIsNotNone(observed, "live execution did not reach the nested child step")
            document = self.dump(base, "?view=run&lang=en", entry="/")
            post_json(base + f"/api/executions/{job_id}/cancel", {})
        self.assertIn("Live execution", document)
        self.assertIn("Live progress demo", document)
        self.assertIn("Call path", document)
        self.assertIn("Called flow", document)
        self.assertIn("Live child Flow", document)
        self.assertIn("Phase", document)
        self.assertIn("running steps", document)
        self.assertIn("Sleep inside the reused child Flow", document)
        self.assertIn("Step timeline", document)
        self.assertIn("Flows in this run", document)
        self.assertIn("Recent events", document)
        self.assertIn("call_flow.start", document)
        self.assertIn("/flows/console.live.child/steps/0", document)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_explore_deep_link_renders_flow_preview(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?flow=console.root&lang=en", entry="/")
        self.assertIn('class="preview-pane"', document)
        self.assertIn("Console root", document)
        self.assertIn("Browser smoke Flow without named contexts.", document)
        self.assertIn("Read a marker through the console fixture", document)
        self.assertIn("Flow graph", document)
        self.assertNotIn("fatal-error", document)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_explore_distinguishes_runnable_and_reusable_flows(self):
        with running(self.root / "workspace.json") as base:
            en_document = self.dump(base, "?lang=en", entry="/")
            zh_document = self.dump(base, "?lang=zh", entry="/")
        self.assertIn("Explore flows", en_document)
        self.assertIn("Flow tree", en_document)
        self.assertIn("Runnable flows", en_document)
        self.assertIn("Reusable flows (not directly runnable)", en_document)
        self.assertIn("console.live.child", en_document)
        self.assertIn("Called by: console.live", en_document)
        self.assertNotIn('aria-label="Select console.live.child"', en_document)
        self.assertIn('aria-label="Select console.root"', en_document)
        self.assertIn("可运行 Flow", zh_document)
        self.assertIn("可复用 Flow（不能直接运行）", zh_document)
        self.assertIn("调用方：console.live", zh_document)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_explore_language_switch_and_graph_labels(self):
        with running(self.root / "workspace.json") as base:
            zh_flow = self.dump(base, "?flow=console.root&lang=zh", entry="/")
            en_flow = self.dump(base, "?flow=console.root&lang=en", entry="/")
        self.assertIn("控制台根流程", zh_flow)
        self.assertIn("没有命名 context 的浏览器冒烟 Flow。", zh_flow)
        self.assertRegex(zh_flow, r'<text class="label"[^>]*>通过控制台夹具读取一个标记</text>')
        self.assertNotRegex(zh_flow, r'<text class="label"[^>]*>English assert fallback</text>')
        self.assertIn('<p class="preview-desc">没有命名 context 的浏览器冒烟 Flow。</p>', zh_flow)
        self.assertIn("Console root", en_flow)
        self.assertRegex(en_flow, r'<text class="label"[^>]*>Read a marker through the console fixture</text>')
        self.assertIn('<p class="preview-desc">Browser smoke Flow without named contexts.</p>', en_flow)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_compare_view_shows_verdict_trace_and_files(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?view=compare&left=run-1&right=run-2&lang=en", entry="/")
        self.assertIn("Run comparison", document)
        self.assertIn("run-1 → run-2", document)
        self.assertIn("same flow", document)
        self.assertIn("flow hash changed", document)
        self.assertIn("registry changed", document)
        self.assertIn("Verdict and identity", document)
        self.assertIn("verdict changed", document)
        self.assertIn("assert failed", document)
        self.assertIn("Artifact files", document)
        self.assertIn("file set changed", document)
        self.assertIn("shots/viewport.png", document)
        self.assertIn("First event difference at index 1", document)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_history_tabs_and_cleanup_deep_link(self):
        with running(self.root / "workspace.json") as base:
            runs = self.dump(base, "?view=history&lang=en", entry="/")
            cleanup = self.dump(base, "?view=history&tab=cleanup&lang=en", entry="/")
            cleanup_zh = self.dump(base, "?view=history&tab=cleanup&lang=zh", entry="/")
        self.assertIn("Evidence runs and test plan summaries under artifact_root.", runs)
        self.assertIn("Runs", runs)
        self.assertIn("Test plan results", runs)
        self.assertIn("Cleanup", runs)
        self.assertIn("run-1", runs)
        self.assertIn("console.root", runs)
        self.assertIn("flow hash", runs.lower())
        self.assertIn("History cleanup", cleanup)
        self.assertIn("Cleanup rule", cleanup)
        self.assertIn("Artifact root", cleanup)
        self.assertIn('id="history-cleanup-days"', cleanup)
        self.assertIn('id="history-cleanup-keep"', cleanup)
        self.assertIn('id="history-cleanup-preview-btn"', cleanup)
        self.assertIn('data-cleanup-kind="run"', cleanup)
        self.assertIn("Preview cleanup", cleanup)
        self.assertIn("历史记录清理", cleanup_zh)
        self.assertIn("预览清理", cleanup_zh)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_history_plans_and_plan_details(self):
        with running(self.root / "workspace.json") as base:
            plans = self.dump(base, "?view=history&tab=plans&lang=en", entry="/")
            matrix = self.dump(base, "?view=matrix&plan=matrix-1&lang=en", entry="/")
            suite = self.dump(base, "?plan=suite-smoke&lang=en", entry="/")
            matrix_zh = self.dump(base, "?view=matrix&plan=matrix-1&lang=zh", entry="/")
        self.assertIn("Test plan results", plans)
        self.assertIn("c" * 16, plans)
        self.assertIn("suite-smoke", plans)
        self.assertIn("legacy matrix", plans)
        self.assertIn("Test plan (suite)", plans)
        self.assertIn("Cells", matrix)
        self.assertIn("console.root#0", matrix)
        self.assertIn("assert broke", matrix)
        self.assertIn("assertion", matrix)
        self.assertIn("Legacy matrix summary JSON", matrix)
        self.assertIn("Test plan result (legacy matrix)", matrix)
        self.assertIn("Test plan result", suite)
        self.assertIn("suite-smoke", suite)
        self.assertIn("smoke", suite)
        self.assertIn("quarantined failure", suite)
        self.assertIn("1.25 s", suite)
        self.assertIn("assert broke", suite)
        self.assertIn("Suite summary JSON", suite)
        self.assertIn("测试计划结果（旧 matrix）", matrix_zh)
        self.assertIn("旧 matrix 摘要 JSON", matrix_zh)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_actions_view_shows_localized_descriptions(self):
        with running(self.root / "workspace.json") as base:
            en = self.dump(base, "?view=actions&lang=en", entry="/")
            zh = self.dump(base, "?view=actions&lang=zh", entry="/")
        self.assertIn("Read a fixture value by path.", en)
        self.assertIn('class="action-desc"', en)
        self.assertNotIn("action-desc faint", en)
        self.assertIn('id="action-search"', en)
        self.assertIn("action-groups", en)
        self.assertIn("test.read", en)
        self.assertIn("required ", en)
        self.assertIn("1 registered", en)
        self.assertIn("按路径读取测试夹具值。", zh)
        self.assertNotIn("Read a fixture value by path.", zh)
        self.assertIn("按名称、参数、effect 或 provider 过滤 Action", zh)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_instances_page_shows_provider_kinds_and_parsed_batch_owner(self):
        provider_source = """import json
from pathlib import Path


class InstanceProvider:
    def __init__(self, options=None):
        self.options = dict(options or {})
        self.path = Path(self.options["state_file"])

    def instances_snapshot(self):
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        return payload

    def instances_start(self, *, key=None, spec=None):
        return {"key": key or "fake:leased", "launched": True, "reused": False, "pid": 1}

    def instances_stop(self, key, *, force=False):
        return {"key": key, "stopped": True, "detached": False, "ownership": "owned"}

    def instances_sweep(self):
        return {"stopped_count": 0, "stopped": []}


    def create_provider(options=None):
        return InstanceProvider(options)
"""
        provider_source = provider_source.replace("\n\n    def create_provider", "\n\ndef create_provider")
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
            }, {
                "id": "external-1",
                "key": "fake:external",
                "driver": "fake-editor-driver",
                "kind": "fake-editor",
                "ownership": "external",
                "state": "ready",
                "pid": 2222,
                "alive": True,
                "registered": True,
                "endpoint": "http://127.0.0.1:9100",
                "port": 9100,
                "protocol": "agent_bridge_http",
                "lease_active": False,
                "lease_owner": None,
            }, {
                "id": "discovered:3333:9200",
                "key": "fake:discovered",
                "driver": "fake-editor-driver",
                "kind": "fake-editor",
                "ownership": "external",
                "state": "ready",
                "pid": 3333,
                "alive": True,
                "registered": False,
                "endpoint": "http://127.0.0.1:9200",
                "port": 9200,
                "protocol": "agent_bridge_http",
                "lease_active": False,
                "lease_owner": None,
                "adopt": {"key": "fake:discovered", "spec": {"mode": "editor", "allow_launch": False}},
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
            document = self.dump(base, "?view=instances&lang=en", entry="/")
        self.assertIn("Fake Editor", document)
        self.assertIn("fake-editor-driver", document)
        self.assertIn("fake:leased", document)
        self.assertIn("console:pid=4321:job=batch-1:flow=2/5:fake.flow", document)
        self.assertIn("console · job batch-1 · flow 2/5 · fake.flow · pid 4321", document)
        self.assertIn("Launch instance", document)
        self.assertIn("fake:external", document)
        self.assertIn("fake:discovered", document)
        self.assertIn("Adopt", document)
        self.assertIn("Detach", document)
        self.assertIn("Stop", document)

    @unittest.skipUnless(NPM, "npm is required to build the React frontend")
    def test_instances_page_reads_registry_and_owner(self):
        now = time.time()
        write_json(self.root / ".flowwright" / "hosts" / "hosts.json", {
            "schema": "flowwright.hosts/v1",
            "records": {
                "ue-editor:demo": {
                    "id": "demo-host",
                    "key": "ue-editor:demo",
                    "provider": "ghosttown",
                    "fingerprint": "fp",
                    "state": "ready",
                    "pid": 4242,
                    "data": {"endpoint": "http://127.0.0.1:8731"},
                    "ownership": "owned",
                    "created_at": now - 10,
                    "last_used_at": now - 1,
                    "idle_ttl_s": 600,
                    "lease_owner": "worker-1",
                    "lease_token": "tok",
                    "lease_expires_at": now + 120,
                },
            },
        })
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?view=instances&lang=en", entry="/")
            zh = self.dump(base, "?view=instances&lang=zh", entry="/")
        self.assertIn("Instances", document)
        self.assertIn("Registered &amp; discovered instances", document)
        self.assertIn("ue-editor:demo", document)
        self.assertIn("ghosttown", document)
        self.assertIn("4242", document)
        self.assertIn("worker-1", document)
        self.assertIn("lease active", document)
        self.assertIn("No instance kinds support launch in this workspace.", document)
        self.assertNotIn("tok\"", document)
        self.assertIn("已注册与发现的实例", zh)
        self.assertIn("回收空闲", zh)


if __name__ == "__main__":
    unittest.main()
