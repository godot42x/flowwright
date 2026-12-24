from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.runner import FlowRunner
from flowwright.workspace import load_workspace

FIXTURES = Path(__file__).parent / "fixtures"


def run_document(document):
    actions = FakeActionRegistry()
    provider = FakeProvider()
    runner = FlowRunner(actions, {"fake": provider}, {})
    return runner.run(document), actions


def flow(steps):
    return {
        "schema": "flowwright.flow/v1",
        "id": "test.error-handling",
        "run": {"provider": "fake"},
        "steps": steps,
    }


class StepFinallyTests(unittest.TestCase):
    def test_step_finally_runs_on_success(self):
        result, actions = run_document(flow([
            {
                "kind": "call",
                "id": "work",
                "call": "fake.echo",
                "args": {"value": 1},
                "bind": "x",
                "finally": [
                    {"kind": "call", "call": "fake.record", "args": {"value": "cleanup"}}
                ],
            },
        ]))
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions.records, ["cleanup"])
        finally_events = [event for event in result.trace if event.kind == "step.finally"]
        self.assertEqual(len(finally_events), 1)
        self.assertEqual(finally_events[0].status, "ok")

    def test_step_finally_runs_on_failure_and_does_not_mask_error(self):
        result, actions = run_document(flow([
            {
                "kind": "call",
                "id": "work",
                "call": "fake.fail",
                "args": {"message": "original failure"},
                "finally": [
                    {"kind": "call", "call": "fake.record", "args": {"value": "cleanup"}}
                ],
            },
        ]))
        self.assertEqual(result.status, "failed")
        self.assertIn("original failure", result.error)
        self.assertEqual(actions.records, ["cleanup"])

    def test_step_finally_failure_on_success_fails_step(self):
        result, _actions = run_document(flow([
            {
                "kind": "call",
                "call": "fake.echo",
                "args": {"value": 1},
                "finally": [
                    {"kind": "call", "call": "fake.fail",
                     "args": {"message": "cleanup broke", "category": "environment"}}
                ],
            },
        ]))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("cleanup broke", result.error)

    def test_step_finally_runs_once_after_retries(self):
        result, actions = run_document(flow([
            {
                "kind": "call",
                "call": "fake.flaky",
                "args": {"key": "finally-retry", "failures": 1, "value": 1},
                "bind": "x",
                "retry": {"attempts": 2, "backoff_ms": 0},
                "finally": [
                    {"kind": "call", "call": "fake.record", "args": {"value": "once"}}
                ],
            },
        ]))
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions.records, ["once"])


class ContinueOnFailureTests(unittest.TestCase):
    def test_continue_on_failure_records_and_continues(self):
        result, actions = run_document(flow([
            {
                "kind": "call",
                "id": "fails",
                "call": "fake.fail",
                "args": {"message": "first broke"},
                "continue_on_failure": True,
            },
            {
                "kind": "call",
                "call": "fake.record",
                "args": {"value": "still ran"},
            },
        ]))
        self.assertEqual(actions.records, ["still ran"])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("first broke", result.error)
        self.assertEqual(len(result.continued_failures), 1)
        entry = result.continued_failures[0]
        self.assertEqual(entry["pointer"], "/steps/0")
        self.assertEqual(entry["step_id"], "fails")
        self.assertEqual(entry["category"], "assertion")
        ends = [event for event in result.trace if event.kind == "step.end"]
        self.assertTrue((ends[0].detail or {}).get("continued"))

    def test_continue_on_failure_environment_category_keeps_error_status(self):
        result, actions = run_document(flow([
            {
                "kind": "call",
                "call": "fake.fail",
                "args": {"message": "env broke", "category": "environment"},
                "continue_on_failure": True,
            },
            {"kind": "call", "call": "fake.record", "args": {"value": "next"}},
        ]))
        self.assertEqual(actions.records, ["next"])
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.error_category, "environment")

    def test_continue_on_failure_does_not_continue_after_timeout(self):
        result, actions = run_document(flow([
            {
                "kind": "call",
                "call": "fake.sleep",
                "args": {"seconds": 1},
                "timeout_s": 0.05,
                "continue_on_failure": True,
            },
            {"kind": "call", "call": "fake.record", "args": {"value": "should not run"}},
        ]))
        self.assertEqual(actions.records, [])
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "timeout")


class ErrorHandlingLintTests(unittest.TestCase):
    def test_lint_validates_step_finally_steps_and_descriptions(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.error-lint",
            "steps": [
                {
                    "kind": "call",
                    "description": "Call an unknown action",
                    "call": "missing.action",
                    "continue_on_failure": True,
                    "finally": [
                        {"kind": "call", "call": "also.missing"},
                    ],
                },
            ],
        }
        workspace = load_workspace(FIXTURES / "workspace.json")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flow.flow.json"
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            findings = lint_files(
                [path],
                roots=[Path(temporary)],
                catalog=workspace.catalog,
                require_step_descriptions=True,
            )
        messages = "\n".join(finding.message for finding in findings)
        self.assertIn("missing.action", messages)
        self.assertIn("also.missing", messages)
        self.assertIn("FLOW-035", {finding.code for finding in findings})


if __name__ == "__main__":
    unittest.main()
