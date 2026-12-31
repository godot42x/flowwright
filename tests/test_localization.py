from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from flowwright import schema
from flowwright.errors import ConfigurationError
from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.localization import (
    LOCALIZATION_SCHEMA,
    LocalizationPolicy,
    flow_localization_findings,
    is_locale_tag,
    localization_report,
    normalize_locale,
)
from flowwright.workspace import load_localization_policy, load_workspace

from .test_cli import invoke


def localized(english: str, chinese: str) -> dict[str, str]:
    return {"zh-CN": chinese, "en": english}


def write_canonical(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_text(json.dumps(document)), encoding="utf-8")


def action_manifest(actions: list[dict]) -> dict:
    return {"schema": "flowwright.actions/v1", "registry_version": "loc-1", "actions": actions}


def action(name: str, description=None) -> dict:
    row = {
        "name": name,
        "args": {"type": "object"},
        "effects": ["read"],
        "danger": "none",
    }
    if description is not None:
        row["description"] = description
    return row


def bilingual_flow(flow_id: str = "loc.demo") -> dict:
    return {
        "schema": "flowwright.flow/v1",
        "id": flow_id,
        "title": localized("Localized flow", "本地化流程"),
        "description": localized("Runs localized steps", "运行本地化步骤"),
        "steps": [
            {
                "description": localized("Wait for the fixture", "等待夹具"),
                "call": "loc.wait",
                "args": {},
            }
        ],
    }


def create_workspace(
    root: Path,
    *,
    localization: dict | None,
    flow: dict | None = None,
    suite: dict | None = None,
    actions: list[dict] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    manifest = root / "actions.json"
    manifest.write_text(
        json.dumps(action_manifest(actions or [action("loc.wait", localized("Wait", "等待"))])),
        encoding="utf-8",
    )
    if flow is not None:
        write_canonical(root / "flows" / "demo.flow.json", flow)
    if suite is not None:
        (root / "suites").mkdir(parents=True, exist_ok=True)
        (root / "suites" / "demo.suite.json").write_text(
            json.dumps(suite, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    document = {
        "schema": "flowwright.workspace/v1",
        "roots": ["flows"],
        "actions": [{"manifest": "actions.json"}],
    }
    if suite is not None:
        document["suites"] = ["suites/*.suite.json"]
    if localization is not None:
        document["localization"] = localization
    workspace = root / "workspace.json"
    workspace.write_text(json.dumps(document, indent=2), encoding="utf-8")
    return workspace


def bilingual_suite(suite_id: str = "loc.suite") -> dict:
    return {
        "schema": "flowwright.suite/v1",
        "id": suite_id,
        "title": localized("Localized suite", "本地化套件"),
        "description": localized("Runs localized flows", "运行本地化流程"),
        "flows": ["loc.demo"],
    }


class LocalizationPolicyTests(unittest.TestCase):
    def test_config_validation_and_locale_normalization(self):
        self.assertFalse(LocalizationPolicy.from_config(None).enabled)
        policy = LocalizationPolicy.from_config(
            {"required_locales": ["zh_CN", "en"]}
        )
        self.assertTrue(policy.enabled)
        self.assertEqual(policy.required_locales, ("zh_CN", "en"))
        self.assertTrue(is_locale_tag("zh-CN"))
        self.assertTrue(is_locale_tag("en"))
        self.assertFalse(is_locale_tag("e"))
        self.assertFalse(is_locale_tag("en!"))
        self.assertEqual(normalize_locale(" zh_CN "), "zh-cn")

        for config in (
            {},
            {"required_locales": []},
            {"required_locales": "en"},
            {"required_locales": ["en", "en"]},
            {"required_locales": ["en", "EN"]},
            {"required_locales": ["e"]},
            {"required_locales": [3]},
            {"required_locales": ["en"], "unknown": True},
            ["en"],
        ):
            with self.assertRaises(ValueError, msg=repr(config)):
                LocalizationPolicy.from_config(config)
        with self.assertRaises(ValueError):
            LocalizationPolicy.from_locales([])
        with self.assertRaises(ValueError):
            LocalizationPolicy.from_locales("en")

    def test_missing_requires_non_blank_entries_per_locale(self):
        policy = LocalizationPolicy.from_config(
            {"required_locales": ["zh-CN", "en"]}
        )
        self.assertEqual(policy.missing(localized("Hello", "你好")), [])
        self.assertEqual(policy.missing({"zh_CN": "你好", "EN": "Hello"}), [])
        self.assertEqual(policy.missing({"en": "Hello"}), ["zh-CN"])
        self.assertEqual(policy.missing({"zh-CN": " ", "en": "Hello"}), ["zh-CN"])
        self.assertEqual(policy.missing("plain English"), ["zh-CN", "en"])
        self.assertEqual(policy.missing(None), ["zh-CN", "en"])
        self.assertIsNone(policy.problem(localized("Hello", "你好"), label="title"))
        message = policy.problem({"en": "Hello"}, label="title")
        self.assertIsNotNone(message)
        self.assertIn("zh-CN", message)
        self.assertIn("localization.required_locales", message)


class LocalizationWorkspaceTests(unittest.TestCase):
    def test_schema_and_loader_accept_localization_policy(self):
        document = {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "localization": {"required_locales": ["zh-CN", "en"]},
        }
        self.assertEqual(schema.validate(document, "workspace"), [])
        for bad in (
            {"required_locales": []},
            {"required_locales": ["e"]},
            {"required_locales": "en"},
            {"required_locales": ["en"], "other": 1},
        ):
            invalid = dict(document)
            invalid["localization"] = bad
            self.assertTrue(schema.validate(invalid, "workspace"), msg=repr(bad))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = create_workspace(
                root,
                localization={"required_locales": ["zh-CN", "en"]},
                flow=bilingual_flow(),
            )
            loaded = load_workspace(workspace)
            self.assertEqual(loaded.localization_policy.required_locales, ("zh-CN", "en"))
            self.assertEqual(
                load_localization_policy(workspace).required_locales, ("zh-CN", "en")
            )
            self.assertFalse(
                load_workspace(
                    create_workspace(root / "plain", localization=None, flow=bilingual_flow())
                ).localization_policy.enabled
            )

    def test_loader_rejects_normalized_duplicate_or_unknown_locale_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = create_workspace(
                root,
                localization={"required_locales": ["zh-CN", "zh_cn"]},
                flow=bilingual_flow(),
            )
            with self.assertRaises(ConfigurationError) as caught:
                load_workspace(workspace)
            self.assertIn("localization", str(caught.exception))
            self.assertIn("duplicate required locale", str(caught.exception))


class LocalizationLintTests(unittest.TestCase):
    def lint(self, flow: dict, *, actions: list[dict] | None = None, policy=None, require=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        flow_path = root / "flows" / "demo.flow.json"
        write_canonical(flow_path, flow)
        return lint_files(
            [flow_path],
            roots=[root / "flows"],
            catalog=None,
            require_step_descriptions=require,
            localization_policy=policy
            or LocalizationPolicy.from_config({"required_locales": ["zh-CN", "en"]}),
        )

    def codes(self, findings) -> set[str]:
        return {finding.code for finding in findings}

    def test_bilingual_flow_and_branch_descriptions_pass(self):
        flow = bilingual_flow()
        flow["steps"].append({
            "description": localized("Branch", "分支"),
            "if": "${true}",
            "then": [{
                "description": localized("Nested step", "嵌套步骤"),
                "expect": {"value": "${true}", "eq": True},
            }],
        })
        flow["steps"].append({
            "description": localized("Parallel", "并行"),
            "parallel": {
                "branches": [{
                    "description": localized("Branch object", "分支对象"),
                    "steps": [{
                        "description": localized("Parallel step", "并行步骤"),
                        "expect": {"value": "${true}", "eq": True},
                    }],
                }],
            },
        })
        self.assertEqual(self.lint(flow), [])

    def test_missing_locale_reports_flow_047_with_pointers(self):
        flow = bilingual_flow()
        flow["title"] = "English only"
        flow["description"] = {"en": "English only"}
        flow["steps"][0]["description"] = {"en": "English only"}
        flow["steps"].append({
            "description": localized("Branch", "分支"),
            "parallel": {
                "branches": [{
                    "description": "English branch",
                    "steps": [{
                        "description": {"en": "Nested"},
                        "expect": {"value": "${true}", "eq": True},
                    }],
                }],
            },
        })
        findings = self.lint(flow)
        self.assertEqual(self.codes(findings), {"FLOW-047"})
        by_pointer = {finding.pointer: finding for finding in findings}
        self.assertEqual(
            set(by_pointer),
            {
                "/title",
                "/description",
                "/steps/0/description",
                "/steps/1/parallel/branches/0/description",
                "/steps/1/parallel/branches/0/steps/0/description",
            },
        )
        self.assertIn("zh-CN", by_pointer["/steps/0/description"].message)

    def test_policy_requires_flow_and_step_descriptions(self):
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "loc.bare",
            "steps": [{"expect": {"value": "${true}", "eq": True}}],
        }
        findings = self.lint(flow)
        self.assertEqual(self.codes(findings), {"FLOW-047"})
        self.assertEqual(
            {finding.pointer for finding in findings},
            {"/title", "/description", "/steps/0"},
        )
        findings = self.lint(flow, require=True)
        self.assertEqual(
            {(finding.code, finding.pointer) for finding in findings},
            {
                ("FLOW-047", "/title"),
                ("FLOW-047", "/description"),
                ("FLOW-035", "/steps/0"),
            },
        )

    def test_disabled_policy_keeps_plain_strings_valid(self):
        flow = bilingual_flow()
        flow["title"] = "English only"
        flow["description"] = "English only"
        flow["steps"][0]["description"] = "English only"
        self.assertEqual(self.lint(flow, policy=LocalizationPolicy()), [])

    def test_referenced_action_description_checked_under_policy(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        manifest = root / "actions.json"
        manifest.write_text(
            json.dumps(action_manifest([action("loc.wait", "English only")])),
            encoding="utf-8",
        )
        flow_path = root / "flows" / "demo.flow.json"
        write_canonical(flow_path, bilingual_flow())
        workspace = root / "workspace.json"
        workspace.write_text(json.dumps({
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "actions": [{"manifest": "actions.json"}],
            "localization": {"required_locales": ["zh-CN", "en"]},
        }), encoding="utf-8")
        loaded = load_workspace(workspace)
        findings = lint_files(
            [flow_path],
            roots=loaded.roots,
            catalog=loaded.catalog,
            localization_policy=loaded.localization_policy,
        )
        self.assertEqual(self.codes(findings), {"FLOW-047"})
        self.assertEqual(findings[0].pointer, "/steps/0/args")
        self.assertIn("loc.wait", findings[0].message)

        manifest.write_text(
            json.dumps(action_manifest([action("loc.wait", localized("Wait", "等待"))])),
            encoding="utf-8",
        )
        loaded = load_workspace(workspace)
        self.assertEqual(
            lint_files(
                [flow_path],
                roots=loaded.roots,
                catalog=loaded.catalog,
                localization_policy=loaded.localization_policy,
            ),
            [],
        )


class LocalizationCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.workspace = create_workspace(
            self.root,
            localization={"required_locales": ["zh-CN", "en"]},
            flow=bilingual_flow(),
            suite=bilingual_suite(),
        )

    def test_catalog_localization_report_and_check(self):
        code, out, err = invoke([
            "catalog", "--workspace", str(self.workspace), "--localization",
        ])
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual(report["schema"], LOCALIZATION_SCHEMA)
        self.assertEqual(report["required_locales"], ["zh-CN", "en"])
        self.assertEqual(report["problems"], [])
        self.assertTrue(report["ok"])
        code, _out, _err = invoke([
            "catalog", "--workspace", str(self.workspace), "--localization", "--check",
        ])
        self.assertEqual(code, 0)

        flow = bilingual_flow()
        flow["steps"][0]["description"] = "English only"
        write_canonical(self.root / "flows" / "demo.flow.json", flow)
        suite = bilingual_suite()
        suite["description"] = "English only"
        (self.root / "suites" / "demo.suite.json").write_text(
            json.dumps(suite), encoding="utf-8"
        )
        (self.root / "actions.json").write_text(
            json.dumps(action_manifest([action("loc.wait", {"en": "Wait"})])),
            encoding="utf-8",
        )
        code, out, _err = invoke([
            "catalog", "--workspace", str(self.workspace), "--localization", "--check",
        ])
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertFalse(report["ok"])
        kinds = [problem["kind"] for problem in report["problems"]]
        self.assertEqual(kinds, ["flow", "suite", "action"])
        self.assertEqual(report["problems"][0]["pointer"], "/steps/0/description")
        self.assertEqual(report["problems"][1]["pointer"], "/description")
        self.assertEqual(report["problems"][2]["target"], "loc.wait")

    def test_catalog_localization_without_policy_is_ok(self):
        workspace = create_workspace(
            self.root / "no-policy", localization=None, flow=bilingual_flow()
        )
        code, out, err = invoke([
            "catalog", "--workspace", str(workspace), "--localization", "--check",
        ])
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual(report["required_locales"], [])
        self.assertTrue(report["ok"])

    def test_lint_cli_applies_workspace_policy(self):
        flow = bilingual_flow()
        flow["steps"][0]["description"] = "English only"
        write_canonical(self.root / "flows" / "demo.flow.json", flow)
        code, out, _err = invoke([
            "lint", str(self.root / "flows" / "demo.flow.json"),
            "--workspace", str(self.workspace), "--json",
        ])
        self.assertEqual(code, 1)
        diagnostics = json.loads(out)
        self.assertIn("FLOW-047", {item["code"] for item in diagnostics})

        write_canonical(self.root / "flows" / "demo.flow.json", bilingual_flow())
        code, out, err = invoke([
            "lint", str(self.root / "flows" / "demo.flow.json"),
            "--workspace", str(self.workspace), "--json",
        ])
        self.assertEqual(code, 0, out + err)

    def test_report_lists_missing_entries_directly(self):
        policy = LocalizationPolicy.from_config({"required_locales": ["zh-CN", "en"]})
        flow = bilingual_flow()
        flow["title"] = "English only"
        findings = flow_localization_findings(flow, policy, path="demo.flow.json")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].pointer, "/title")
        workspace = load_workspace(self.workspace)
        report = localization_report(workspace)
        self.assertTrue(report["ok"])

    def test_snapshot_checks_action_descriptions_against_policy(self):
        root = self.root / "snapshot"
        actions_dir = root / "project"
        actions_dir.mkdir(parents=True)
        module = actions_dir / "loc_project_actions.py"
        module.write_text(
            "from flowwright.actions import ActionRegistry\n"
            "def create_registry(options=None):\n"
            "    registry = ActionRegistry('project-1')\n"
            "    registry.register('project.wait', lambda context, args: {}, "
            "description={'zh-CN': '等待', 'en': 'Wait'})\n"
            "    return registry\n",
            encoding="utf-8",
        )
        workspace = root / "workspace.json"
        workspace.write_text(json.dumps({
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "actions": [{
                "manifest": "project/actions.json",
                "path": "project",
                "module": "loc_project_actions",
                "factory": "create_registry",
            }],
            "localization": {"required_locales": ["zh-CN", "en"]},
        }), encoding="utf-8")
        out = root / "actions.json"
        code, _stdout, err = invoke([
            "snapshot", "--workspace", str(workspace),
            "--source", "loc_project_actions", "--out", str(out),
        ])
        self.assertEqual(code, 0, err)
        self.assertEqual(invoke([
            "snapshot", "--workspace", str(workspace),
            "--source", "loc_project_actions", "--out", str(out), "--check",
        ])[0], 0)

        module.write_text(
            "from flowwright.actions import ActionRegistry\n"
            "def create_registry(options=None):\n"
            "    registry = ActionRegistry('project-1')\n"
            "    registry.register('project.wait', lambda context, args: {}, "
            "description='Wait')\n"
            "    return registry\n",
            encoding="utf-8",
        )
        sys.modules.pop("loc_project_actions", None)
        code, _stdout, err = invoke([
            "snapshot", "--workspace", str(workspace),
            "--source", "loc_project_actions", "--out", str(out),
        ])
        self.assertEqual(code, 1)
        self.assertIn("localization.required_locales", err)
        self.assertIn("project.wait", err)


if __name__ == "__main__":
    unittest.main()
