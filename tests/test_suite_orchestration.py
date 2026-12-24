from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from flowwright.cli import execute_suite
from flowwright.errors import ConfigurationError
from flowwright._execution import case_inputs
from flowwright.suite import expand, load_suite


def write_json(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


class SuiteOrchestrationTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        write_json(self.root / "workspace.json", {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "artifact_root": "evidence",
        })
        self.workspace = str(self.root / "workspace.json")
        self.flows_dir = self.root / "flows"
        self.flows_dir.mkdir(parents=True, exist_ok=True)

    def write_flow(self, flow_id: str, steps: list[dict], *, tags=None) -> None:
        document = {
            "schema": "flowwright.flow/v1",
            "id": flow_id,
            "run": {"provider": "fake"},
            "steps": steps,
        }
        if tags:
            document["tags"] = tags
        write_json(self.flows_dir / f"{flow_id}.flow.json", document)

    def echo_flow(self, flow_id: str, value: str = "ok", *, tags=None) -> None:
        self.write_flow(flow_id, [
            {
                "kind": "call",
                "call": "fake.echo",
                "args": {"value": value},
                "bind": "value",
                "assert": {"value": "${value}", "eq": value},
            },
        ], tags=tags)

    def suite(self, name: str, fields: dict) -> str:
        document = {"schema": "flowwright.suite/v1", "id": name}
        document.update(fields)
        path = self.root / f"{name}.suite.json"
        write_json(path, document)
        return str(path)

    def test_expand_zip_axes_and_sample(self):
        for flow_id in ("a", "b"):
            write_json(self.flows_dir / f"{flow_id}.flow.json", {
                "schema": "flowwright.flow/v1",
                "id": flow_id,
                "run": {"provider": "fake"},
                "steps": [],
            })
        suite = load_suite(Path(self.suite("zip", {
            "flows": ["a"],
            "axes": [
                {"name": "lang", "values": ["py", "cpp"]},
                {"name": "mode", "values": ["fast", "slow"]},
            ],
            "axis_mode": "zip",
        })))
        cases = expand(suite, {"a": {"id": "a", "run": {"provider": "fake"}, "steps": []}})
        self.assertEqual(
            [(case.id, case.axis_values) for case in cases],
            [
                ("a#0", {"lang": "py", "mode": "fast"}),
                ("a#1", {"lang": "cpp", "mode": "slow"}),
            ],
        )
        bad_zip = load_suite(Path(self.suite("bad-zip", {
            "flows": ["a"],
            "axes": [
                {"name": "lang", "values": ["py", "cpp"]},
                {"name": "mode", "values": ["fast"]},
            ],
            "axis_mode": "zip",
        })))
        with self.assertRaises(ConfigurationError):
            expand(bad_zip, {"a": {"id": "a", "run": {"provider": "fake"}, "steps": []}})

        flows = {"a": {"id": "a", "run": {"provider": "fake"}, "steps": []}}
        sampled = load_suite(Path(self.suite("sample", {
            "flows": ["a"],
            "axes": [{"name": "n", "values": [0, 1, 2, 3, 4]}],
            "sample": {"size": 2, "seed": 7},
        })))
        first = expand(sampled, flows)
        second = expand(sampled, flows)
        self.assertEqual(len(first), 2)
        self.assertEqual([case.axis_values for case in first],
                         [case.axis_values for case in second])
        self.assertTrue(all(case.axis_values["n"] in {0, 1, 2, 3, 4} for case in first))

    def test_explicit_cases_and_input_precedence(self):
        for flow_id in ("a", "b"):
            self.echo_flow(flow_id, "ok")
        suite_path = self.suite("cases", {
            "flows": ["a", "b"],
            "variables": {"marker": "suite", "shared": 1},
            "cases": [
                {"id": "a-first", "flow": "a", "variables": {"marker": "case"},
                 "inputs": {"extra": 2}},
                {"flow": "a", "inputs": {"extra": 3}},
            ],
        })
        suite = load_suite(Path(suite_path))
        flows = {flow_id: json.loads((self.flows_dir / f"{flow_id}.flow.json").read_text())
                 for flow_id in ("a", "b")}
        cases = expand(suite, flows)
        self.assertEqual(
            [(case.id, case.flow_id, case.variables, case.inputs) for case in cases],
            [
                ("a-first", "a", {"marker": "case"}, {"extra": 2}),
                ("a#case-1", "a", {}, {"extra": 3}),
                ("b", "b", {}, {}),
            ],
        )
        self.assertEqual(
            case_inputs(suite, cases[0], {"cli": True}),
            {"marker": "case", "shared": 1, "extra": 2, "cli": True},
        )
        self.assertEqual(
            case_inputs(suite, cases[0], {"marker": "cli"}),
            {"marker": "cli", "shared": 1, "extra": 2},
        )
        with self.assertRaises(ConfigurationError):
            expand(load_suite(Path(self.suite("bad-case", {
                "flows": ["a"],
                "cases": [{"flow": "missing"}],
            }))), flows)

    def test_groups_run_lifecycle_variables_and_environment(self):
        self.write_flow("g.a", [
            {"kind": "call", "call": "fake.echo", "args": {"value": "${inputs.marker}"},
             "bind": "value", "assert": {"value": "${value}", "eq": "group-var"}},
        ])
        self.echo_flow("g.b", "group-b")
        self.echo_flow("g.c", "ungrouped")
        # group setup/teardown assert they receive group variables
        self.write_flow("g.setup", [
            {"kind": "call", "call": "fake.echo", "args": {"value": "${inputs.marker}"},
             "bind": "value", "assert": {"value": "${value}", "eq": "group-var"}},
        ])
        self.write_flow("g.teardown", [
            {"kind": "call", "call": "fake.echo", "args": {"value": "${inputs.marker}"},
             "bind": "value", "assert": {"value": "${value}", "eq": "group-var"}},
        ])
        suite_path = self.suite("groups", {
            "flows": ["g.a", "g.b", "g.c"],
            "variables": {"marker": "suite"},
            "groups": [{
                "id": "live",
                "flows": ["g.a", "g.b"],
                "setup": ["g.setup"],
                "teardown": ["g.teardown"],
                "variables": {"marker": "group-var"},
                "environment": {"GT_SUITE_GROUP_ENV": "on"},
            }],
        })
        summary = execute_suite(self.workspace, suite_path, artifacts=self.root / "artifacts")
        self.assertEqual(summary["exit_code"], 0, summary)
        entries = summary["entries"]
        self.assertEqual(
            [(entry["role"], entry.get("group"), entry["status"]) for entry in entries],
            [
                ("group-setup", "live", "passed"),
                ("flow", "live", "passed"),
                ("flow", "live", "passed"),
                ("group-teardown", "live", "passed"),
                ("flow", None, "passed"),
            ],
        )
        self.assertEqual([entry["id"] for entry in entries if entry["role"] == "flow"],
                         ["g.a", "g.b", "g.c"])
        self.assertEqual(summary["groups"][0]["id"], "live")
        self.assertNotIn("GT_SUITE_GROUP_ENV", os.environ)

    def test_group_setup_failure_skips_group_cases_and_still_tears_down(self):
        self.write_flow("bad.a", [
            {"kind": "call", "call": "fake.echo", "args": {"value": "should-not-run"},
             "bind": "value", "assert": {"value": "${value}", "eq": "should-not-run"}},
        ])
        self.write_flow("bad.setup", [
            {"kind": "call", "call": "fake.echo", "args": {"value": "setup"},
             "bind": "value", "assert": {"value": "${value}", "eq": "different"}},
        ])
        self.write_flow("bad.teardown", [
            {"kind": "call", "call": "fake.echo", "args": {"value": "teardown"},
             "bind": "value", "assert": {"value": "${value}", "eq": "teardown"}},
        ])
        self.echo_flow("bad.outside", "outside")
        suite_path = self.suite("group-fail", {
            "flows": ["bad.a", "bad.outside"],
            "groups": [{
                "id": "g",
                "flows": ["bad.a"],
                "setup": ["bad.setup"],
                "teardown": ["bad.teardown"],
            }],
        })
        summary = execute_suite(self.workspace, suite_path, artifacts=self.root / "artifacts2")
        self.assertEqual(summary["exit_code"], 1)
        entries = summary["entries"]
        self.assertEqual(
            [(entry["role"], entry["status"]) for entry in entries],
            [
                ("group-setup", "failed"),
                ("flow", "skipped"),
                ("group-teardown", "passed"),
                ("flow", "passed"),
            ],
        )
        skipped = entries[1]
        self.assertEqual(skipped.get("group"), "g")
        self.assertEqual(skipped.get("reason"), "group setup failed")


if __name__ == "__main__":
    unittest.main()
