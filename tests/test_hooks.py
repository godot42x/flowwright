from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from flowwright.fmt import format_text
from flowwright.hooks import check_staged_flow_descriptions, staged_flow_paths

from .test_cli import invoke


def git(root: Path, *arguments: str) -> bytes:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    completed = subprocess.run(
        ["git", *arguments],
        cwd=root,
        capture_output=True,
        check=True,
        env=env,
    )
    return completed.stdout


def write_flow(path: Path, document: dict, source_format: str = "json") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_text(json.dumps(document), source_format), encoding="utf-8")


def make_repo(root: Path) -> None:
    (root / "actions.json").write_text(json.dumps({
        "schema": "flowwright.actions/v1",
        "registry_version": "hook-1",
        "actions": [{
            "name": "hook.wait",
            "description": "Wait for the staged-flow hook fixture.",
            "args": {"type": "object"},
            "effects": ["read"],
            "danger": "none",
        }],
    }), encoding="utf-8")
    (root / "flowwright.workspace.json").write_text(json.dumps({
        "schema": "flowwright.workspace/v1",
        "roots": ["flows"],
        "actions": [{"manifest": "actions.json"}],
    }), encoding="utf-8")
    write_flow(root / "flows" / "legacy.flow.json", {
        "schema": "flowwright.flow/v1",
        "id": "hook.legacy",
        "steps": [{"call": "hook.wait", "args": {}}],
    })
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    git(root, "add", "-A")
    git(root, "commit", "--no-verify", "-q", "-m", "base")


class StagedFlowHookTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        make_repo(self.root)

    def test_untouched_or_out_of_root_staged_flows_are_ignored(self):
        self.assertEqual(check_staged_flow_descriptions(root=self.root), (0, []))
        outside = self.root / "outside" / "other.flow.json"
        write_flow(outside, {
            "schema": "flowwright.flow/v1",
            "id": "hook.outside",
            "steps": [{"call": "hook.wait", "args": {}}],
        })
        git(self.root, "add", "outside/other.flow.json")
        self.assertEqual(staged_flow_paths(self.root), ["outside/other.flow.json"])
        self.assertEqual(check_staged_flow_descriptions(root=self.root), (0, []))

    def test_edited_flow_uses_staged_blob_and_requires_descriptions(self):
        legacy = self.root / "flows" / "legacy.flow.json"
        document = {
            "schema": "flowwright.flow/v1",
            "id": "hook.legacy",
            "title": "edited",
            "steps": [{"call": "hook.wait", "args": {}}],
        }
        write_flow(legacy, document)
        git(self.root, "add", "flows/legacy.flow.json")
        document["steps"][0]["description"] = "Wait in worktree but not in the index"
        write_flow(legacy, document)
        checked, findings = check_staged_flow_descriptions(root=self.root)
        self.assertEqual(checked, 1)
        self.assertIn("FLOW-035", {finding.code for finding in findings})

        git(self.root, "add", "flows/legacy.flow.json")
        checked, findings = check_staged_flow_descriptions(root=self.root)
        self.assertEqual(checked, 1)
        self.assertEqual(findings, [])

    def test_hook_reports_undescribed_actions_used_by_staged_flow(self):
        (self.root / "actions.json").write_text(json.dumps({
            "schema": "flowwright.actions/v1",
            "registry_version": "hook-1",
            "actions": [{
                "name": "hook.wait",
                "args": {"type": "object"},
                "effects": ["read"],
                "danger": "none",
            }],
        }), encoding="utf-8")
        legacy = self.root / "flows" / "legacy.flow.json"
        write_flow(legacy, {
            "schema": "flowwright.flow/v1",
            "id": "hook.legacy",
            "steps": [{"description": "Wait in the hook fixture", "call": "hook.wait", "args": {}}],
        })
        git(self.root, "add", "flows/legacy.flow.json")
        checked, findings = check_staged_flow_descriptions(root=self.root)
        self.assertEqual(checked, 1)
        self.assertIn("FLOW-046", {finding.code for finding in findings})

    def test_cli_reports_yaml_new_flow_and_missing_workspace(self):
        yaml_flow = self.root / "flows" / "new.flow.yaml"
        write_flow(yaml_flow, {
            "schema": "flowwright.flow/v1",
            "id": "hook.new",
            "steps": [{"call": "hook.wait", "args": {}}],
        }, "yaml")
        git(self.root, "add", "flows/new.flow.yaml")
        code, out, err = invoke(
            ["lint", "--staged", "--workspace", "flowwright.workspace.json"],
            cwd=self.root,
        )
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("FLOW-035", err)
        self.assertIn("needs a description", err)

        yaml_flow.write_text(format_text(json.dumps({
            "schema": "flowwright.flow/v1",
            "id": "hook.new",
            "steps": [{
                "call": "hook.wait",
                "args": {},
                "description": "Wait for the hook result",
            }],
        }), "yaml"), encoding="utf-8")
        git(self.root, "add", "flows/new.flow.yaml")
        code, out, err = invoke(
            ["lint", "--staged", "--workspace", "flowwright.workspace.json"],
            cwd=self.root,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("1 staged workspace Flow(s) lint clean", out)

        code, _out, err = invoke(
            ["lint", "--staged", "--workspace", "missing.workspace.json"],
            cwd=self.root,
        )
        self.assertEqual(code, 2)
        self.assertIn("workspace file not found", err)

    def test_pure_rename_is_skipped(self):
        git(self.root, "mv", "flows/legacy.flow.json", "flows/renamed.flow.json")
        self.assertEqual(staged_flow_paths(self.root), [])
        self.assertEqual(check_staged_flow_descriptions(root=self.root), (0, []))

    def test_staged_flow_enforces_workspace_localization_policy(self):
        (self.root / "actions.json").write_text(json.dumps({
            "schema": "flowwright.actions/v1",
            "registry_version": "hook-1",
            "actions": [{
                "name": "hook.wait",
                "description": {"zh-CN": "等待", "en": "Wait"},
                "args": {"type": "object"},
                "effects": ["read"],
                "danger": "none",
            }],
        }), encoding="utf-8")
        (self.root / "flowwright.workspace.json").write_text(json.dumps({
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "actions": [{"manifest": "actions.json"}],
            "localization": {"required_locales": ["zh-CN", "en"]},
        }), encoding="utf-8")
        flow = self.root / "flows" / "localized.flow.json"
        document = {
            "schema": "flowwright.flow/v1",
            "id": "hook.localized",
            "title": {"zh-CN": "本地化", "en": "Localized"},
            "description": {"zh-CN": "本地化流程", "en": "Localized flow"},
            "steps": [{
                "description": "English step",
                "call": "hook.wait",
                "args": {},
            }],
        }
        write_flow(flow, document)
        git(self.root, "add", "flows/localized.flow.json")
        checked, findings = check_staged_flow_descriptions(root=self.root)
        self.assertEqual(checked, 1)
        self.assertEqual([finding.code for finding in findings], ["FLOW-047"])
        self.assertEqual(findings[0].pointer, "/steps/0/description")

        document["steps"][0]["description"] = {"zh-CN": "等待步骤", "en": "Wait step"}
        write_flow(flow, document)
        git(self.root, "add", "flows/localized.flow.json")
        self.assertEqual(check_staged_flow_descriptions(root=self.root), (1, []))


if __name__ == "__main__":
    unittest.main()
