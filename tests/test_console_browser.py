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


@unittest.skipUnless(BROWSER, "no Chromium/Chrome/Edge binary found for console UI smoke tests")
class ConsoleBrowserSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._profile = tempfile.mkdtemp(prefix="flowwright-console-profile-")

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
        (evidence / "run-1" / "trace.jsonl").write_text(
            json.dumps({"kind": "flow.start", "flow_id": "console.root", "status": "ok"}) + "\n",
            encoding="utf-8",
        )
        (evidence / "run-1" / "shots").mkdir(parents=True)
        (evidence / "run-1" / "shots" / "viewport.png").write_bytes(PNG)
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

    def dump(self, base: str, query: str = "") -> str:
        url = f"{base}/{query}"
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

    def test_explore_deep_link_renders_flow_preview(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?flow=console.root&lang=en")
        self.assertIn('class="preview-pane"', document)
        self.assertIn("Console root", document)
        self.assertIn("Browser smoke Flow without named contexts.", document)
        self.assertIn("Read a marker through the console fixture", document)
        self.assertIn("Flow graph", document)
        self.assertNotIn("fatal-error", document)

    def test_explore_default_view_renders(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?lang=en")
        self.assertIn("Explore flows", document)
        self.assertIn("Flow tree", document)

    def test_description_language_switch(self):
        with running(self.root / "workspace.json") as base:
            zh_flow = self.dump(base, "?flow=console.root&lang=zh")
            en_flow = self.dump(base, "?flow=console.root&lang=en")
            zh_actions = self.dump(base, "?view=actions&lang=zh")
            en_actions = self.dump(base, "?view=actions&lang=en")
        self.assertIn("控制台根流程", zh_flow)
        self.assertIn("没有命名 context 的浏览器冒烟 Flow。", zh_flow)
        self.assertIn("通过控制台夹具读取一个标记", zh_flow)
        self.assertIn('<p class="preview-desc">没有命名 context 的浏览器冒烟 Flow。</p>', zh_flow)
        self.assertIn("Console root", en_flow)
        self.assertIn("Browser smoke Flow without named contexts.", en_flow)
        self.assertIn("Read a marker through the console fixture", en_flow)
        self.assertIn('<p class="preview-desc">Browser smoke Flow without named contexts.</p>', en_flow)
        self.assertIn("按路径读取测试夹具值。", zh_actions)
        self.assertNotIn("Read a fixture value by path.", zh_actions)
        self.assertIn("Read a fixture value by path.", en_actions)
        self.assertNotIn("按路径读取测试夹具值。", en_actions)

    def test_history_run_detail_shows_step_screenshots(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?run=run-1&lang=en")
        self.assertIn("Screenshots", document)
        self.assertIn("screenshot-grid", document)
        self.assertIn("Viewport after step", document)
        self.assertIn("/api/runs/run-1/file/shots/viewport.png", document)
        self.assertIn("/steps/0/screenshot", document)

    def test_actions_page_shows_descriptions(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?view=actions&lang=en")
        self.assertIn("Read a fixture value by path.", document)
        self.assertIn('class="action-desc"', document)
        self.assertNotIn("action-desc faint", document)

    def test_history_cleanup_tab_renders_controls(self):
        with running(self.root / "workspace.json") as base:
            document = self.dump(base, "?view=history&tab=cleanup&lang=en")
        self.assertIn("History cleanup", document)
        self.assertIn('id="history-cleanup-days"', document)
        self.assertIn('id="history-cleanup-keep"', document)
        self.assertIn('id="history-cleanup-preview-btn"', document)
        self.assertIn("Preview cleanup", document)
        self.assertIn("Cleanup rule", document)


if __name__ == "__main__":
    unittest.main()
