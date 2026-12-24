from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.runner import FlowRunner


def run_document(document, *, flows=None, inputs=None):
    actions = FakeActionRegistry()
    provider = FakeProvider()
    runner = FlowRunner(actions, {"fake": provider}, flows or {})
    return runner.run(document, inputs), actions


def lint_documents(documents: dict[str, dict]):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        paths = []
        for name, document in documents.items():
            path = root / f"{name}.flow.json"
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            paths.append(path)
        return lint_files(paths, roots=[root])


class ParallelOutputTests(unittest.TestCase):
    def test_branch_outputs_join_into_parent_environment(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.parallel",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "kind": "parallel",
                    "id": "fanout",
                    "parallel": {
                        "branches": [
                            {
                                "id": "left",
                                "steps": [{"kind": "call", "call": "fake.echo",
                                           "args": {"value": 2}, "bind": "n"}],
                                "outputs": [{"from": "n", "to": "leftValue"}],
                            },
                            {
                                "steps": [{"kind": "call", "call": "fake.echo",
                                           "args": {"value": 3}, "bind": "n"}],
                                "outputs": {"n": "rightValue"},
                            },
                        ]
                    },
                    "assert": {"checks": [
                        {"value": "${leftValue}", "eq": 2},
                        {"value": "${rightValue}", "eq": 3},
                    ]},
                },
                {"kind": "call", "call": "fake.add",
                 "args": {"a": "${leftValue}", "b": "${rightValue}"}, "bind": "total",
                 "assert": {"value": "${total}", "eq": 5}},
            ],
        }
        result, _actions = run_document(document)
        self.assertTrue(result.passed, result.error)
        parallel_events = [event for event in result.trace if event.kind == "parallel"]
        self.assertEqual(len((parallel_events[0].detail or {}).get("outputs", [])), 2)

    def test_legacy_list_branches_still_run(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.parallel-legacy",
            "run": {"provider": "fake"},
            "steps": [
                {"kind": "parallel", "parallel": {"branches": [
                    [{"kind": "call", "call": "fake.record", "args": {"value": 1}}],
                    [{"kind": "call", "call": "fake.record", "args": {"value": 2}}],
                ]}},
            ],
        }
        result, actions = run_document(document)
        self.assertTrue(result.passed, result.error)
        self.assertEqual(sorted(actions.records), [1, 2])

    def test_branch_output_collision_is_rejected(self):
        branch = {
            "steps": [{"kind": "call", "call": "fake.echo",
                       "args": {"value": 1}, "bind": "n"}],
            "outputs": [{"from": "n", "to": "shared"}],
        }
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.parallel-collision",
            "run": {"provider": "fake"},
            "steps": [{"kind": "parallel", "parallel": {"branches": [branch, branch]}}],
        }
        result, _actions = run_document(document)
        self.assertEqual(result.status, "error")
        self.assertIn("collides", result.error)

    def test_parallel_output_lint_checks_sources_and_bindings(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.parallel-lint",
            "steps": [
                {"kind": "call", "call": "fake.echo", "bind": "existing"},
                {
                    "kind": "parallel",
                    "parallel": {
                        "branches": [
                            {"steps": [], "outputs": [{"from": "missing", "to": "existing"}]},
                            {"steps": [], "outputs": [{"from": "missing", "to": "fresh"}]},
                        ]
                    },
                },
            ],
        }
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flow.flow.json"
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            findings = lint_files([path], roots=[Path(temporary)])
        messages = "\n".join(finding.message for finding in findings)
        self.assertIn("not bound in the branch", messages)
        self.assertIn("shadows an existing binding", messages)

    def test_failing_branch_prevents_join(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.parallel-fail",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "kind": "parallel",
                    "parallel": {
                        "branches": [
                            {"steps": [{"kind": "call", "call": "fake.fail",
                                        "args": {"message": "boom"}}]},
                            {"steps": [{"kind": "call", "call": "fake.echo",
                                        "args": {"value": 1}, "bind": "n"}],
                             "outputs": [{"from": "n", "to": "joined"}]},
                        ]
                    },
                },
                {"kind": "expect", "expect": {"value": "${joined}", "eq": 1}},
            ],
        }
        result, _actions = run_document(document)
        self.assertEqual(result.status, "failed")
        self.assertIn("boom", result.error)


REUSABLE = {
    "schema": "flowwright.flow/v1",
    "id": "stage.work",
    "title": "Reusable stage",
    "inputs": {"type": "object", "additionalProperties": False,
               "properties": {"seed": {"type": "integer"}}},
    "outputs": {
        "type": "object",
        "additionalProperties": False,
        "required": ["result"],
        "properties": {"result": {"type": "integer"}},
    },
    "steps": [
        {"kind": "call", "call": "fake.add", "args": {"a": "${inputs.seed}", "b": 1},
         "bind": "result"},
    ],
    "finally": [
        {"kind": "call", "call": "fake.record", "args": {"value": "cleanup"}},
    ],
}


class ReusableFlowContractTests(unittest.TestCase):
    def test_call_flow_canonical_output_mapping_and_local_finally(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.call-stage",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "kind": "call_flow",
                    "call_flow": "stage.work",
                    "inputs": {"seed": 3},
                    "outputs": [{"from": "result", "to": "stageResult"}],
                },
                {"kind": "expect", "expect": {"value": "${stageResult}", "eq": 4}},
            ],
        }
        result, actions = run_document(document, flows={"stage.work": REUSABLE})
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions.records, ["cleanup"])

    def test_reusable_finally_runs_on_failure_without_masking_error(self):
        failing = {
            **REUSABLE,
            "id": "stage.fail",
            "steps": [{"kind": "call", "call": "fake.fail", "args": {"message": "stage broke"}}],
            "finally": [
                {"kind": "call", "call": "fake.record", "args": {"value": "cleanup-failed"}},
            ],
        }
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.call-fail",
            "run": {"provider": "fake"},
            "steps": [{"kind": "call_flow", "call_flow": "stage.fail", "inputs": {"seed": 1}}],
        }
        result, actions = run_document(document, flows={"stage.fail": failing})
        self.assertEqual(result.status, "failed")
        self.assertIn("stage broke", result.error)
        self.assertEqual(actions.records, ["cleanup-failed"])

    def test_reusable_finally_failure_on_success_fails_call(self):
        broken = {
            **REUSABLE,
            "id": "stage.broken-cleanup",
            "finally": [
                {"kind": "call", "call": "fake.fail", "args": {"message": "cleanup broke"}},
            ],
        }
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.call-cleanup-fail",
            "run": {"provider": "fake"},
            "steps": [{"kind": "call_flow", "call_flow": "stage.broken-cleanup",
                       "inputs": {"seed": 1}}],
        }
        result, _actions = run_document(document, flows={"stage.broken-cleanup": broken})
        self.assertEqual(result.status, "failed")
        self.assertIn("cleanup broke", result.error)
        cleanup_events = [event for event in result.trace if event.kind == "call_flow.cleanup"]
        self.assertEqual(len(cleanup_events), 1)

    def test_call_flow_output_field_access_is_checked_by_lint(self):
        caller = {
            "schema": "flowwright.flow/v1",
            "id": "test.caller",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "kind": "call_flow",
                    "call_flow": "stage.work",
                    "inputs": {"seed": 1},
                    "outputs": [{"from": "result", "to": "stageResult"}],
                },
                {"kind": "expect", "expect": {"value": "${stageResult.missingField == 1}",
                                               "eq": True}},
            ],
        }
        findings = lint_documents({"stage.work": REUSABLE, "caller": caller})
        matching = [finding for finding in findings if "missingField" in finding.message]
        self.assertTrue(matching, [finding.message for finding in findings])
        self.assertTrue(all(finding.code == "FLOW-034" for finding in matching))

    def test_valid_output_field_access_lints_clean(self):
        caller = {
            "schema": "flowwright.flow/v1",
            "id": "test.caller-ok",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "kind": "call_flow",
                    "call_flow": "stage.work",
                    "inputs": {"seed": 1},
                    "outputs": [{"from": "result", "to": "stageResult"}],
                },
                {"kind": "expect", "expect": {"value": "${stageResult + 1}", "eq": 2}},
            ],
        }
        findings = lint_documents({"stage.work": REUSABLE, "caller": caller})
        self.assertEqual(findings, [])


if __name__ == "__main__":
    unittest.main()
