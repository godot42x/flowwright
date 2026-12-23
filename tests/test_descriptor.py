from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.api import API_VERSION, check_api_compatibility
from flowwright.descriptor import ProviderDescriptor
from flowwright.errors import ConfigurationError
from flowwright.lint import lint_files
from flowwright.provider import BaseProvider, CloseOutcome
from flowwright.sdk import check_provider_contract, write_adapter_template


def write_json(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


def descriptor_document(**overrides):
    document = {
        "schema": "flowwright.provider/v1",
        "id": "demo",
        "capabilities": ["demo", "demo-extra"],
        "target": {
            "type": "object",
            "additionalProperties": False,
            "required": ["endpoint"],
            "properties": {"endpoint": {"type": "string", "minLength": 1}},
        },
        "options": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"timeout_s": {"type": "number", "exclusiveMinimum": 0}},
        },
    }
    document.update(overrides)
    return document


class DescriptorTests(unittest.TestCase):
    def test_descriptor_loads_and_validates_target_and_options(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "demo.provider.json"
            write_json(path, descriptor_document())
            descriptor = ProviderDescriptor.load(path, expected_id="demo")
        self.assertEqual(descriptor.capabilities, ("demo", "demo-extra"))
        self.assertEqual(descriptor.validate_target({"endpoint": "local"}), [])
        self.assertTrue(descriptor.validate_target({}))
        self.assertTrue(descriptor.validate_target({"endpoint": "local", "typo": 1}))
        self.assertEqual(descriptor.validate_options({"timeout_s": 3}), [])
        self.assertTrue(descriptor.validate_options({"timeout_s": 0}))
        self.assertIsNone(descriptor.check_requirement("demo"))
        self.assertIsNotNone(descriptor.check_requirement("gpu"))

    def test_api_compatibility_declarations_accept_ranges_reject_mismatch_and_allow_absence(self):
        self.assertIsNone(check_api_compatibility(None, None))
        self.assertIsNone(check_api_compatibility(API_VERSION, None))
        self.assertIsNone(check_api_compatibility(None, "1"))
        self.assertIsNone(check_api_compatibility(API_VERSION, "1"))
        self.assertIsNone(check_api_compatibility("2", "1", current="2"))
        self.assertIn("requires Flowwright API", check_api_compatibility("99", None))
        self.assertIn("requires Flowwright API", check_api_compatibility(None, "99"))
        self.assertIn("supports Flowwright API", check_api_compatibility("1", None))
        self.assertIn("supports Flowwright API", check_api_compatibility("1", "1"))
        self.assertIn("exceeds", check_api_compatibility("2", "3"))
        self.assertIn("dotted integer", check_api_compatibility("next", None))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "demo.provider.json"
            write_json(path, descriptor_document(api_version=API_VERSION))
            descriptor = ProviderDescriptor.load(path)
            self.assertEqual(descriptor.api_version, API_VERSION)
            self.assertIsNone(descriptor.min_api_version)
            write_json(path, descriptor_document(api_version=str(int(API_VERSION) + 1)))
            with self.assertRaises(ConfigurationError) as future:
                ProviderDescriptor.load(path)
            self.assertIn("requires Flowwright API", str(future.exception))
            write_json(path, descriptor_document(min_api_version="99"))
            with self.assertRaises(ConfigurationError) as minimum:
                ProviderDescriptor.load(path)
            self.assertIn("requires Flowwright API >= 99", str(minimum.exception))
            write_json(path, descriptor_document(api_version=API_VERSION, min_api_version="1"))
            ranged = ProviderDescriptor.load(path)
            self.assertEqual(ranged.api_version, API_VERSION)
            self.assertEqual(ranged.min_api_version, "1")
            write_json(path, descriptor_document(api_version="1", min_api_version="1"))
            with self.assertRaises(ConfigurationError) as old:
                ProviderDescriptor.load(path)
            self.assertIn("supports Flowwright API", str(old.exception))
            write_json(path, descriptor_document(api_version="bad"))
            with self.assertRaises(ConfigurationError):
                ProviderDescriptor.load(path)

    def test_descriptor_rejects_bad_documents_and_wrong_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "bad.json"
            write_json(path, descriptor_document(target={"type": "object", "format": "uri"}))
            with self.assertRaises(ConfigurationError):
                ProviderDescriptor.load(path)
            write_json(path, descriptor_document())
            with self.assertRaises(ConfigurationError):
                ProviderDescriptor.load(path, expected_id="other")
            path.write_text("{", encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                ProviderDescriptor.load(path)

    def test_workspace_merges_descriptor_capabilities_and_validates_options(self):
        from flowwright.workspace import load_workspace

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "flows").mkdir()
            write_json(root / "actions.json", {
                "schema": "flowwright.actions/v1", "registry_version": "v1", "actions": [],
            })
            write_json(root / "demo.provider.json", descriptor_document())
            workspace = root / "workspace.json"
            write_json(workspace, {
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "actions": [{"manifest": "actions.json"}],
                "providers": [{
                    "id": "demo",
                    "descriptor": "demo.provider.json",
                    "capabilities": ["workspace-only"],
                    "options": {"timeout_s": 2},
                }],
            })
            loaded = load_workspace(workspace)
            self.assertEqual(
                loaded.provider_capabilities["demo"],
                ("demo", "demo-extra", "workspace-only"),
            )
            write_json(workspace, {
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "actions": [{"manifest": "actions.json"}],
                "providers": [{
                    "id": "demo",
                    "descriptor": "demo.provider.json",
                    "options": {"timeout_s": 0},
                }],
            })
            with self.assertRaises(ConfigurationError):
                load_workspace(workspace)

    def test_lint_reports_provider_target_schema_violations(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            flow = root / "flow.flow.json"
            write_json(flow, {
                "schema": "flowwright.flow/v1",
                "id": "target.flow",
                "run": {"provider": "demo", "target": {}},
                "steps": [],
            })
            findings = lint_files(
                [flow],
                roots=[root],
                provider_targets={"demo": descriptor_document()["target"]},
                check_format=False,
            )
        self.assertIn("FLOW-038", {finding.code for finding in findings})
        self.assertTrue(any("endpoint" in finding.message for finding in findings))

    def test_runner_honors_descriptor_declared_capabilities(self):
        from flowwright.fake import FakeActionRegistry, FakeProvider
        from flowwright.runner import FlowRunner

        flow = {
            "schema": "flowwright.flow/v1",
            "id": "cap.flow",
            "run": {"provider": "fake", "requirements": ["descriptor-only"]},
            "steps": [],
        }
        result = FlowRunner(
            FakeActionRegistry(),
            {"fake": FakeProvider()},
            {flow["id"]: flow},
            declared_capabilities=("descriptor-only",),
        ).run(flow)
        self.assertTrue(result.passed, result.error)


class ContractTests(unittest.TestCase):
    def test_contract_accepts_matching_provider_and_rejects_missing_capabilities(self):
        class GoodProvider(BaseProvider):
            capabilities = frozenset({"demo"})

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "demo.provider.json"
            write_json(path, descriptor_document(capabilities=["demo"]))
            descriptor = ProviderDescriptor.load(path)
        self.assertEqual(check_provider_contract(GoodProvider(), descriptor), [])
        failures = check_provider_contract(BaseProvider(), descriptor)
        self.assertTrue(any("missing descriptor capabilities" in failure for failure in failures))

    def test_adapter_template_writes_workspace_ready_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "demo-adapter"
            written = write_adapter_template(root, "demo-adapter")
            names = sorted(path.name for path in written)
            self.assertIn("demo-adapter.provider.json", names)
            self.assertIn("provider.py", names)
            self.assertIn("actions.py", names)
            descriptor = ProviderDescriptor.load(root / "demo-adapter.provider.json")
            self.assertEqual(descriptor.id, "demo-adapter")
            self.assertEqual(descriptor.api_version, API_VERSION)
            fragment = json.loads((root / "workspace.fragment.json").read_text(encoding="utf-8"))
            self.assertEqual(fragment["providers"][0]["descriptor"], "demo-adapter.provider.json")
            compile((root / "provider.py").read_text(encoding="utf-8"), "provider.py", "exec")
            compile((root / "actions.py").read_text(encoding="utf-8"), "actions.py", "exec")
            compile((root / "test_conformance.py").read_text(encoding="utf-8"), "test_conformance.py", "exec")

    def test_adapter_template_starter_runs_lint_snapshot_run_suite_report(self):
        import sys

        from .test_cli import invoke

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "demo-adapter"
            write_adapter_template(root, "demo-adapter")
            readme = (root / "README.md").read_text(encoding="utf-8")
            for term in (
                "HostManager",
                "HostDriver",
                "HostDiscovery",
                "HostConflictError",
                "external",
                "owned",
                "detach",
            ):
                self.assertIn(term, readme)
            workspace = str(root / "workspace.json")
            flow = str(root / "flows" / "demo_adapter.smoke.flow.json")
            suite = str(root / "suites" / "smoke.suite.json")
            try:
                code, _out, err = invoke([
                    "lint", str(root / "flows"), "--workspace", workspace,
                ])
                self.assertEqual(code, 0, err)
                code, _out, err = invoke([
                    "snapshot", "--workspace", workspace,
                    "--out", str(root / "actions.json"), "--check",
                ])
                self.assertEqual(code, 0, err)
                code, out, err = invoke([
                    "run", flow, "--workspace", workspace,
                    "--input", "value=hello", "--artifacts", str(root / "run-artifacts"),
                ])
                self.assertEqual(code, 0, err)
                self.assertEqual(json.loads(out)["status"], "passed")
                code, out, err = invoke([
                    "suite", suite, "--workspace", workspace,
                    "--artifacts", str(root / "suite-artifacts"),
                    "--report-dir", str(root / "reports"),
                ])
                self.assertEqual(code, 0, err)
                summary = json.loads(out)
                self.assertEqual(summary["totals"]["passed"], 2)
                self.assertEqual(
                    [entry["axis_values"] for entry in summary["entries"]],
                    [{"value": "hello"}, {"value": "world"}],
                )
                self.assertTrue((root / "reports" / "junit.xml").is_file())
                summary_path = next((root / "suite-artifacts").glob("*/summary.json"))
                code, _out, err = invoke([
                    "report", str(summary_path),
                    "--report-dir", str(root / "report-check"),
                ])
                self.assertEqual(code, 0, err)
                self.assertTrue((root / "report-check" / "summary.html").is_file())
            finally:
                for name in ("actions", "provider"):
                    sys.modules.pop(name, None)


if __name__ == "__main__":
    unittest.main()
