from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.runner import FlowRunner
from flowwright.workspace import load_workspace


def run_flow(
    steps,
    *,
    flows=None,
    provider=None,
    actions=None,
    finally_steps=None,
):
    document = {
        "schema": "flowwright.flow/v1",
        "id": "test.wait",
        "run": {"provider": "fake"},
        "steps": steps,
    }
    if finally_steps is not None:
        document["finally"] = finally_steps
    actions = actions or FakeActionRegistry()
    provider = provider or FakeProvider()
    runner = FlowRunner(
        actions,
        {"fake": provider},
        flows or {},
    )
    return runner.run(document), actions, provider


class WaitTests(unittest.TestCase):
    def test_wait_polls_until_condition_and_binds_result(self):
        actions = FakeActionRegistry()
        calls: list[int] = []

        def counter(_context, _args):
            calls.append(1)
            return {"count": len(calls), "ready": len(calls) >= 3}

        actions.register("test.counter", counter)
        started = time.monotonic()
        result, _actions, _provider = run_flow(
            [
                {
                    "description": "Wait for the third sample state",
                    "wait": {
                        "call": "test.counter",
                        "bind": "state",
                        "until": "${state.ready == true}",
                        "timeout_s": 2.0,
                        "poll_ms": 5,
                    },
                },
                {
                    "description": "Record the final observed count",
                    "call": "fake.record",
                    "args": {"value": "${state.count}"},
                },
            ],
            actions=actions,
        )
        elapsed = time.monotonic() - started
        self.assertTrue(result.passed, result.error)
        self.assertEqual(len(calls), 3)
        self.assertEqual(actions.records[-1], 3)
        self.assertLess(elapsed, 1.0)
        kinds = [event.kind for event in result.trace]
        self.assertIn("wait.start", kinds)
        self.assertIn("wait.success", kinds)
        self.assertNotIn("wait.timeout", kinds)
        success = next(event for event in result.trace if event.kind == "wait.success")
        self.assertEqual(success.detail["attempts"], 3)
        self.assertIn("elapsed_s", success.detail)
        self.assertIn("elapsed_wall_s", success.detail)

    def test_wait_exposes_bind_to_assert(self):
        result, _actions, _provider = run_flow(
            [{
                "description": "Wait for echo to return five",
                "wait": {
                    "call": "fake.echo",
                    "args": {"value": 5},
                    "bind": "value",
                    "until": "${value == 5}",
                    "timeout_s": 0.2,
                    "poll_ms": 5,
                },
                "assert": {"value": "${value}", "eq": 5},
            }]
        )
        self.assertTrue(result.passed, result.error)

    def test_wait_timeout_is_an_assertion_and_keeps_last_value_for_finally(self):
        actions = FakeActionRegistry()
        calls: list[int] = []

        def counter(_context, _args):
            calls.append(1)
            return {"count": len(calls), "ready": False}

        actions.register("test.never_ready", counter)
        result, _actions, _provider = run_flow(
            [{
                "description": "Wait for a condition that never becomes true",
                "wait": {
                    "call": "test.never_ready",
                    "bind": "state",
                    "until": "${state.ready == true}",
                    "timeout_s": 0.04,
                    "poll_ms": 5,
                    "message": "counter never became ready",
                },
            }],
            actions=actions,
            finally_steps=[{
                "description": "Record the final observed value",
                "call": "fake.record",
                "args": {"value": "${state.count}"},
            }],
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.error_category, "assertion")
        self.assertIn("counter never became ready", result.error)
        self.assertGreaterEqual(len(calls), 1)
        self.assertEqual(actions.records[-1], len(calls))
        timeout = next(event for event in result.trace if event.kind == "wait.timeout")
        self.assertEqual(timeout.status, "failed")
        self.assertEqual(timeout.detail["attempts"], len(calls))
        self.assertEqual(timeout.detail["clock"], "wall")

    def test_wait_provider_clock_controls_timeout_without_wall_sleep(self):
        class ClockProvider(FakeProvider):
            def __init__(self) -> None:
                super().__init__()
                self.game_time = 0.0

            def clock(self, _session):
                return self.game_time

        provider = ClockProvider()
        actions = FakeActionRegistry()
        calls: list[int] = []

        def sample(_context, _args):
            calls.append(1)
            provider.game_time += 0.4
            return {"ready": False}

        actions.register("test.sample", sample)
        started = time.monotonic()
        result, _actions, _provider = run_flow(
            [{
                "description": "Wait in provider game time",
                "wait": {
                    "call": "test.sample",
                    "bind": "state",
                    "until": "${state.ready == true}",
                    "timeout_s": 1.0,
                    "poll_ms": 5,
                    "clock": "provider",
                },
            }],
            actions=actions,
            provider=provider,
        )
        elapsed = time.monotonic() - started
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_category, "assertion")
        self.assertEqual(len(calls), 3)
        self.assertLess(elapsed, 0.5)
        timeout = next(event for event in result.trace if event.kind == "wait.timeout")
        self.assertEqual(timeout.detail["clock"], "provider")
        self.assertGreaterEqual(timeout.detail["elapsed_s"], 1.0)
        self.assertLess(timeout.detail["elapsed_wall_s"], 0.5)

    def test_wait_provider_clock_requires_a_number_from_provider(self):
        result, _actions, _provider = run_flow(
            [{
                "description": "Wait using a provider without a clock",
                "wait": {
                    "call": "fake.echo",
                    "args": {"value": True},
                    "bind": "value",
                    "until": "${value == true}",
                    "timeout_s": 1.0,
                    "clock": "provider",
                },
            }]
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "environment")
        self.assertIn("clock()", result.error)

    def test_wait_validation_rejects_bad_shapes_and_backoff(self):
        bad = [
            {
                "wait": {
                    "call": "fake.echo",
                    "bind": "value",
                    "until": "${value == 1}",
                    "timeout_s": 1,
                    "poll_ms": 100,
                    "max_backoff_ms": 50,
                }
            },
            {
                "wait": {
                    "call": "fake.echo",
                    "bind": "value",
                    "until": "value == 1",
                    "timeout_s": 1,
                }
            },
            {
                "wait": {
                    "call": "fake.echo",
                    "bind": "value",
                    "until": "${value == 1}",
                    "timeout_s": 1,
                    "clock": "monotonic",
                }
            },
            {
                "wait": {
                    "call": "fake.echo",
                    "bind": "value",
                    "until": "${value == 1}",
                    "timeout_s": 1,
                    "jitter": 1.5,
                }
            },
        ]
        for step in bad:
            with self.subTest(step=step):
                result, _actions, _provider = run_flow([step])
                self.assertEqual(result.status, "error")
                self.assertEqual(result.exit_code, 2)

    def test_retry_when_can_use_bound_variables_from_the_attempt(self):
        actions = FakeActionRegistry()
        calls: list[int] = []

        def probe(_context, _args):
            calls.append(1)
            return {"n": len(calls)}

        actions.register("test.probe", probe)
        result, _actions, _provider = run_flow(
            [{
                "description": "Retry while the bound probe is below two",
                "call": "test.probe",
                "bind": "probe",
                "assert": {"value": "${probe.n == 2}", "eq": True},
                "retry": {
                    "attempts": 3,
                    "when": "${probe.n == 1}",
                },
            }],
            actions=actions,
        )
        self.assertTrue(result.passed, result.error)
        self.assertEqual(len(calls), 2)


class WaitLintTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "flows").mkdir()
        (self.root / "actions.json").write_text(
            json.dumps({
                "schema": "flowwright.actions/v1",
                "registry_version": "wait-test",
                "actions": [
                    {
                        "name": "demo.read",
                        "description": "Read demo state for wait polling.",
                        "args": {"type": "object"},
                        "result": {
                            "type": "object",
                            "properties": {"ready": {"type": "boolean"}},
                        },
                        "effects": ["read"],
                        "danger": "none",
                    },
                    {
                        "name": "demo.write",
                        "description": "Write demo state without idempotency.",
                        "args": {"type": "object"},
                        "result": {"type": "object"},
                        "effects": ["mutate", "external"],
                        "danger": "guarded",
                    },
                    {
                        "name": "demo.idempotent",
                        "description": "Idempotent demo write used for retry tests.",
                        "args": {"type": "object"},
                        "result": {"type": "object"},
                        "effects": ["mutate", "external"],
                        "danger": "guarded",
                        "idempotent": True,
                    },
                ],
            }),
            encoding="utf-8",
        )
        (self.root / "workspace.json").write_text(
            json.dumps({
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "actions": [{"manifest": "actions.json"}],
                "providers": [{"id": "fake", "capabilities": ["fake"]}],
            }),
            encoding="utf-8",
        )
        self.workspace = load_workspace(self.root / "workspace.json")

    def tearDown(self):
        self.temporary.cleanup()

    def lint_steps(self, steps):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "wait.lint",
            "run": {"provider": "fake"},
            "steps": steps,
        }
        path = self.root / "flows" / "wait.lint.flow.json"
        path.write_text(format_text(json.dumps(document)), encoding="utf-8")
        return lint_files(
            [path],
            roots=[self.root / "flows"],
            catalog=self.workspace.catalog,
        )

    def test_valid_wait_and_retry_are_clean(self):
        findings = self.lint_steps([
            {
                "description": "Wait for a read-only Action",
                "wait": {
                    "call": "demo.read",
                    "bind": "state",
                    "until": "${state.ready == true}",
                    "timeout_s": 5,
                    "poll_ms": 100,
                    "max_backoff_ms": 500,
                    "clock": "wall",
                },
            },
            {
                "description": "Retry an explicitly idempotent Action",
                "call": "demo.idempotent",
                "retry": {"attempts": 2},
            },
        ])
        self.assertEqual(findings, [])

    def test_wait_and_retry_reject_non_idempotent_side_effects(self):
        findings = self.lint_steps([
            {
                "description": "Poll a mutating Action",
                "wait": {
                    "call": "demo.write",
                    "bind": "state",
                    "until": "${true}",
                    "timeout_s": 5,
                },
            },
            {
                "description": "Retry a mutating Action",
                "call": "demo.write",
                "retry": {"attempts": 2},
            },
        ])
        repeat_findings = [f for f in findings if f.code == "FLOW-040"]
        self.assertEqual(
            sorted(f.pointer for f in repeat_findings),
            ["/steps/0/wait", "/steps/1/retry"],
        )

    def test_wait_until_must_be_boolean_and_backoff_must_not_shrink(self):
        findings = self.lint_steps([{
            "description": "Invalid wait expression and backoff",
            "wait": {
                "call": "demo.read",
                "bind": "state",
                "until": "${state}",
                "timeout_s": 5,
                "poll_ms": 100,
                "max_backoff_ms": 50,
            },
        }])
        self.assertIn("FLOW-034", {f.code for f in findings})
        self.assertTrue(
            any(f.code == "FLOW-010" and f.pointer.endswith("/max_backoff_ms") for f in findings)
        )


if __name__ == "__main__":
    unittest.main()
