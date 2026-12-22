from __future__ import annotations

import time
import unittest

from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.runner import FlowRunner


def _flow(steps, flow_id="stability.flow"):
    return {
        "schema": "flowwright.flow/v1",
        "id": flow_id,
        "run": {"provider": "fake"},
        "steps": steps,
    }


def _event_signature(result):
    return [
        (event.kind, event.flow_id, event.pointer, event.status, event.action, event.detail)
        for event in result.trace
    ]


class StabilityTests(unittest.TestCase):
    def test_repeated_runs_produce_identical_trace_shape(self):
        flow = _flow([
            {
                "call": "fake.record",
                "args": {"value": "first"},
                "bind": "recorded",
                "description": "Record a value for the assertion",
                "assert": {"value": "${recorded}", "eq": "first"},
            },
            {
                "call": "fake.add",
                "args": {"a": 1, "b": 2},
                "bind": "total",
                "description": "Add two numbers",
                "assert": {"value": "${total}", "eq": 3},
            },
        ])
        expected = None
        for _ in range(25):
            actions = FakeActionRegistry()
            provider = FakeProvider()
            result = FlowRunner(actions, {"fake": provider}).run(flow)
            self.assertTrue(result.passed, result.error)
            signature = _event_signature(result)
            if expected is None:
                expected = signature
            else:
                self.assertEqual(signature, expected)
            self.assertEqual(provider.calls, ["build", "setup", "open", "close"])
            self.assertEqual(actions.records, ["first"])

    def test_large_flow_lints_and_runs_without_quadratic_regression(self):
        steps = []
        for index in range(400):
            steps.append({
                "call": "fake.echo",
                "args": {"value": index},
                "bind": f"value_{index}",
                "description": f"Echo value {index}",
                "assert": {"value": f"${{value_{index}}}", "eq": index},
            })
        document = _flow(steps, flow_id="stability.large")
        started = time.monotonic()
        result = FlowRunner(FakeActionRegistry(), {"fake": FakeProvider()}).run(document)
        elapsed = time.monotonic() - started
        self.assertTrue(result.passed, result.error)
        self.assertLess(elapsed, 10.0)
        self.assertEqual(len([event for event in result.trace if event.kind == "step.end"]), 400)

    def test_parallel_repeat_does_not_leak_provider_sessions(self):
        flow = _flow([
            {
                "parallel": {
                    "branches": [
                        [{"call": "fake.echo", "args": {"value": 1}}],
                        [{"call": "fake.echo", "args": {"value": 2}}],
                    ]
                },
                "description": "Run two independent branches",
            }
        ])
        for _ in range(10):
            provider = FakeProvider()
            result = FlowRunner(FakeActionRegistry(), {"fake": provider}).run(flow)
            self.assertTrue(result.passed, result.error)
            self.assertEqual(provider.calls, ["build", "setup", "open", "close"])
            self.assertTrue(provider.session.closed)


if __name__ == "__main__":
    unittest.main()
