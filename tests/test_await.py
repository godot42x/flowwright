from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.runner import FlowRunner


def flow(steps):
    return {
        "schema": "flowwright.flow/v1",
        "id": "test.await",
        "run": {"provider": "fake"},
        "steps": steps,
    }


def run_with_provider(steps, provider=None):
    actions = FakeActionRegistry()
    provider = provider or FakeProvider()
    runner = FlowRunner(actions, {"fake": provider}, {})
    return runner.run(flow(steps)), actions, provider


class AwaitProviderTests(unittest.TestCase):
    def test_provider_event_binds_payload_and_records_request(self):
        provider = FakeProvider(supports_events=True, events=[{"crate": "a", "id": 7}])
        result, _actions, provider = run_with_provider([
            {
                "kind": "call", "call": "fake.echo", "args": {"value": "crate-a"},
                "bind": "wanted",
            },
            {
                "kind": "await",
                "id": "spawn",
                "await": {
                    "event": "crate.spawned",
                    "filter": {"crate": "${wanted}"},
                    "timeout_s": 2,
                    "bind": "spawned",
                },
                "assert": {"value": "${spawned.id}", "eq": 7},
            },
        ], provider=provider)
        self.assertTrue(result.passed, result.error)
        self.assertEqual(len(provider.event_requests), 1)
        request = provider.event_requests[0]
        self.assertEqual(request.event, "crate.spawned")
        self.assertEqual(dict(request.filter), {"crate": "crate-a"})
        self.assertEqual(request.step_id, "spawn")
        kinds = [event.kind for event in result.trace]
        self.assertIn("await.start", kinds)
        self.assertIn("await.success", kinds)

    def test_provider_event_timeout_is_assertion_failure(self):
        provider = FakeProvider(supports_events=True, events=[])
        result, _actions, _provider = run_with_provider([
            {
                "kind": "await",
                "await": {
                    "event": "never.happens",
                    "timeout_s": 0.01,
                    "bind": "payload",
                    "message": "crate never spawned",
                },
            },
        ], provider=provider)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_category, "assertion")
        self.assertIn("crate never spawned", result.error)
        self.assertIn("await.timeout", [event.kind for event in result.trace])

    def test_await_without_provider_support_and_no_fallback_is_environment_error(self):
        result, _actions, _provider = run_with_provider([
            {
                "kind": "await",
                "await": {"event": "never.happens", "timeout_s": 1, "bind": "payload"},
            },
        ])
        self.assertEqual(result.status, "error")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("does not support events", result.error)


class AwaitFallbackTests(unittest.TestCase):
    def test_polling_fallback_satisfies_event(self):
        result, _actions, _provider = run_with_provider([
            {
                "kind": "await",
                "id": "poll",
                "await": {
                    "event": "crate.spawned",
                    "timeout_s": 2,
                    "bind": "spawned",
                    "fallback": {
                        "call": "fake.flaky",
                        "args": {"key": "await-poll", "failures": 0, "value": {"id": 3}},
                        "until": "${spawned.id == 3}",
                        "poll_ms": 1,
                    },
                },
                "assert": {"value": "${spawned.id}", "eq": 3},
            },
        ])
        self.assertTrue(result.passed, result.error)
        kinds = [event.kind for event in result.trace]
        self.assertIn("await.fallback", kinds)
        self.assertIn("await.success", kinds)
        self.assertIn("wait.success", kinds)

    def test_polling_fallback_timeout_is_assertion_failure(self):
        result, _actions, _provider = run_with_provider([
            {
                "kind": "await",
                "await": {
                    "event": "never.happens",
                    "timeout_s": 0.02,
                    "bind": "payload",
                    "fallback": {
                        "call": "fake.echo",
                        "args": {"value": 1},
                        "until": "${payload == 99}",
                        "poll_ms": 1,
                    },
                },
            },
        ])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_category, "assertion")
        kinds = [event.kind for event in result.trace]
        self.assertIn("await.timeout", kinds)
        self.assertIn("wait.timeout", kinds)


class AwaitLintTests(unittest.TestCase):
    def lint(self, document, provider_capabilities=None):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flow.flow.json"
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            return lint_files(
                [path],
                roots=[Path(temporary)],
                provider_capabilities=provider_capabilities,
            )

    def test_await_fallback_lint_validates_action_and_until(self):
        document = flow([
            {
                "kind": "await",
                "await": {
                    "event": "crate.spawned",
                    "timeout_s": 1,
                    "bind": "payload",
                    "fallback": {
                        "call": "unknown.action",
                        "until": "${missing == 1}",
                    },
                },
            },
        ])
        findings = self.lint(document, provider_capabilities={"fake": ["events"]})
        messages = "\n".join(finding.message for finding in findings)
        self.assertIn("unbound variable 'missing'", messages)

    def test_await_without_fallback_checks_provider_event_capability(self):
        document = flow([
            {
                "kind": "await",
                "await": {"event": "crate.spawned", "timeout_s": 1, "bind": "payload"},
            },
        ])
        lacking = self.lint(document, provider_capabilities={"fake": ["other"]})
        self.assertIn("FLOW-043", {finding.code for finding in lacking})
        supported = self.lint(document, provider_capabilities={"fake": ["events"]})
        self.assertEqual(supported, [])

    def test_await_bind_is_available_to_later_steps(self):
        document = flow([
            {
                "kind": "await",
                "await": {"event": "crate.spawned", "timeout_s": 1, "bind": "payload"},
            },
            {"kind": "expect", "expect": {"value": "${payload.ok}", "eq": True}},
        ])
        findings = self.lint(document, provider_capabilities={"fake": ["events"]})
        self.assertEqual(findings, [])


if __name__ == "__main__":
    unittest.main()
