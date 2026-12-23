from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.catalog import build_graph, build_inventory, load_flow
from flowwright.errors import ConfigurationError, InputError
from flowwright.workspace import load_workspace


def write_json(path: Path, document) -> None:
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "flows").mkdir()
        write_json(self.root / "actions.json", {
            "schema": "flowwright.actions/v1",
            "registry_version": "catalog-1",
            "actions": [
                {"name": "test.read", "args": {"type": "object"}, "result": {"type": "object"},
                 "effects": ["read"], "danger": "none", "required": True},
                {"name": "test.write", "args": {"type": "object"}, "result": {"type": "object"},
                 "effects": ["mutate"], "danger": "guarded"},
                {"name": "test.unused", "args": {"type": "object"}, "result": {"type": "object"},
                 "effects": ["read"], "danger": "none", "required": True},
            ],
        })
        write_json(self.root / "workspace.json", {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "actions": [{"manifest": "actions.json"}],
            "providers": [{"id": "fake", "capabilities": ["fake"]}],
            "suites": ["suites/*.suite.json"],
        })
        (self.root / "suites").mkdir()
        write_json(self.root / "suites" / "smoke.suite.json", {
            "schema": "flowwright.suite/v1",
            "id": "catalog-smoke",
            "tags": ["smoke"],
            "flows": ["root"],
            "xfail": ["root"],
        })
        write_json(self.root / "flows" / "root.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "root",
            "suite": "catalog",
            "tags": ["smoke", "ui"],
            "run": {
                "provider": "fake",
                "covers": ["test.read"],
                "requirements": ["fake"],
            },
            "steps": [
                {
                    "description": "Read once before calling the child flow",
                    "call": "test.read",
                    "args": {},
                    "bind": "value",
                    "assert": {
                        "value": "${value}",
                        "eq": 1,
                        "message": "read returns one",
                    },
                },
                {"call_flow": "child"},
                {"call": "test.write", "args": {}},
            ],
        })
        write_json(self.root / "flows" / "child.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "child",
            "steps": [{"call": "test.read", "args": {}}],
        })
        write_json(self.root / "flows" / "orphan.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "orphan",
            "steps": [{"call": "test.read", "args": {}}],
        })
        self.workspace = load_workspace(self.root / "workspace.json")

    def tearDown(self):
        self.temporary.cleanup()

    def test_inventory_flows_coverage_and_reachability(self):
        inventory = build_inventory(self.workspace)
        flows = {flow["id"]: flow for flow in inventory["flows"]}
        self.assertEqual(set(flows), {"root", "child", "orphan"})
        self.assertTrue(flows["root"]["runnable"])
        self.assertEqual(flows["root"]["suite"], "catalog")
        self.assertEqual(flows["root"]["tags"], ["smoke", "ui"])
        self.assertEqual(flows["root"]["provider"], "fake")
        self.assertEqual(flows["root"]["requirements"], ["fake"])
        self.assertEqual(flows["child"]["tags"], [])
        self.assertFalse(flows["child"]["runnable"])
        self.assertEqual(len(inventory["suites"]), 1)
        suite = inventory["suites"][0]
        self.assertEqual(suite["id"], "catalog-smoke")
        self.assertEqual(suite["tags"], ["smoke"])
        self.assertEqual(suite["flows"], ["root"])
        self.assertEqual(suite["modifiers"], {"root": "xfail"})
        self.assertEqual(suite["path"], "suites/smoke.suite.json")
        self.assertEqual(flows["root"]["calls"], ["child"])
        self.assertEqual(flows["root"]["danger"], ["test.write"])
        self.assertEqual(inventory["unreachable"], ["orphan"])
        self.assertEqual(inventory["coverage"]["used"]["test.read"], ["child", "orphan", "root"])
        self.assertEqual(inventory["coverage"]["used"]["test.write"], ["root"])
        self.assertEqual(inventory["coverage"]["required_uncovered"], ["test.unused"])

    def test_graph_nodes_edges_and_call_target(self):
        document, _workspace = load_flow("root", self.workspace)
        graph = build_graph(document, self.workspace)
        nodes = {node["id"]: node for node in graph["nodes"]}
        self.assertEqual(nodes["/steps/0"]["kind"], "call")
        self.assertEqual(nodes["/steps/0"]["description"], "Read once before calling the child flow")
        self.assertEqual(nodes["/steps/0"]["assert_message"], "read returns one")
        self.assertEqual(nodes["/steps/0"]["bind"], "value")
        self.assertEqual(nodes["/steps/0"]["args"], {})
        self.assertEqual(nodes["/steps/1"]["kind"], "call_flow")
        self.assertEqual(nodes["flow:child"]["kind"], "flow_ref")
        self.assertIn({"from": "/steps/1", "to": "flow:child", "kind": "call_flow"}, graph["edges"])
        self.assertEqual(graph["called_flows"], ["child"])
        self.assertEqual(nodes["/steps/2"]["danger"], "guarded")
        self.assertIn({"from": "$", "to": "/steps/0", "kind": "next"}, graph["edges"])
        self.assertIn({"from": "/steps/0", "to": "/steps/1", "kind": "next"}, graph["edges"])
        self.assertIn({"from": "/steps/1", "to": "/steps/2", "kind": "next"}, graph["edges"])
        self.assertNotIn({"from": "$", "to": "/steps/1", "kind": "contains"}, graph["edges"])
        self.assertNotIn({"from": "$", "to": "/steps/1", "kind": "next"}, graph["edges"])

    def test_finally_actions_and_nodes_are_in_inventory_and_graph(self):
        write_json(self.root / "flows" / "cleanup.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "cleanup",
            "run": {"provider": "fake"},
            "steps": [],
            "finally": [{
                "description": "Release state during cleanup",
                "call": "test.write",
                "args": {},
            }, {"call_flow": "child"}],
        })
        inventory = build_inventory(self.workspace)
        flow = next(row for row in inventory["flows"] if row["id"] == "cleanup")
        self.assertEqual(flow["actions"], ["test.write"])
        self.assertEqual(flow["calls"], ["child"])
        document, _workspace = load_flow("cleanup", self.workspace)
        graph = build_graph(document, self.workspace)
        nodes = {node["id"]: node for node in graph["nodes"]}
        self.assertEqual(nodes["/finally/0"]["kind"], "call")
        self.assertEqual(nodes["/finally/0"]["action"], "test.write")
        self.assertEqual(nodes["/finally/1"]["kind"], "call_flow")
        self.assertIn({"from": "/finally/1", "to": "flow:child", "kind": "call_flow"}, graph["edges"])
        self.assertIn({"from": "$", "to": "/finally/0", "kind": "finally"}, graph["edges"])
        self.assertIn({"from": "/finally/0", "to": "/finally/1", "kind": "next"}, graph["edges"])

    def test_inventory_filters_keep_coverage_consistent(self):
        inventory = build_inventory(self.workspace, tags=["smoke"])
        self.assertEqual([flow["id"] for flow in inventory["flows"]], ["root"])
        self.assertEqual(inventory["coverage"]["used"]["test.read"], ["root"])
        self.assertEqual(inventory["coverage"]["used"]["test.write"], ["root"])
        self.assertEqual(inventory["unreachable"], [])
        self.assertEqual([suite["id"] for suite in inventory["suites"]], ["catalog-smoke"])

        suite_only = build_inventory(self.workspace, suite_patterns=["catalog"])
        self.assertEqual([flow["id"] for flow in suite_only["flows"]], ["root"])
        flow_only = build_inventory(self.workspace, flow_patterns=["child"])
        self.assertEqual([flow["id"] for flow in flow_only["flows"]], ["child"])

    def test_missing_workspace_suite_path_is_a_configuration_error(self):
        write_json(self.root / "bad-workspace.json", {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "suites": ["suites/missing*.suite.json"],
        })
        with self.assertRaises(ConfigurationError):
            load_workspace(self.root / "bad-workspace.json")

    def test_load_flow_by_missing_id(self):
        with self.assertRaises(InputError):
            load_flow("missing", self.workspace)

    def test_yaml_flow_is_indexed_and_loaded(self):
        yaml_path = self.root / "flows" / "yaml.flow.yaml"
        yaml_path.write_text(
            "schema: flowwright.flow/v1\n"
            "id: yaml.child\n"
            "steps:\n"
            "  - call: test.read\n"
            "    args: {}\n",
            encoding="utf-8",
        )
        inventory = build_inventory(self.workspace)
        self.assertIn("yaml.child", {flow["id"] for flow in inventory["flows"]})
        document, loaded_workspace = load_flow("yaml.child", self.workspace)
        self.assertIs(loaded_workspace, self.workspace)
        self.assertEqual(document["id"], "yaml.child")


if __name__ == "__main__":
    unittest.main()
