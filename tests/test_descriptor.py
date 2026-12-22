from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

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
            fragment = json.loads((root / "workspace.fragment.json").read_text(encoding="utf-8"))
            self.assertEqual(fragment["providers"][0]["descriptor"], "demo-adapter.provider.json")
            compile((root / "provider.py").read_text(encoding="utf-8"), "provider.py", "exec")
            compile((root / "actions.py").read_text(encoding="utf-8"), "actions.py", "exec")
            compile((root / "test_conformance.py").read_text(encoding="utf-8"), "test_conformance.py", "exec")


if __name__ == "__main__":
    unittest.main()
