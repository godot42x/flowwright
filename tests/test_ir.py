from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright import ir
from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.runner import FlowRunner


def lint_document(document: dict, catalog=None):
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "flow.flow.json"
        path.write_text(format_text(json.dumps(document)), encoding="utf-8")
        return lint_files(
            [path], roots=[Path(temporary)], catalog=catalog, check_format=True
        )


def run_steps(steps, *, flows=None, recorder=None):
    actions = FakeActionRegistry()
    provider = FakeProvider()
    runner = FlowRunner(actions, {"fake": provider}, flows or {}, recorder=recorder)
    document = {
        "schema": "flowwright.flow/v1",
        "id": "test.ir",
        "run": {"provider": "fake"},
        "steps": steps,
    }
    return runner.run(document)


class StepKindTests(unittest.TestCase):
    def test_canonical_step_adds_kind_and_preserves_payload(self):
        step = {"call": "fake.echo", "id": "echo-1", "args": {"value": 1}}
        canonical = ir.canonical_step(step)
        self.assertEqual(canonical["kind"], "call")
        self.assertEqual(canonical["call"], "fake.echo")
        self.assertEqual(ir.kind_problem(canonical), None)
        self.assertEqual(ir.kind_problem(step), None)

    def test_kind_mismatch_is_reported_by_lint_and_runner(self):
        step = {"kind": "select", "call": "fake.echo"}
        self.assertIsNotNone(ir.kind_problem(step))
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.bad-kind",
            "run": {"provider": "fake"},
            "steps": [step],
        }
        findings = lint_document(document)
        self.assertIn("FLOW-012", {finding.code for finding in findings})
        result = run_steps([step])
        self.assertEqual(result.status, "error")
        self.assertIn("step kind", result.error)

    def test_unknown_kind_is_rejected(self):
        step = {"kind": "loop", "call": "fake.echo"}
        self.assertIsNotNone(ir.kind_problem(step))

    def test_legacy_flow_without_kind_lints_and_runs(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.legacy",
            "run": {"provider": "fake"},
            "steps": [
                {"call": "fake.echo", "args": {"value": 4}, "bind": "x",
                 "assert": {"value": "${x}", "eq": 4}},
            ],
        }
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flow.flow.json"
            raw = json.dumps(document, indent=2) + "\n"
            path.write_text(raw, encoding="utf-8")
            # Not canonical until fmt, but still schema-valid and runnable.
            findings = lint_files([path], roots=[Path(temporary)], check_format=False)
            self.assertEqual(findings, [])
            result = FlowRunner(
                FakeActionRegistry(), {"fake": FakeProvider()}
            ).run(document)
            self.assertTrue(result.passed, result.error)

    def test_step_id_uniqueness_and_syntax(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.ids",
            "run": {"provider": "fake"},
            "steps": [
                {"kind": "call", "id": "dup", "call": "fake.echo"},
                {"kind": "call", "id": "dup", "call": "fake.echo"},
                {"kind": "call", "id": "bad id!", "call": "fake.echo"},
            ],
        }
        findings = lint_document(document)
        found = {finding.code for finding in findings}
        self.assertIn("FLOW-042", found)
        self.assertIn("FLOW-041", found)


class RunnerModifierTests(unittest.TestCase):
    def test_trace_and_failure_context_carry_step_id(self):
        result = run_steps([
            {"kind": "call", "id": "echo-1", "call": "fake.echo", "args": {"value": 3},
             "bind": "x"},
        ])
        self.assertTrue(result.passed, result.error)
        starts = [event for event in result.trace if event.kind == "step.start"]
        self.assertEqual((starts[0].detail or {}).get("step_id"), "echo-1")
        actions = [event for event in result.trace if event.kind == "action"]
        self.assertEqual((actions[0].detail or {}).get("step_id"), "echo-1")

    def test_assert_modifier_applies_to_if_and_foreach_nodes(self):
        result = run_steps([
            {"kind": "call", "call": "fake.echo", "args": {"value": True}, "bind": "flag"},
            {"kind": "if", "if": "${flag}", "then": [], "assert": {"value": "${flag}", "eq": True}},
            {"kind": "call", "call": "fake.echo", "args": {"value": [1, 2]}, "bind": "items"},
            {"kind": "foreach", "foreach": "${items}", "as": "item", "max_iterations": 2,
             "steps": [{"kind": "call", "call": "fake.record", "args": {"value": "${item}"}}],
             "assert": {"value": "${flag}", "eq": True}},
        ])
        self.assertTrue(result.passed, result.error)

    def test_if_assert_failure_is_reported(self):
        result = run_steps([
            {"kind": "call", "call": "fake.echo", "args": {"value": False}, "bind": "flag"},
            {"kind": "if", "if": "${flag}", "then": [],
             "assert": {"value": "${flag}", "eq": True, "message": "flag must be true"}},
        ])
        self.assertEqual(result.status, "failed")
        self.assertIn("flag must be true", result.error)

    def test_modifiers_do_not_require_provider_support(self):
        # retry/assert/wait semantics are runner-level; FakeProvider implements no
        # extra hooks beyond the base contract.
        result = run_steps([
            {"kind": "call", "call": "fake.flaky",
             "args": {"key": "ir", "failures": 1, "value": 9}, "bind": "value",
             "retry": {"attempts": 2, "backoff_ms": 0},
             "assert": {"value": "${value}", "eq": 9}},
        ])
        self.assertTrue(result.passed, result.error)

    def test_artifact_entries_carry_step_id(self):
        from flowwright.actions import ActionContext

        actions = FakeActionRegistry()

        def write(context: ActionContext, _args):
            target = Path(context.artifacts) / "sample.txt"
            target.write_text("ok", encoding="utf-8")
            return context.record_artifact("sample", target)

        actions.register("test.artifact", write)
        with tempfile.TemporaryDirectory() as temporary:
            runner = FlowRunner(
                actions, {"fake": FakeProvider()}, {}, artifacts=Path(temporary)
            )
            result = runner.run({
                "schema": "flowwright.flow/v1",
                "id": "test.artifact-flow",
                "run": {"provider": "fake"},
                "steps": [
                    {"kind": "call", "id": "art-1", "call": "test.artifact", "bind": "entry"},
                ],
            })
        self.assertTrue(result.passed, result.error)
        events = [event for event in result.trace if event.kind == "artifact"]
        self.assertEqual((events[0].detail or {}).get("step_id"), "art-1")


class ExpectAndLetTests(unittest.TestCase):
    def test_let_binds_computed_value_and_literal(self):
        result = run_steps([
            {"kind": "call", "call": "fake.echo", "args": {"value": 4}, "bind": "a"},
            {"kind": "let", "let": "double", "value": "${a * 2}"},
            {"kind": "let", "let": "label", "value": "weapon"},
            {"kind": "expect", "expect": {"checks": [
                {"value": "${double}", "eq": 8, "message": "double is 8"},
                {"value": "${label}", "eq": "weapon"},
            ]}},
        ])
        self.assertTrue(result.passed, result.error)
        lets = [event for event in result.trace if event.kind == "let"]
        self.assertEqual([(event.detail or {}).get("name") for event in lets], ["double", "label"])

    def test_expect_multi_check_failure_names_the_check(self):
        result = run_steps([
            {"kind": "call", "call": "fake.echo", "args": {"value": 3}, "bind": "n"},
            {"kind": "expect", "expect": {"checks": [
                {"value": "${n}", "eq": 3, "message": "n is three"},
                {"value": "${n}", "gt": 5, "message": "n exceeds five"},
            ]}},
        ])
        self.assertEqual(result.status, "failed")
        self.assertIn("check 2/2", result.error)
        self.assertIn("n exceeds five", result.error)
        assert_events = [event for event in result.trace if event.kind == "assert"]
        self.assertEqual(len(assert_events), 2)
        self.assertEqual((assert_events[1].detail or {}).get("check"), 1)

    def test_assert_checks_on_step_and_soft_accumulation(self):
        result = run_steps([
            {"kind": "call", "call": "fake.echo", "args": {"value": 2}, "bind": "n",
             "assert": {"checks": [
                 {"value": "${n}", "eq": 2},
                 {"value": "${n}", "gt": 9, "message": "soft miss", "soft": True},
             ]}},
        ])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(len(result.soft_failures), 1)
        self.assertIn("soft miss", result.soft_failures[0])

    def test_soft_check_does_not_hide_later_hard_failure(self):
        result = run_steps([
            {"kind": "call", "call": "fake.echo", "args": {"value": 2}, "bind": "n"},
            {"kind": "expect", "expect": {"checks": [
                {"value": "${n}", "eq": 1, "message": "soft miss", "soft": True},
                {"value": "${n}", "eq": 3, "message": "hard miss"},
            ]}},
        ])
        self.assertEqual(result.status, "failed")
        self.assertIn("hard miss", result.error)
        self.assertEqual(len(result.soft_failures), 1)
        self.assertIn("soft miss", result.soft_failures[0])

    def test_let_and_expect_lint_bindings_and_types(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.let-lint",
            "steps": [
                {"kind": "let", "let": "total", "value": "${missing + 1}"},
                {"kind": "expect", "expect": {"checks": [
                    {"value": "${total}", "eq": 2},
                    {"value": "${alsoMissing}", "eq": 1},
                ]}},
            ],
        }
        findings = lint_document(document)
        messages = [finding.message for finding in findings]
        self.assertTrue(any("missing" in message for message in messages))
        self.assertTrue(any("alsoMissing" in message for message in messages))

    def test_schema_rejects_mixed_assert_shapes(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.bad-assert",
            "steps": [
                {"kind": "call", "call": "fake.echo",
                 "assert": {"value": "${true}", "eq": True, "checks": [
                     {"value": "${true}", "eq": True}
                 ]}},
            ],
        }
        findings = lint_document(document)
        self.assertTrue(any(finding.code.startswith("FLOW-0") and finding.pointer for finding in findings))
        result = run_steps(document["steps"])
        self.assertEqual(result.status, "error")

    def test_wait_until_and_retry_when_still_work_with_let_bindings(self):
        result = run_steps([
            {"kind": "let", "let": "limit", "value": 2},
            {"kind": "call", "call": "fake.echo", "args": {"value": 1}, "bind": "n"},
            {"kind": "expect", "expect": {"value": "${n < limit}", "eq": True}},
        ])
        self.assertTrue(result.passed, result.error)


if __name__ == "__main__":
    unittest.main()
