from __future__ import annotations

import threading
import time
import unittest

from flowwright.actions import ActionContext
from flowwright.errors import ActionError, ActionTimeout
from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.redaction import Redactor
from flowwright.runner import FlowRunner
from flowwright.trace import TraceWriter


def make_flow(steps, *, flow_id="test.flow", with_run=True, inputs=None, outputs=None,
              finally_steps=None, timeout_s=None, requirements=None):
    document = {"schema": "flowwright.flow/v1", "id": flow_id, "steps": steps}
    if with_run:
        document["run"] = {"provider": "fake"}
        if timeout_s is not None:
            document["run"]["timeout_s"] = timeout_s
        if requirements is not None:
            document["run"]["requirements"] = requirements
    if inputs is not None:
        document["inputs"] = inputs
    if outputs is not None:
        document["outputs"] = outputs
    if finally_steps is not None:
        document["finally"] = finally_steps
    return document


def run_flow(steps, *, flows=None, inputs=None, provider=None, actions=None, approvals=(),
             finally_steps=None, timeout_s=None, requirements=None, redactor=None,
             max_log_bytes=None):
    actions = actions or FakeActionRegistry()
    provider = provider or FakeProvider()
    runner = FlowRunner(
        actions,
        {"fake": provider},
        flows or {},
        approvals=approvals,
        redactor=redactor,
        max_log_bytes=max_log_bytes,
    )
    return runner.run(
        make_flow(
            steps,
            finally_steps=finally_steps,
            timeout_s=timeout_s,
            requirements=requirements,
        ),
        inputs=inputs,
    ), actions, provider


class CallTests(unittest.TestCase):
    def test_call_bind_and_assert(self):
        result, actions, provider = run_flow([
            {"call": "fake.echo", "args": {"value": 5}, "bind": "x",
             "assert": {"value": "${x}", "eq": 5}},
        ])
        self.assertTrue(result.passed, result.error)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(provider.calls, ["build", "setup", "open", "close"])
        self.assertEqual(actions.records, [])

    def test_unknown_action_is_an_error(self):
        result, _actions, _provider = run_flow([{"call": "missing.action"}])
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("unknown Action", result.error)

    def test_expression_error_is_an_error(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.echo", "args": {"value": "${missing}"}},
        ])
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)

    def test_action_schemas_are_checked_at_runtime(self):
        actions = FakeActionRegistry()
        actions.register(
            "test.needs",
            lambda _context, args: args["x"],
            args_schema={"type": "object", "required": ["x"]},
        )
        result, _actions, _provider = run_flow([{"call": "test.needs", "args": {}}], actions=actions)
        self.assertEqual(result.status, "error")
        self.assertIn("required property", result.error)

        actions.register(
            "test.number",
            lambda _context, _args: "not a number",
            result_schema={"type": "number"},
        )
        result, _actions, _provider = run_flow([{"call": "test.number"}], actions=actions)
        self.assertEqual(result.status, "error")
        self.assertIn("result", result.error)


class DangerTests(unittest.TestCase):
    def registry(self):
        actions = FakeActionRegistry()
        actions.register(
            "test.destroy",
            lambda _context, _args: "done",
            danger="destructive",
        )
        return actions

    def test_destructive_action_requires_explicit_approval(self):
        result, _actions, _provider = run_flow(
            [{"call": "test.destroy"}], actions=self.registry()
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("not approved", result.error)

    def test_approval_runs_the_action(self):
        result, _actions, _provider = run_flow(
            [{"call": "test.destroy"}], actions=self.registry(), approvals=("test.destroy",)
        )
        self.assertTrue(result.passed, result.error)


class SelectTests(unittest.TestCase):
    def test_expand_where_and_limit(self):
        items = [
            {"widgets": [{"id": "a"}, {"id": "b"}]},
            {"widgets": [{"id": "c"}]},
        ]
        result, actions, _provider = run_flow([
            {"call": "fake.list", "args": {"items": items}, "bind": "ui"},
            {"select": {"from": "${ui}", "expand": "widgets",
                        "where": "${item.id != 'b'}", "limit": 2}, "bind": "selected"},
            {"call": "fake.record", "args": {"value": "${selected}"}},
        ])
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions.records, [[{"id": "a"}, {"id": "c"}]])

    def test_from_must_be_a_list(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.echo", "args": {"value": 3}, "bind": "x"},
            {"select": {"from": "${x}"}},
        ])
        self.assertEqual(result.status, "error")
        self.assertIn("did not produce a list", result.error)


class ControlFlowTests(unittest.TestCase):
    def test_if_runs_then_and_else(self):
        result, actions, _provider = run_flow([
            {"if": "${true}", "then": [{"call": "fake.record", "args": {"value": "then"}}],
             "else": [{"call": "fake.record", "args": {"value": "else"}}]},
            {"if": "${false}", "then": [{"call": "fake.record", "args": {"value": "wrong"}}],
             "else": [{"call": "fake.record", "args": {"value": "else"}}]},
        ])
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions.records, ["then", "else"])

    def test_if_binding_does_not_leak(self):
        result, _actions, _provider = run_flow([
            {"if": "${true}", "then": [{"call": "fake.echo", "args": {"value": 1}, "bind": "branch"}]},
            {"call": "fake.record", "args": {"value": "${branch}"}},
        ])
        self.assertEqual(result.status, "error")
        self.assertIn("unknown variable", result.error)

    def test_foreach_binds_item_per_iteration(self):
        result, actions, _provider = run_flow([
            {"call": "fake.list", "args": {"items": [1, 2, 3]}, "bind": "items"},
            {"foreach": "${items}", "as": "item", "max_iterations": 3,
             "steps": [{"call": "fake.record", "args": {"value": "${item}"}}]},
        ])
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions.records, [1, 2, 3])

    def test_foreach_respects_max_iterations(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.list", "args": {"items": [1, 2, 3]}, "bind": "items"},
            {"foreach": "${items}", "as": "item", "max_iterations": 2, "steps": []},
        ])
        self.assertEqual(result.status, "error")
        self.assertIn("max_iterations", result.error)

    def test_parallel_runs_branches_and_does_not_leak_bindings(self):
        result, actions, _provider = run_flow([
            {"parallel": {"branches": [
                [{"call": "fake.echo", "args": {"value": "a"}, "bind": "branch"}],
                [{"call": "fake.record", "args": {"value": "b"}}],
            ]}},
        ])
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions.records, ["b"])

        leaked, _actions, _provider = run_flow([
            {"parallel": {"branches": [
                [{"call": "fake.echo", "args": {"value": "a"}, "bind": "branch"}],
            ]}},
            {"call": "fake.record", "args": {"value": "${branch}"}},
        ])
        self.assertEqual(leaked.status, "error")
        self.assertIn("unknown variable", leaked.error)

    def test_parallel_failure_propagates(self):
        result, _actions, _provider = run_flow([
            {"parallel": {"branches": [
                [{"call": "fake.fail", "args": {"category": "assertion"}}],
                [{"call": "fake.record", "args": {"value": "still-runs"}}],
            ]}},
        ])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("fake failure", result.error)


class CallFlowTests(unittest.TestCase):
    def setUp(self):
        self.login = {
            "schema": "flowwright.flow/v1",
            "id": "login",
            "inputs": {
                "type": "object",
                "properties": {"user": {"type": "string"}},
                "required": ["user"],
            },
            "outputs": {
                "type": "object",
                "properties": {"session": {"type": "object"}},
            },
            "steps": [
                {"call": "fake.echo", "args": {"value": {"user": "${inputs.user}"}}, "bind": "session"},
            ],
        }

    def test_inputs_and_outputs_map_across_flows(self):
        result, actions, _provider = run_flow([
            {"call_flow": "login", "inputs": {"user": "admin"},
             "outputs": {"session": "session"}},
            {"call": "fake.record", "args": {"value": "${session}"}},
        ], flows={"login": self.login})
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions.records, [{"user": "admin"}])

    def test_missing_required_input_is_an_error(self):
        result, _actions, _provider = run_flow([
            {"call_flow": "login", "inputs": {}},
        ], flows={"login": self.login})
        self.assertEqual(result.status, "error")
        self.assertIn("'user' is a required property", result.error)

    def test_target_with_run_cannot_be_called(self):
        runnable = make_flow([], flow_id="runnable")
        result, _actions, _provider = run_flow([
            {"call_flow": "runnable"},
        ], flows={"runnable": runnable})
        self.assertEqual(result.status, "error")
        self.assertIn("has run", result.error)

    def test_unknown_output_is_an_error(self):
        result, _actions, _provider = run_flow([
            {"call_flow": "login", "inputs": {"user": "admin"},
             "outputs": {"missing": "x"}},
        ], flows={"login": self.login})
        self.assertEqual(result.status, "error")
        self.assertIn("has no output", result.error)

    def test_declared_output_must_be_bound(self):
        broken = {
            "schema": "flowwright.flow/v1",
            "id": "broken",
            "outputs": {"type": "object", "properties": {"session": {"type": "object"}}},
            "steps": [],
        }
        result, _actions, _provider = run_flow([
            {"call_flow": "broken"},
        ], flows={"broken": broken})
        self.assertEqual(result.status, "error")
        self.assertIn("did not bind declared output", result.error)

    def test_output_schema_is_checked(self):
        wrong_type = {
            "schema": "flowwright.flow/v1",
            "id": "wrong_type",
            "outputs": {"type": "object", "properties": {"session": {"type": "string"}}},
            "steps": [{"call": "fake.echo", "args": {"value": {"user": "admin"}}, "bind": "session"}],
        }
        result, _actions, _provider = run_flow([
            {"call_flow": "wrong_type"},
        ], flows={"wrong_type": wrong_type})
        self.assertEqual(result.status, "error")
        self.assertIn("outputs", result.error)


class AssertTests(unittest.TestCase):
    def assert_case(self, actual, predicate, expected):
        result, _actions, _provider = run_flow([
            {"call": "fake.echo", "args": {"value": actual}, "bind": "value",
             "assert": {"value": "${value}", predicate: expected}},
        ])
        return result

    def test_predicates(self):
        cases = [
            ("eq", 3, 3),
            ("ne", 3, 4),
            ("lt", 2, 3),
            ("le", 3, 3),
            ("gt", 4, 3),
            ("ge", 3, 3),
            ("contains", [1, 2], 2),
            ("contains", "abc", "b"),
            ("regex", "abc123", "[0-9]+"),
            ("in_range", 5, [1, 10]),
            ("one_of", 2, [1, 2, 3]),
        ]
        for predicate, actual, expected in cases:
            with self.subTest(predicate=predicate):
                self.assertTrue(self.assert_case(actual, predicate, expected).passed)

    def test_failed_assert_is_a_case_failure(self):
        result = self.assert_case(3, "eq", 4)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.error_category, "assertion")

    def test_soft_assertions_continue_and_collect_all_failures(self):
        result, actions, _provider = run_flow([
            {"call": "fake.echo", "args": {"value": 1}, "bind": "a",
             "assert": {"value": "${a}", "eq": 2, "message": "first soft", "soft": True}},
            {"call": "fake.record", "args": {"value": "continued"}},
            {"call": "fake.echo", "args": {"value": 2}, "bind": "b",
             "assert": {"value": "${b}", "eq": 3, "message": "second soft", "soft": True}},
        ])
        self.assertEqual(actions.records, ["continued"])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.error_category, "assertion")
        self.assertEqual(result.soft_failures, ("first soft", "second soft"))
        self.assertIn("first soft", result.error)
        self.assertIn("second soft", result.error)
        failed = [
            event for event in result.trace
            if event.kind == "assert" and event.status == "failed"
        ]
        self.assertEqual(len(failed), 2)
        self.assertTrue(all(event.detail["soft"] is True for event in failed))
        step_ends = {
            event.pointer: event for event in result.trace if event.kind == "step.end"
        }
        self.assertEqual(step_ends["/steps/0"].status, "failed")
        self.assertEqual(step_ends["/steps/1"].status, "ok")
        self.assertEqual(step_ends["/steps/2"].status, "failed")

    def test_soft_assert_pass_and_hard_failure_interaction(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.echo", "args": {"value": 1}, "bind": "a",
             "assert": {"value": "${a}", "eq": 1, "soft": True}},
        ])
        self.assertTrue(result.passed, result.error)
        self.assertEqual(result.soft_failures, ())

        result, _actions, _provider = run_flow([
            {"call": "fake.echo", "args": {"value": 1}, "bind": "a",
             "assert": {"value": "${a}", "eq": 2, "message": "soft first", "soft": True}},
            {"call": "fake.fail", "args": {"message": "hard failure"}},
        ])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("hard failure", result.error)
        self.assertEqual(result.soft_failures, ("soft first",))

    def test_soft_assertion_in_finally_is_collected(self):
        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            finally_steps=[{
                "call": "fake.echo",
                "args": {"value": "cleanup"},
                "bind": "value",
                "assert": {
                    "value": "${value}", "eq": "expected",
                    "message": "cleanup soft", "soft": True,
                },
            }],
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.error_category, "assertion")
        self.assertIsNone(result.cleanup_error)
        self.assertEqual(result.soft_failures, ("cleanup soft",))
        self.assertIn("cleanup soft", result.error)


class RetryTests(unittest.TestCase):
    def test_retry_reaches_success(self):
        result, actions, _provider = run_flow([
            {"call": "fake.flaky", "args": {"failures": 2, "value": "ok"}, "bind": "value",
             "retry": {"attempts": 3}, "assert": {"value": "${value}", "eq": "ok"}},
        ])
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions._flaky_counts["default"], 3)

    def test_retry_exhaustion(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.flaky", "args": {"failures": 5, "value": "ok"},
             "retry": {"attempts": 2}},
        ])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("retry exhausted", result.error)

    def test_retry_timeout(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.fail", "args": {"category": "assertion"},
             "retry": {"timeout_s": 0.02, "backoff_ms": 5}},
        ])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("timed out", result.error)

    def test_environment_failure_is_an_error(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.fail", "args": {"category": "environment"}},
        ])
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.error_category, "environment")

    def test_retry_environment_exhaustion_preserves_category(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.fail", "args": {"category": "environment"},
             "retry": {"attempts": 2}},
        ])
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.error_category, "environment")

    def test_retry_on_category_allows_matching_failure(self):
        attempts = []
        actions = FakeActionRegistry()

        def fail_once(_context, _args):
            attempts.append(1)
            if len(attempts) == 1:
                raise ActionError("assertion", "transient assertion")
            return "ok"

        actions.register("test.fail_once", fail_once)
        result, _actions, _provider = run_flow(
            [{"call": "test.fail_once", "retry": {"attempts": 3, "on": ["assertion"]}}],
            actions=actions,
        )
        self.assertTrue(result.passed, result.error)
        self.assertEqual(len(attempts), 2)

    def test_retry_on_category_stops_with_original_error(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.fail", "args": {"category": "environment", "message": "env broke"},
             "retry": {"attempts": 3, "on": ["assertion"]}},
        ])
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "environment")
        self.assertEqual(result.error, "env broke")
        self.assertEqual(
            len([event for event in result.trace if event.kind == "retry.attempt"]), 1
        )
        stops = [event for event in result.trace if event.kind == "retry.stop"]
        self.assertEqual(stops[0].detail["reason"], "category")

    def test_retry_when_predicate_controls_retry(self):
        result, actions, _provider = run_flow([
            {"call": "fake.flaky",
             "args": {"failures": 1, "message": "transient", "value": "ok"},
             "retry": {
                 "attempts": 3,
                 "when": "${error.message.contains('transient')}",
             }},
        ])
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions._flaky_counts["default"], 2)

        result, _actions, _provider = run_flow([
            {"call": "fake.fail", "args": {"message": "permanent"}},
            {"call": "fake.echo", "args": {"value": 1}},
        ])
        self.assertEqual(result.error, "permanent")

        result, actions, _provider = run_flow([
            {"call": "fake.flaky",
             "args": {"failures": 1, "message": "permanent", "value": "ok"},
             "retry": {
                 "attempts": 3,
                 "when": "${error.message.contains('transient')}",
             }},
        ])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_category, "assertion")
        self.assertEqual(result.error, "permanent")
        self.assertEqual(actions._flaky_counts["default"], 1)
        stops = [event for event in result.trace if event.kind == "retry.stop"]
        self.assertEqual(stops[0].detail["reason"], "predicate")

    def test_retry_when_can_use_attempt_number(self):
        attempts = []
        actions = FakeActionRegistry()

        def always_fail(_context, _args):
            attempts.append(1)
            raise ActionError("assertion", "keeps failing")

        actions.register("test.always_fail", always_fail)
        result, _actions, _provider = run_flow(
            [{
                "call": "test.always_fail",
                "retry": {"attempts": 5, "when": "${attempt < 2}"},
            }],
            actions=actions,
        )
        self.assertEqual(len(attempts), 2)
        self.assertEqual(result.error, "keeps failing")
        stops = [event for event in result.trace if event.kind == "retry.stop"]
        self.assertEqual(stops[-1].detail["reason"], "predicate")

    def test_retry_when_must_evaluate_to_boolean(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.fail", "args": {"category": "assertion"},
             "retry": {"attempts": 2, "when": "${error.category}"}},
        ])
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "infrastructure")
        self.assertIn("boolean", result.error)

    def test_retry_validation_and_step_timeout_interaction(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.echo", "args": {"value": 1},
             "retry": {"attempts": 2, "on": ["timeout"]}},
        ])
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "infrastructure")
        self.assertIn("retry/on", result.error)

        attempts = []
        actions = FakeActionRegistry()

        def fail_fast(_context, _args):
            attempts.append(1)
            raise ActionError("assertion", "still failing")

        actions.register("test.fail_fast", fail_fast)
        started = time.monotonic()
        result, _actions, _provider = run_flow(
            [{
                "call": "test.fail_fast",
                "timeout_s": 0.04,
                "retry": {"attempts": 5, "timeout_s": 1.0, "backoff_ms": 100},
            }],
            actions=actions,
        )
        elapsed = time.monotonic() - started
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "timeout")
        self.assertEqual(result.exit_code, 2)
        self.assertLess(elapsed, 0.4)
        self.assertGreaterEqual(len(attempts), 1)
        self.assertIn("timeout", [event.kind for event in result.trace])


class CaptureProvider(FakeProvider):
    def __init__(self, capture_error=None, abort_error=None):
        super().__init__()
        self.events = []
        self.failure = None
        self.abort_reason = None
        self.capture_error = capture_error
        self.abort_error = abort_error

    def open(self, run):
        self.events.append("open")
        return super().open(run)

    def abort(self, session, reason):
        self.events.append("abort")
        self.abort_reason = reason
        if self.abort_error is not None:
            raise self.abort_error

    def capture_failure(self, session, failure):
        self.events.append("capture")
        self.failure = failure
        if self.capture_error is not None:
            raise self.capture_error
        return {"screenshot": "failure.png"}

    def close(self, session):
        self.events.append("close")
        return super().close(session)


class LifecycleTests(unittest.TestCase):
    def test_finally_runs_after_steps_before_close(self):
        result, actions, provider = run_flow(
            [{"call": "fake.record", "args": {"value": "main"}}],
            finally_steps=[{"call": "fake.record", "args": {"value": "cleanup"}}],
        )
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions.records, ["main", "cleanup"])
        self.assertEqual(provider.calls, ["build", "setup", "open", "close"])
        kinds = [(event.kind, event.pointer) for event in result.trace]
        finally_index = kinds.index(("step.start", "/finally/0"))
        close_index = kinds.index(("provider.close", ""))
        self.assertLess(finally_index, close_index)
        self.assertEqual(result.cleanup_error, None)

    def test_finally_runs_on_assertion_failure_and_preserves_it(self):
        result, actions, _provider = run_flow(
            [{"call": "fake.fail", "args": {"message": "main failed"}}],
            finally_steps=[{"call": "fake.record", "args": {"value": "cleanup"}}],
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.error_category, "assertion")
        self.assertIn("main failed", result.error)
        self.assertEqual(actions.records, ["cleanup"])
        self.assertIsNone(result.cleanup_error)

    def test_finally_failure_after_success_is_the_outcome(self):
        result, _actions, _provider = run_flow(
            [{"call": "fake.record", "args": {"value": "main"}}],
            finally_steps=[{"call": "fake.fail", "args": {"category": "environment",
                                                          "message": "cleanup failed"}}],
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.error_category, "environment")
        self.assertIn("cleanup failed", result.error)
        self.assertEqual(result.cleanup_category, "environment")
        self.assertIn("cleanup failed", result.cleanup_error)

    def test_primary_failure_wins_over_finally_failure(self):
        result, _actions, _provider = run_flow(
            [{"call": "fake.fail", "args": {"message": "main failed"}}],
            finally_steps=[{"call": "fake.fail", "args": {"category": "environment",
                                                          "message": "cleanup failed"}}],
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.error_category, "assertion")
        self.assertIn("main failed", result.error)
        self.assertEqual(result.cleanup_category, "environment")
        self.assertIn("cleanup failed", result.cleanup_error)

    def test_capture_failure_runs_before_finally_and_close(self):
        provider = CaptureProvider()
        result, actions, _provider = run_flow(
            [{"call": "fake.fail", "args": {"message": "main failed"}}],
            finally_steps=[{"call": "fake.record", "args": {"value": "cleanup"}}],
            provider=provider,
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.failure_capture, {"screenshot": "failure.png"})
        self.assertEqual(provider.events, ["open", "capture", "close"])
        self.assertEqual(actions.records, ["cleanup"])
        trace = [(event.kind, event.pointer) for event in result.trace]
        capture_index = trace.index(("provider.capture_failure", ""))
        finally_index = trace.index(("step.start", "/finally/0"))
        close_index = trace.index(("provider.close", ""))
        self.assertLess(capture_index, finally_index)
        self.assertLess(finally_index, close_index)
        self.assertIsNotNone(provider.failure)
        self.assertEqual(provider.failure.flow_id, "test.flow")
        self.assertEqual(provider.failure.error_category, "assertion")
        self.assertEqual(provider.failure.exit_code, 1)
        self.assertIn("main failed", provider.failure.error)

    def test_capture_failure_error_does_not_mask_primary_failure(self):
        provider = CaptureProvider(capture_error=RuntimeError("capture broke"))
        result, actions, _provider = run_flow(
            [{"call": "fake.fail", "args": {"message": "main failed"}}],
            finally_steps=[{"call": "fake.record", "args": {"value": "cleanup"}}],
            provider=provider,
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.error_category, "assertion")
        self.assertIn("main failed", result.error)
        self.assertIsNone(result.failure_capture)
        self.assertEqual(actions.records, ["cleanup"])
        capture_events = [event for event in result.trace if event.kind == "provider.capture_failure"]
        self.assertEqual(len(capture_events), 1)
        self.assertEqual(capture_events[0].status, "error")
        self.assertIn("capture broke", capture_events[0].detail["error"])

    def test_redactor_and_log_limit_reach_action_and_failure_context(self):
        redactor = Redactor.from_config({"keys": ["custom"], "patterns": []})
        seen = {}
        actions = FakeActionRegistry()

        def probe(context, _args):
            seen["redactor"] = context.redactor
            return None

        actions.register("test.probe", probe)
        result, _actions, provider = run_flow(
            [{"call": "test.probe"}, {"call": "fake.fail", "args": {"message": "boom"}}],
            actions=actions,
            provider=CaptureProvider(),
            redactor=redactor,
            max_log_bytes=321,
        )
        self.assertFalse(result.passed)
        self.assertIs(seen["redactor"], redactor)
        self.assertIs(provider.failure.redactor, redactor)
        self.assertEqual(provider.failure.max_log_bytes, 321)

    def test_capture_failure_is_skipped_on_success(self):
        provider = CaptureProvider()
        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            finally_steps=[{"call": "fake.record", "args": {"value": "cleanup"}}],
            provider=provider,
        )
        self.assertTrue(result.passed, result.error)
        self.assertIsNone(result.failure_capture)
        self.assertEqual(provider.events, ["open", "close"])
        self.assertIsNone(provider.failure)

    def test_capture_failure_runs_for_finally_only_failure(self):
        provider = CaptureProvider()
        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            finally_steps=[{"call": "fake.fail", "args": {"message": "cleanup failed"}}],
            provider=provider,
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.failure_capture, {"screenshot": "failure.png"})
        self.assertEqual(provider.events, ["open", "capture", "close"])
        self.assertIn("cleanup failed", provider.failure.error)

    def test_finally_is_skipped_when_provider_open_fails(self):
        class OpenFails(FakeProvider):
            def open(self, run):
                raise ActionError("environment", "cannot open")

        result, actions, _provider = run_flow(
            [{"call": "fake.record", "args": {"value": "main"}}],
            finally_steps=[{"call": "fake.record", "args": {"value": "cleanup"}}],
            provider=OpenFails(),
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "environment")
        self.assertEqual(actions.records, [])

    def test_trace_and_close(self):
        result, _actions, provider = run_flow([
            {"call": "fake.echo", "args": {"value": 1}},
        ])
        kinds = [event.kind for event in result.trace]
        for expected in ("flow.start", "provider.build", "provider.setup", "provider.open",
                         "step.start", "action", "step.end", "provider.close", "flow.end"):
            self.assertIn(expected, kinds)
        self.assertTrue(result.close.clean)
        self.assertTrue(provider.session.closed)

    def test_close_failure_is_an_error(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.echo", "args": {"value": 1}},
        ], provider=FakeProvider(close_clean=False))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.error_category, "environment")
        self.assertIn("close failed", result.error)


class TimeoutTests(unittest.TestCase):
    def test_action_context_exposes_deadline_and_cancel(self):
        seen = {}
        actions = FakeActionRegistry()

        def inspect(context, args):
            seen["deadline"] = context.deadline
            seen["cancel"] = context.cancel
            seen["cancelled"] = context.cancelled
            seen["remaining"] = context.remaining_s
            context.check_active()
            return args["value"]

        actions.register("test.inspect", inspect)
        result, _actions, _provider = run_flow(
            [{"call": "test.inspect", "args": {"value": 7}, "bind": "seen"}],
            actions=actions,
            timeout_s=1.0,
        )
        self.assertTrue(result.passed, result.error)
        self.assertIsInstance(seen["deadline"], float)
        self.assertIsInstance(seen["cancel"], threading.Event)
        self.assertFalse(seen["cancelled"])
        self.assertGreater(seen["remaining"], 0.0)

    def test_action_context_check_active_rejects_expired_deadline_and_cancel(self):
        trace = TraceWriter()
        expired = ActionContext(
            session=None,
            flow_id="test.flow",
            pointer="/steps/0",
            trace=trace,
            deadline=time.monotonic() - 1,
        )
        with self.assertRaises(ActionTimeout) as caught:
            expired.check_active()
        self.assertEqual(caught.exception.category, "timeout")

        cancel = threading.Event()
        cancel.set()
        cancelled = ActionContext(
            session=None,
            flow_id="test.flow",
            pointer="/steps/0",
            trace=trace,
            cancel=cancel,
        )
        with self.assertRaises(ActionTimeout) as caught:
            cancelled.check_active()
        self.assertIn("cancelled", str(caught.exception))

    def test_step_timeout_blocks_action_and_aborts_provider(self):
        provider = CaptureProvider()
        started = time.monotonic()
        result, _actions, _provider = run_flow(
            [{"call": "fake.sleep", "args": {"seconds": 0.5}, "timeout_s": 0.02}],
            provider=provider,
        )
        elapsed = time.monotonic() - started
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.error_category, "timeout")
        self.assertIn("timed out", result.error)
        self.assertLess(elapsed, 0.3)
        self.assertEqual(provider.events, ["open", "abort", "capture", "close"])
        self.assertIn("timed out", provider.abort_reason)
        self.assertEqual(provider.failure.error_category, "timeout")
        timeout_events = [event for event in result.trace if event.kind == "timeout"]
        self.assertEqual(len(timeout_events), 1)
        self.assertEqual(timeout_events[0].pointer, "/steps/0")
        self.assertEqual(timeout_events[0].status, "error")
        step_end = [event for event in result.trace if event.kind == "step.end"][-1]
        self.assertEqual(step_end.pointer, "/steps/0")
        self.assertEqual(step_end.status, "error")
        self.assertIn("timed out", step_end.detail["error"])

    def test_flow_timeout_bounds_run_and_skips_later_steps(self):
        provider = CaptureProvider()
        result, actions, _provider = run_flow(
            [
                {"call": "fake.echo", "args": {"value": "first"}, "bind": "first"},
                {"call": "fake.sleep", "args": {"seconds": 0.5}},
                {"call": "fake.record", "args": {"value": "never"}},
            ],
            timeout_s=0.05,
            provider=provider,
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "timeout")
        self.assertEqual(actions.records, [])
        self.assertIn("abort", provider.events)
        started_pointers = [event.pointer for event in result.trace if event.kind == "step.start"]
        self.assertNotIn("/steps/2", started_pointers)
        self.assertEqual(len([event for event in result.trace if event.kind == "timeout"]), 1)

    def test_flow_timeout_still_runs_finally_with_grace(self):
        provider = CaptureProvider()
        result, actions, _provider = run_flow(
            [{"call": "fake.sleep", "args": {"seconds": 0.5}}],
            timeout_s=0.02,
            finally_steps=[{"call": "fake.record", "args": {"value": "cleanup"}}],
            provider=provider,
        )
        self.assertEqual(result.error_category, "timeout")
        self.assertEqual(actions.records, ["cleanup"])
        self.assertIsNone(result.cleanup_error)
        self.assertEqual(provider.events, ["open", "abort", "capture", "close"])
        trace = [(event.kind, event.pointer) for event in result.trace]
        self.assertIn(("step.start", "/finally/0"), trace)
        self.assertLess(trace.index(("step.start", "/finally/0")), trace.index(("provider.close", "")))

    def test_finally_timeout_is_a_cleanup_error(self):
        provider = CaptureProvider()
        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            finally_steps=[
                {"call": "fake.sleep", "args": {"seconds": 0.5}, "timeout_s": 0.02}
            ],
            provider=provider,
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.error_category, "timeout")
        self.assertEqual(result.cleanup_category, "timeout")
        self.assertIn("timed out", result.cleanup_error)
        self.assertIn("timed out", result.error)
        self.assertEqual(provider.events, ["open", "abort", "capture", "close"])
        timeout_event = next(event for event in result.trace if event.kind == "timeout")
        self.assertEqual(timeout_event.pointer, "/finally/0")

    def test_step_timeout_covers_retries(self):
        attempts = []
        actions = FakeActionRegistry()

        def slow(_context, _args):
            attempts.append(1)
            time.sleep(0.5)
            return "done"

        actions.register("test.slow", slow)
        result, _actions, _provider = run_flow(
            [
                {
                    "call": "test.slow",
                    "timeout_s": 0.03,
                    "retry": {"attempts": 5},
                }
            ],
            actions=actions,
            provider=CaptureProvider(),
        )
        self.assertEqual(result.error_category, "timeout")
        self.assertEqual(len(attempts), 1)
        step_events = [event for event in result.trace if event.pointer == "/steps/0"]
        self.assertEqual(len([event for event in step_events if event.kind == "retry.attempt"]), 1)
        self.assertIn("retry.failure", [event.kind for event in step_events])

    def test_flow_timeout_includes_provider_open(self):
        class SlowOpen(CaptureProvider):
            def open(self, run):
                time.sleep(0.05)
                return super().open(run)

        provider = SlowOpen()
        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            timeout_s=0.01,
            provider=provider,
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "timeout")
        self.assertEqual(provider.events, ["open", "abort", "capture", "close"])
        self.assertEqual(result.failure_capture, {"screenshot": "failure.png"})

    def test_provider_abort_error_does_not_mask_timeout(self):
        provider = CaptureProvider(abort_error=RuntimeError("abort broke"))
        result, _actions, _provider = run_flow(
            [{"call": "fake.sleep", "args": {"seconds": 0.5}, "timeout_s": 0.02}],
            provider=provider,
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.error_category, "timeout")
        self.assertEqual(provider.events, ["open", "abort", "capture", "close"])
        abort_events = [event for event in result.trace if event.kind == "provider.abort"]
        self.assertEqual(len(abort_events), 1)
        self.assertEqual(abort_events[0].status, "error")
        self.assertIn("abort broke", abort_events[0].detail["error"])

    def test_parallel_sibling_timeout_cancels_blocking_branch(self):
        provider = CaptureProvider()
        started = time.monotonic()
        result, _actions, _provider = run_flow(
            [
                {
                    "parallel": {
                        "branches": [
                            [
                                {
                                    "call": "fake.sleep",
                                    "args": {"seconds": 0.1},
                                    "timeout_s": 0.01,
                                }
                            ],
                            [{"call": "fake.sleep", "args": {"seconds": 0.5}}],
                        ]
                    }
                }
            ],
            provider=provider,
        )
        elapsed = time.monotonic() - started
        self.assertEqual(result.error_category, "timeout")
        self.assertLess(elapsed, 0.25)
        self.assertEqual(provider.events, ["open", "abort", "capture", "close"])

    def test_non_positive_timeouts_are_configuration_errors(self):
        result, _actions, _provider = run_flow([], timeout_s=0)
        self.assertEqual(result.status, "error")
        self.assertIn("run.timeout_s must be positive", result.error)

        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "timeout_s": 0}]
        )
        self.assertEqual(result.status, "error")
        self.assertIn("/steps/0/timeout_s: must be positive", result.error)


class RequirementTests(unittest.TestCase):
    def test_supported_requirement_runs_after_trace_event(self):
        result, _actions, provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            requirements=["fake"],
        )
        self.assertTrue(result.passed, result.error)
        self.assertEqual(provider.calls, ["build", "setup", "open", "close"])
        requirement_events = [event for event in result.trace if event.kind == "requirement"]
        self.assertEqual(len(requirement_events), 1)
        self.assertEqual(requirement_events[0].detail, {"name": "fake"})
        kinds = [event.kind for event in result.trace]
        self.assertLess(kinds.index("requirement"), kinds.index("provider.build"))

    def test_unsatisfied_requirement_fails_before_provider_build(self):
        result, _actions, provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            requirements=["missing-capability"],
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.error_category, "environment")
        self.assertIn("missing-capability", result.error)
        self.assertEqual(provider.calls, [])
        requirement_events = [event for event in result.trace if event.kind == "requirement"]
        self.assertEqual(len(requirement_events), 1)
        self.assertEqual(requirement_events[0].status, "error")
        self.assertIn("reason", requirement_events[0].detail)

    def test_provider_requirement_hook_can_accept_or_reason(self):
        class GatedProvider(FakeProvider):
            def check_requirement(self, requirement, run):
                if requirement == "gated":
                    return None
                if requirement == "reasoned":
                    return "gpu is unavailable"
                return False

        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            provider=GatedProvider(),
            requirements=["gated"],
        )
        self.assertTrue(result.passed, result.error)
        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            provider=GatedProvider(),
            requirements=["reasoned"],
        )
        self.assertEqual(result.error_category, "environment")
        self.assertIn("gpu is unavailable", result.error)
        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            provider=GatedProvider(),
            requirements=["rejected"],
        )
        self.assertEqual(result.error_category, "environment")
        self.assertIn("rejected", result.error)

    def test_invalid_requirement_name_is_a_flow_error(self):
        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            requirements=["Not Valid"],
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "infrastructure")
        self.assertIn("invalid requirement", result.error)


class ProviderLifecycleHookTests(unittest.TestCase):
    def test_execution_context_is_injected_into_provider_run(self):
        captured = []

        class CapturingProvider(FakeProvider):
            def open(self, run):
                captured.append(run.get("__flowwright_execution"))
                return super().open(run)

        actions = FakeActionRegistry()
        actions.register("test.noop", lambda _context, _args: "ok", description="No-op.")
        runner = FlowRunner(
            actions,
            {"fake": CapturingProvider()},
            {},
            execution_context={
                "origin": "console",
                "pid": 4321,
                "job_id": "batch-1",
                "flow_index": 2,
                "flow_total": 5,
            },
        )
        result = runner.run(make_flow([{"call": "test.noop"}]))
        self.assertTrue(result.passed, result.error)
        self.assertEqual(captured, [{
            "origin": "console",
            "pid": 4321,
            "job_id": "batch-1",
            "flow_index": 2,
            "flow_total": 5,
            "flow_id": "test.flow",
        }])

    def test_prepare_runs_after_open_before_steps_and_session_report_is_recorded(self):
        events = []

        class PreparedProvider(FakeProvider):
            def open(self, run):
                events.append("open")
                return super().open(run)

            def prepare(self, session, run):
                events.append(("prepare", session.identifier))

            def session_report(self, session):
                return {
                    "reused": True,
                    "endpoint": "http://127.0.0.1:8731",
                    "pid": 42,
                    "ownership": "external",
                    "keep_alive": True,
                    "idle_deadline_s": 600,
                }

            def close(self, session):
                events.append("close")
                return super().close(session)

        actions = FakeActionRegistry()

        def record(_context, _args):
            events.append("step")
            return "ok"

        actions.register("test.record", record, description="Record the step event.")
        result, _actions, _provider = run_flow(
            [{"call": "test.record"}],
            actions=actions,
            provider=PreparedProvider(),
        )
        self.assertTrue(result.passed, result.error)
        self.assertEqual(events, ["open", ("prepare", 1), "step", "close"])
        sessions = [event for event in result.trace if event.kind == "provider.session"]
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].detail["reused"], True)
        self.assertEqual(sessions[0].detail["pid"], 42)
        self.assertEqual(sessions[0].detail["ownership"], "external")
        self.assertEqual(result.contexts[0].session_report["keep_alive"], True)
        kinds = [event.kind for event in result.trace]
        self.assertLess(kinds.index("provider.open"), kinds.index("provider.prepare"))
        self.assertLess(kinds.index("provider.prepare"), kinds.index("provider.session"))
        self.assertLess(kinds.index("provider.session"), kinds.index("step.start"))

    def test_session_report_is_refreshed_after_close_for_final_idle_deadline(self):
        class ReleasingProvider(FakeProvider):
            def session_report(self, session):
                return {
                    "pid": 7,
                    "lease_released": bool(getattr(session, "released", False)),
                    "idle_deadline_unix": getattr(session, "deadline", None),
                }

            def close(self, session):
                session.released = True
                session.deadline = 1234.5
                return super().close(session)

        result, _actions, _provider = run_flow(
            [{"call": "fake.echo", "args": {"value": 1}}],
            provider=ReleasingProvider(),
        )
        self.assertTrue(result.passed, result.error)
        self.assertEqual(result.contexts[0].session_report["lease_released"], True)
        self.assertEqual(result.contexts[0].session_report["idle_deadline_unix"], 1234.5)
        sessions = [event for event in result.trace if event.kind == "provider.session"]
        self.assertEqual(len(sessions), 2)
        self.assertFalse(sessions[0].detail["lease_released"])
        self.assertEqual(sessions[1].detail["phase"], "close")
        self.assertEqual(sessions[1].detail["idle_deadline_unix"], 1234.5)


        events = []

        class FailingPrepare(FakeProvider):
            def prepare(self, session, run):
                events.append("prepare")
                raise ActionError("environment", "reset failed")

            def close(self, session):
                events.append("close")
                return super().close(session)

        result, actions, provider = run_flow(
            [{"call": "fake.record", "args": {"value": "must-not-run"}}],
            provider=FailingPrepare(),
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "environment")
        self.assertIn("reset failed", result.error)
        self.assertEqual(actions.records, [])
        self.assertEqual(events, ["prepare", "close"])
        self.assertIsNotNone(result.close)
        self.assertTrue(result.close.clean)
        prepare_events = [e for e in result.trace if e.kind == "provider.prepare"]
        self.assertEqual(prepare_events[-1].status, "error")
        self.assertIn("reset failed", prepare_events[-1].detail["error"])

    def test_provider_without_hooks_keeps_default_noop_behavior(self):
        result, _actions, _provider = run_flow([
            {"call": "fake.echo", "args": {"value": 1}},
        ])
        self.assertTrue(result.passed, result.error)
        self.assertEqual(
            [event.kind for event in result.trace if event.kind == "provider.session"], []
        )
        self.assertIsNone(result.contexts[0].session_report)

if __name__ == "__main__":
    unittest.main()
